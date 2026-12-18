"""Seed the SQLite database with the 3 sample clients and 150 synthetic GST invoices."""

import hashlib
import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from app.db import db_session, init_db  # noqa: E402
from app.ingest import ingest_invoice_bytes  # noqa: E402
from scripts.generate_samples import generate_dataset  # noqa: E402

SAMPLE_DIR = ROOT_DIR / "sample_data"


def seed_all() -> dict[str, int]:
    """Initialize DB, generate samples if missing, and ingest all sample invoices idempotently."""
    init_db()
    manifest_path = SAMPLE_DIR / "manifest.json"
    if not manifest_path.exists():
        generate_dataset(SAMPLE_DIR, count=150, seed=42)

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    counts = {"ingested": 0, "skipped": 0, "needs_review": 0, "uploaded": 0, "error": 0}

    with db_session() as conn:
        clients = {r["name"]: r["id"] for r in conn.execute("SELECT id, name FROM clients").fetchall()}
        fys = {r["client_id"]: r["id"] for r in conn.execute("SELECT id, client_id FROM financial_years").fetchall()}
        existing_hashes = {
            (r["client_id"], r["file_hash"])
            for r in conn.execute("SELECT client_id, file_hash FROM documents").fetchall()
        }

        for rec in manifest:
            cid = clients.get(rec["client_name"])
            if not cid:
                continue
            fy_id = fys[cid]
            file_path = SAMPLE_DIR / rec["file"]
            content = file_path.read_bytes()
            fhash = hashlib.sha256(content).hexdigest()
            if (cid, fhash) in existing_hashes:
                counts["skipped"] += 1
                continue

            _, _, status = ingest_invoice_bytes(
                conn=conn,
                client_id=cid,
                fy_id=fy_id,
                filename=file_path.name,
                content=content,
            )
            existing_hashes.add((cid, fhash))
            counts["ingested"] += 1
            if status in counts:
                counts[status] += 1

    return counts


if __name__ == "__main__":
    summary = seed_all()
    print(f"Seeding complete: {summary}")
