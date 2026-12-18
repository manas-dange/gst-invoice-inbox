"""Day 3 tests: side-by-side edit, audit log, dashboard counts, CSV, Tally XML, and Monthly Register."""

import csv
import io
import json
from pathlib import Path

from fastapi.testclient import TestClient

from app import config
from app.exporter import validate_tally_xml
from app.gstin import compute_gstin_checksum
from app.main import app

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


def test_review_edit_audit_approve_and_exports(tmp_path, monkeypatch):
    _patch_paths(tmp_path, monkeypatch)
    manifest = json.loads((SAMPLE_DIR / "manifest.json").read_text())

    # Pick 2 clean Acme PDFs and 1 Acme PDF with bad_gstin_checksum
    acme_clean = [
        r for r in manifest
        if r["client_name"] == "Acme Traders Pvt Ltd" and r["file_type"] == "pdf" and not r["planted_errors"]
    ][:2]
    acme_bad = next(
        r for r in manifest
        if r["client_name"] == "Acme Traders Pvt Ltd"
        and r["file_type"] == "pdf"
        and "bad_gstin_checksum" in r["planted_errors"]
    )

    with TestClient(app) as client:
        login_res = client.post("/login", data={"username": "admin", "password": "admin123"}, follow_redirects=False)
        assert login_res.status_code == 303

        # Upload 2 clean + 1 bad
        files_payload = [
            ("files", (Path(r["file"]).name, (SAMPLE_DIR / r["file"]).read_bytes(), "application/pdf"))
            for r in [*acme_clean, acme_bad]
        ]
        res = client.post("/upload", data={"client_id": "1", "fy_id": "1"}, files=files_payload, follow_redirects=False)
        assert res.status_code == 303

        # Dashboard should show 2 uploaded (clean) and 1 needs_review
        dash = client.get("/?client_id=1&fy_id=1&status=needs_review")
        assert dash.status_code == 200
        assert acme_bad["invoice_number"] in dash.text

        # Find bad invoice ID (3rd uploaded)
        bad_id = 3
        detail = client.get(f"/invoices/{bad_id}")
        assert detail.status_code == 200
        assert "GSTIN_FORMAT_CHECKSUM" in detail.text

        # Fix the GSTIN checksum via review edit form
        fixed_gstin = acme_bad["supplier_gstin"][:14] + compute_gstin_checksum(acme_bad["supplier_gstin"][:14])
        upd = client.post(
            f"/invoices/{bad_id}/update",
            data={
                "supplier_name": acme_bad["supplier_name"],
                "supplier_gstin": fixed_gstin,
                "invoice_number": acme_bad["invoice_number"],
                "invoice_date": acme_bad["invoice_date"],
                "place_of_supply": acme_bad["place_of_supply"],
                "taxable_value": str(acme_bad["taxable_value"]),
                "cgst_amount": str(acme_bad["cgst_amount"]),
                "sgst_amount": str(acme_bad["sgst_amount"]),
                "igst_amount": str(acme_bad["igst_amount"]),
                "total_amount": str(acme_bad["total_amount"]),
                "is_reverse_charge": "0",
            },
            follow_redirects=False,
        )
        assert upd.status_code == 303

        # Audit log should show old -> new GSTIN, and status should now be uploaded (clean)
        detail_after = client.get(upd.headers["location"])
        assert fixed_gstin in detail_after.text
        assert acme_bad["supplier_gstin"] in detail_after.text
        assert "Saved 1 field change(s)" in detail_after.text

        # Reject invoice #3, batch-approve the 2 clean invoices (#1 and #2)
        rej = client.post(f"/invoices/{bad_id}/reject", follow_redirects=False)
        assert rej.status_code == 303
        app_clean = client.post("/invoices/approve-clean", data={"client_id": "1", "fy_id": "1"}, follow_redirects=False)
        assert app_clean.status_code == 303

        # CSV export should have header + 2 approved invoices (not the rejected one)
        csv_res = client.get("/export/csv?client_id=1&fy_id=1")
        assert csv_res.status_code == 200
        csv_rows = list(csv.reader(io.StringIO(csv_res.text)))
        assert len(csv_rows) == 3  # header + 2 rows

        # Tally XML export should pass structure and balanced-ledger check
        xml_res = client.get("/export/tally-xml?client_id=1&fy_id=1")
        assert xml_res.status_code == 200
        ok, xml_errors = validate_tally_xml(xml_res.text)
        assert ok, f"Tally XML validation failed: {xml_errors}"

        # Monthly Purchase Register totals must match sum of the 2 approved invoices
        expected_total = round(sum(r["total_amount"] for r in acme_clean), 2)
        reg_res = client.get("/register?client_id=1&fy_id=1")
        assert reg_res.status_code == 200
        assert f"{expected_total:.2f}" in reg_res.text

        reg_csv = client.get("/export/register-csv?client_id=1&fy_id=1")
        assert reg_csv.status_code == 200
        assert f"{expected_total:.2f}" in reg_csv.text
