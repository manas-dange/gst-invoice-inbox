"""Watched folder scanner for automatic invoice ingestion."""

import hashlib
import os
from pathlib import Path

from app.config import ALLOWED_EXTENSIONS
from app.db import db_session
from app.ingest import ingest_invoice_bytes


def get_watch_dir() -> Path | None:
    raw = os.getenv("WATCH_DIR", "").strip()
    return Path(raw) if raw else None


def scan_watched_folder(client_id: int, fy_id: int, watch_dir: Path | None = None) -> list[dict]:
    """Scan a watched folder for new PDF/image files not yet ingested for this client.

    Supports files directly in `watch_dir` or in `watch_dir/<client_id>/`.
    """
    target_root = watch_dir or get_watch_dir()
    if not target_root or not target_root.exists():
        return []

    candidate_dirs = [target_root]
    client_subdir = target_root / str(client_id)
    if client_subdir.is_dir():
        candidate_dirs.append(client_subdir)

    ingested: list[dict] = []
    with db_session() as conn:
        existing_hashes = {
            row["file_hash"]
            for row in conn.execute(
                "SELECT file_hash FROM documents WHERE client_id = ? AND fy_id = ?",
                (client_id, fy_id),
            ).fetchall()
        }

        for folder in candidate_dirs:
            for path in sorted(folder.iterdir()):
                if not path.is_file() or path.suffix.lower() not in ALLOWED_EXTENSIONS:
                    continue
                content = path.read_bytes()
                file_hash = hashlib.sha256(content).hexdigest()
                if file_hash in existing_hashes:
                    continue
                doc_id, inv_id, status = ingest_invoice_bytes(
                    conn=conn,
                    client_id=client_id,
                    fy_id=fy_id,
                    filename=path.name,
                    content=content,
                )
                existing_hashes.add(file_hash)
                ingested.append({"filename": path.name, "document_id": doc_id, "invoice_id": inv_id, "status": status})

    return ingested
