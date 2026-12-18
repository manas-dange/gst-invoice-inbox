"""Day 2 tests: GST validation rules, duplicate detection, bulk upload, watched folder, and OCR."""

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app import config
from app.db import db_session, init_db
from app.extractor import parse_invoice_text
from app.ingest import ingest_invoice_bytes
from app.main import app
from app.watcher import scan_watched_folder

SAMPLE_DIR = Path(__file__).resolve().parent.parent / "sample_data"


def _patch_paths(tmp_path, monkeypatch):
    import app.db as db_mod
    import app.ingest as ingest_mod

    db_file = tmp_path / "test.db"
    up_dir = tmp_path / "uploads"
    monkeypatch.setattr(config, "DATABASE_PATH", db_file)
    monkeypatch.setattr(config, "UPLOAD_DIR", up_dir)
    monkeypatch.setattr(db_mod, "DATABASE_PATH", db_file)
    monkeypatch.setattr(ingest_mod, "UPLOAD_DIR", up_dir)
    return db_file, up_dir


def test_planted_errors_detected_on_sample_pdfs(tmp_path, monkeypatch):
    db_file, _ = _patch_paths(tmp_path, monkeypatch)
    init_db(db_file)
    manifest = json.loads((SAMPLE_DIR / "manifest.json").read_text())

    # Pick one clean PDF and one PDF for each planted error type
    by_error: dict[str, dict] = {}
    clean_sample = None
    for rec in manifest:
        if rec["file_type"] != "pdf":
            continue
        if not rec["planted_errors"] and clean_sample is None:
            clean_sample = rec
        for err in rec["planted_errors"]:
            by_error.setdefault(err, rec)

    assert clean_sample is not None
    for expected_err in [
        "bad_gstin_checksum",
        "state_pos_mismatch",
        "tax_split_mismatch",
        "line_total_mismatch",
        "total_rounding_error",
        "duplicate_invoice",
    ]:
        assert expected_err in by_error, f"Missing sample PDF for {expected_err}"

    # Map client_name -> client_id
    with db_session(db_file) as conn:
        clients = {r["name"]: r["id"] for r in conn.execute("SELECT id, name FROM clients").fetchall()}
        fys = {r["client_id"]: r["id"] for r in conn.execute("SELECT id, client_id FROM financial_years").fetchall()}

        # Clean invoice should pass with status 'uploaded'
        cid = clients[clean_sample["client_name"]]
        _, _, status = ingest_invoice_bytes(
            conn, cid, fys[cid], clean_sample["file"], (SAMPLE_DIR / clean_sample["file"]).read_bytes()
        )
        assert status == "uploaded"

        # If testing duplicate_invoice, ingest the original clean invoice for that client first
        dup_rec = by_error["duplicate_invoice"]
        dup_cid = clients[dup_rec["client_name"]]
        orig_rec = next(
            r for r in manifest
            if not r["planted_errors"]
            and r["client_name"] == dup_rec["client_name"]
            and r["invoice_number"] == dup_rec["invoice_number"]
        )
        ingest_invoice_bytes(
            conn, dup_cid, fys[dup_cid], orig_rec["file"], (SAMPLE_DIR / orig_rec["file"]).read_bytes()
        )

        # Now ingest each planted-error PDF and verify the matching rule fails
        rule_map = {
            "bad_gstin_checksum": "GSTIN_FORMAT_CHECKSUM",
            "state_pos_mismatch": "STATE_POS_MATCH",
            "tax_split_mismatch": "TAX_SPLIT_LOGIC",
            "line_total_mismatch": "LINE_TOTALS_CHECK",
            "total_rounding_error": "INVOICE_TOTAL_ROUNDING",
            "duplicate_invoice": "DUPLICATE_INVOICE",
        }
        for err_type, rec in by_error.items():
            rcid = clients[rec["client_name"]]
            _, inv_id, rstatus = ingest_invoice_bytes(
                conn, rcid, fys[rcid], rec["file"], (SAMPLE_DIR / rec["file"]).read_bytes()
            )
            assert rstatus == "needs_review", f"Expected needs_review for {err_type}"
            failed_codes = {
                r["rule_code"]
                for r in conn.execute(
                    "SELECT rule_code FROM validation_results WHERE invoice_id = ? AND passed = 0",
                    (inv_id,),
                ).fetchall()
            }
            assert rule_map[err_type] in failed_codes, f"{err_type} did not trigger {rule_map[err_type]}"


def test_bulk_upload_and_watched_folder(tmp_path, monkeypatch):
    _patch_paths(tmp_path, monkeypatch)
    manifest = json.loads((SAMPLE_DIR / "manifest.json").read_text())
    pdfs = [r for r in manifest if r["file_type"] == "pdf" and r["client_name"] == "Acme Traders Pvt Ltd"][:3]

    with TestClient(app) as client:
        client.post("/login", data={"username": "admin", "password": "admin123"})
        files_payload = [
            ("files", (Path(r["file"]).name, (SAMPLE_DIR / r["file"]).read_bytes(), "application/pdf"))
            for r in pdfs[:2]
        ]
        res = client.post("/upload", data={"client_id": "1", "fy_id": "1"}, files=files_payload, follow_redirects=False)
        assert res.status_code == 303
        assert "Uploaded+2+invoices" in res.headers["location"]

    watch_dir = tmp_path / "watch"
    watch_dir.mkdir()
    third = pdfs[2]
    (watch_dir / Path(third["file"]).name).write_bytes((SAMPLE_DIR / third["file"]).read_bytes())

    ingested_first = scan_watched_folder(client_id=1, fy_id=1, watch_dir=watch_dir)
    assert len(ingested_first) == 1
    # Re-scanning should not duplicate already-ingested file hash
    ingested_second = scan_watched_folder(client_id=1, fy_id=1, watch_dir=watch_dir)
    assert len(ingested_second) == 0


def test_ocr_image_layout_parsing():
    ocr_sample = """
    TAX INVOICE Invoice No: INV-2526-0003
    Shree Ganesh Enterprises Date: 2025-06-15
    Supplier GSTIN: 27AABCS1122K1Z5 Place of Supply: 27
    Bill To: Acme Traders Pvt Ltd
    Recipient GSTIN: 27AABCA1234E1Z5
    Description HSN Qty Taxable GST% Total
    Corrugated Packaging Boxes 4819 10 450.00 18% 531.00
    Taxable Value: 450.00
    CGST: 40.50
    SGST: 40.50
    IGST: 0.00
    Grand Total (INR): 531.00
    """
    parsed = parse_invoice_text(ocr_sample, source="image_ocr")
    assert parsed.supplier_name == "Shree Ganesh Enterprises"
    assert parsed.invoice_number == "INV-2526-0003"
    assert parsed.invoice_date == "2025-06-15"
    assert parsed.place_of_supply == "27"
    assert parsed.taxable_value == 450.00
    assert parsed.total_amount == 531.00
    assert len(parsed.line_items) == 1
    assert parsed.line_items[0].hsn_sac == "4819"
