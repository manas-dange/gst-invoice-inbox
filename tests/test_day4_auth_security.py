"""Day 4 tests: authentication, per-client isolation, audit actor tracking, and upload hardening."""

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app import config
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


def test_unauthenticated_redirects_and_blocks(tmp_path, monkeypatch):
    _patch_paths(tmp_path, monkeypatch)
    with TestClient(app) as client:
        res = client.get("/", follow_redirects=False)
        assert res.status_code == 303
        assert res.headers["location"] == "/login"

        res_exp = client.get("/export/csv?client_id=1&fy_id=1")
        assert res_exp.status_code == 401


def test_per_client_isolation_and_audit_actor(tmp_path, monkeypatch):
    _patch_paths(tmp_path, monkeypatch)
    manifest = json.loads((SAMPLE_DIR / "manifest.json").read_text())
    bharat_pdf = next(
        r for r in manifest if r["client_name"] == "Bharat Manufacturing Co" and r["file_type"] == "pdf"
    )
    acme_pdf = next(
        r for r in manifest if r["client_name"] == "Acme Traders Pvt Ltd" and r["file_type"] == "pdf"
    )

    with TestClient(app) as admin_client:
        admin_client.post("/login", data={"username": "admin", "password": "admin123"})
        admin_client.post(
            "/upload",
            data={"client_id": "2", "fy_id": "2"},
            files={"files": (Path(bharat_pdf["file"]).name, (SAMPLE_DIR / bharat_pdf["file"]).read_bytes(), "application/pdf")},
        )

    # Now sign in as staff_acme (Client 1 only) and verify Client 2 is completely blocked
    with TestClient(app) as acme_client:
        login = acme_client.post("/login", data={"username": "staff_acme", "password": "acme123"}, follow_redirects=False)
        assert login.status_code == 303

        home = acme_client.get("/")
        assert home.status_code == 200
        assert "Acme Traders Pvt Ltd" in home.text
        assert "Bharat Manufacturing Co" not in home.text

        # Direct access to Client 2 routes must return 403
        assert acme_client.get("/?client_id=2").status_code == 403
        assert acme_client.get("/invoices/1").status_code == 403
        assert acme_client.post("/invoices/1/approve").status_code == 403
        assert acme_client.post("/invoices/1/reject").status_code == 403
        assert acme_client.get("/documents/1/file").status_code == 403
        assert acme_client.get("/export/csv?client_id=2&fy_id=2").status_code == 403
        assert acme_client.get("/export/tally-xml?client_id=2&fy_id=2").status_code == 403
        assert acme_client.get("/register?client_id=2&fy_id=2").status_code == 403

        # staff_acme CAN upload and approve Client 1 invoice, and audit log records 'staff_acme'
        up = acme_client.post(
            "/upload",
            data={"client_id": "1", "fy_id": "1"},
            files={"files": (Path(acme_pdf["file"]).name, (SAMPLE_DIR / acme_pdf["file"]).read_bytes(), "application/pdf")},
            follow_redirects=False,
        )
        assert up.status_code == 303
        inv_url = up.headers["location"]
        acme_client.post(f"{inv_url}/approve", follow_redirects=False)
        detail = acme_client.get(inv_url)
        assert detail.status_code == 200
        assert "staff_acme" in detail.text


def test_file_upload_type_and_empty_checks(tmp_path, monkeypatch):
    _patch_paths(tmp_path, monkeypatch)
    with TestClient(app) as client:
        client.post("/login", data={"username": "admin", "password": "admin123"})

        bad_ext = client.post(
            "/upload",
            data={"client_id": "1", "fy_id": "1"},
            files={"files": ("malware.exe", b"MZ...", "application/octet-stream")},
        )
        assert bad_ext.status_code == 400
        assert "Unsupported file type" in bad_ext.text

        empty_pdf = client.post(
            "/upload",
            data={"client_id": "1", "fy_id": "1"},
            files={"files": ("empty.pdf", b"", "application/pdf")},
        )
        assert empty_pdf.status_code == 400
        assert "empty" in empty_pdf.text
