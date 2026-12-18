"""Day 1 thin-slice tests: DB init, single PDF upload, extraction, and detail rendering."""

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app import config
from app.main import app


def test_day1_upload_and_extract(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATABASE_PATH", tmp_path / "test.db")
    monkeypatch.setattr(config, "UPLOAD_DIR", tmp_path / "uploads")
    # Also patch imported references in app.db and app.main
    import app.db as db_mod
    import app.ingest as ingest_mod

    monkeypatch.setattr(db_mod, "DATABASE_PATH", tmp_path / "test.db")
    monkeypatch.setattr(ingest_mod, "UPLOAD_DIR", tmp_path / "uploads")

    sample_pdf = Path(__file__).resolve().parent.parent / "sample_data" / "acme" / "0001_INV-2526-0001.pdf"
    manifest = json.loads((Path(__file__).resolve().parent.parent / "sample_data" / "manifest.json").read_text())
    expected = manifest[0]

    with TestClient(app) as client:
        res_health = client.get("/health")
        assert res_health.status_code == 200
        assert res_health.json() == {"status": "ok"}

        login_res = client.post("/login", data={"username": "admin", "password": "admin123"}, follow_redirects=False)
        assert login_res.status_code == 303

        res_index = client.get("/")
        assert res_index.status_code == 200
        assert "Acme Traders Pvt Ltd" in res_index.text

        with sample_pdf.open("rb") as f:
            res_upload = client.post(
                "/upload",
                data={"client_id": "1", "fy_id": "1"},
                files={"files": ("0001_INV-2526-0001.pdf", f, "application/pdf")},
                follow_redirects=False,
            )
        assert res_upload.status_code == 303
        detail_url = res_upload.headers["location"]

        res_detail = client.get(detail_url)
        assert res_detail.status_code == 200
        assert expected["invoice_number"] in res_detail.text
        assert expected["supplier_gstin"] in res_detail.text
        assert f"{expected['total_amount']:.2f}" in res_detail.text
