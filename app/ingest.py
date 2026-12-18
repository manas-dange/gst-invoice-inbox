"""Shared invoice ingestion pipeline: save file, extract fields, and run GST validation."""

import hashlib
import sqlite3
from pathlib import Path
from uuid import uuid4

from app.config import ALLOWED_EXTENSIONS, MAX_UPLOAD_BYTES, UPLOAD_DIR
from app.extractor import extract_invoice_from_file
from app.validator import validate_invoice


def ingest_invoice_bytes(
    conn: sqlite3.Connection,
    client_id: int,
    fy_id: int,
    filename: str,
    content: bytes,
    uploaded_by: int | None = None,
    upload_root: Path | None = None,
) -> tuple[int, int, str]:
    """Store an uploaded invoice file, extract fields, and validate GST rules.

    Returns (document_id, invoice_id, status).
    """
    orig_name = Path(filename or "invoice.pdf").name
    ext = Path(orig_name).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ValueError(f"Unsupported file type '{ext}'. Allowed: {sorted(ALLOWED_EXTENSIONS)}")
    if len(content) == 0:
        raise ValueError(f"File '{orig_name}' is empty.")
    if len(content) > MAX_UPLOAD_BYTES:
        raise ValueError(f"File '{orig_name}' exceeds maximum upload size.")

    root = upload_root or UPLOAD_DIR
    file_hash = hashlib.sha256(content).hexdigest()
    safe_name = f"{uuid4().hex}_{orig_name}"
    client_dir = root / str(client_id)
    client_dir.mkdir(parents=True, exist_ok=True)
    dest_path = client_dir / safe_name
    dest_path.write_bytes(content)

    file_type = "pdf" if ext == ".pdf" else "image"
    doc_cur = conn.execute(
        """
        INSERT INTO documents (client_id, fy_id, filename, file_path, file_type, file_size, file_hash, uploaded_by, status)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'processing')
        """,
        (client_id, fy_id, orig_name, str(dest_path), file_type, len(content), file_hash, uploaded_by),
    )
    document_id = doc_cur.lastrowid

    try:
        extracted = extract_invoice_from_file(dest_path)
    except Exception as exc:
        conn.execute(
            "UPDATE documents SET status = 'error', error_message = ? WHERE id = ?",
            (str(exc), document_id),
        )
        inv_cur = conn.execute(
            """
            INSERT INTO invoices (document_id, client_id, fy_id, extraction_source, confidence)
            VALUES (?, ?, ?, 'error', 0.0)
            """,
            (document_id, client_id, fy_id),
        )
        return document_id, inv_cur.lastrowid, "error"

    inv_cur = conn.execute(
        """
        INSERT INTO invoices (
            document_id, client_id, fy_id, supplier_name, supplier_gstin,
            invoice_number, invoice_date, place_of_supply, taxable_value,
            cgst_amount, sgst_amount, igst_amount, total_amount,
            is_reverse_charge, extraction_source, confidence
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            document_id,
            client_id,
            fy_id,
            extracted.supplier_name,
            extracted.supplier_gstin,
            extracted.invoice_number,
            extracted.invoice_date,
            extracted.place_of_supply,
            extracted.taxable_value,
            extracted.cgst_amount,
            extracted.sgst_amount,
            extracted.igst_amount,
            extracted.total_amount,
            int(extracted.is_reverse_charge),
            extracted.extraction_source,
            extracted.confidence,
        ),
    )
    invoice_id = inv_cur.lastrowid

    for item in extracted.line_items:
        conn.execute(
            """
            INSERT INTO line_items (
                invoice_id, description, hsn_sac, quantity, rate,
                taxable_value, tax_rate, cgst, sgst, igst, total
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                invoice_id,
                item.description,
                item.hsn_sac,
                item.quantity,
                item.rate,
                item.taxable_value,
                item.tax_rate,
                item.cgst,
                item.sgst,
                item.igst,
                item.total,
            ),
        )

    _, has_errors = validate_invoice(conn, invoice_id)
    final_status = "needs_review" if has_errors else "uploaded"
    return document_id, invoice_id, final_status
