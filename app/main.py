"""FastAPI application entry point for GST Invoice Inbox."""

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.auth import (
    SESSION_COOKIE,
    authenticate_user,
    create_session_token,
    ensure_client_access,
    get_allowed_clients,
    get_current_user,
)
from app.config import BASE_DIR, UPLOAD_DIR
from app.db import db_session, init_db
from app.exporter import (
    build_monthly_register,
    export_approved_csv,
    export_register_csv,
    export_tally_xml,
)
from app.ingest import ingest_invoice_bytes
from app.validator import validate_invoice
from app.watcher import get_watch_dir, scan_watched_folder


@asynccontextmanager
async def lifespan(_app: FastAPI):
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    init_db()
    yield


app = FastAPI(title="GST Invoice Inbox", version="1.0.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "app" / "static")), name="static")
templates = Jinja2Templates(directory=str(BASE_DIR / "app" / "templates"))

STATUS_LIST = ["uploaded", "needs_review", "approved", "rejected", "error"]


def _require_user(request: Request, conn):
    user = get_current_user(request, conn)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required")
    return user


@app.get("/health")
def health() -> dict[str, str]:
    """Simple health check endpoint."""
    return {"status": "ok"}


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    return templates.TemplateResponse(request, "login.html", {"user": None, "error": ""})


@app.post("/login")
def login_submit(request: Request, username: str = Form(...), password: str = Form(...)):
    with db_session() as conn:
        user = authenticate_user(conn, username, password)
    if not user:
        return templates.TemplateResponse(
            request,
            "login.html",
            {"user": None, "error": "Invalid username or password."},
            status_code=401,
        )
    token = create_session_token(user["id"])
    resp = RedirectResponse(url="/", status_code=303)
    resp.set_cookie(
        key=SESSION_COOKIE,
        value=token,
        httponly=True,
        samesite="lax",
    )
    return resp


@app.post("/logout")
def logout():
    resp = RedirectResponse(url="/login", status_code=303)
    resp.delete_cookie(SESSION_COOKIE)
    return resp


@app.get("/", response_class=HTMLResponse)
def index(
    request: Request,
    client_id: int | None = None,
    fy_id: int | None = None,
    status: str = "",
    msg: str = "",
):
    """Render the processing dashboard, client inbox, and upload form."""
    with db_session() as conn:
        user = get_current_user(request, conn)
        if not user:
            return RedirectResponse(url="/login", status_code=303)

        clients = get_allowed_clients(conn, user)
        if client_id is not None:
            ensure_client_access(conn, user, client_id)

        selected_client_id = client_id or (clients[0]["id"] if clients else None)
        fys = []
        selected_fy_id = fy_id
        invoices = []
        counts = {s: 0 for s in STATUS_LIST}
        total_count = 0

        if selected_client_id:
            fys = conn.execute(
                "SELECT id, label FROM financial_years WHERE client_id = ? ORDER BY label DESC",
                (selected_client_id,),
            ).fetchall()
            if not selected_fy_id and fys:
                selected_fy_id = fys[0]["id"]

            if selected_fy_id:
                for row in conn.execute(
                    "SELECT status, COUNT(*) AS cnt FROM documents WHERE client_id = ? AND fy_id = ? GROUP BY status",
                    (selected_client_id, selected_fy_id),
                ).fetchall():
                    if row["status"] in counts:
                        counts[row["status"]] = row["cnt"]
                    total_count += row["cnt"]

                query = """
                    SELECT i.id, i.invoice_number, i.invoice_date, i.supplier_name,
                           i.supplier_gstin, i.total_amount, d.filename, d.status,
                           (SELECT COUNT(*) FROM validation_results vr
                            WHERE vr.invoice_id = i.id AND vr.passed = 0 AND vr.severity = 'error') AS error_count
                    FROM invoices i
                    JOIN documents d ON d.id = i.document_id
                    WHERE i.client_id = ? AND i.fy_id = ?
                """
                params: list = [selected_client_id, selected_fy_id]
                if status and status in STATUS_LIST:
                    query += " AND d.status = ?"
                    params.append(status)
                query += " ORDER BY i.id DESC"
                invoices = conn.execute(query, params).fetchall()

    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "user": user,
            "clients": clients,
            "selected_client_id": selected_client_id,
            "fys": fys,
            "selected_fy_id": selected_fy_id,
            "invoices": invoices,
            "counts": counts,
            "total_count": total_count,
            "status_filter": status,
            "watch_enabled": get_watch_dir() is not None,
            "msg": msg,
        },
    )


@app.post("/upload")
async def upload_invoices(
    request: Request,
    client_id: int = Form(...),
    fy_id: int = Form(...),
    files: list[UploadFile] = File(...),
):
    """Upload one or more PDF/image invoices, extract fields, and validate GST rules."""
    if not files:
        raise HTTPException(status_code=400, detail="No files provided.")

    results: list[tuple[int, int, str]] = []
    with db_session() as conn:
        user = _require_user(request, conn)
        ensure_client_access(conn, user, client_id)

        for file in files:
            content = await file.read()
            try:
                doc_id, inv_id, status = ingest_invoice_bytes(
                    conn=conn,
                    client_id=client_id,
                    fy_id=fy_id,
                    filename=file.filename or "invoice.pdf",
                    content=content,
                    uploaded_by=user["id"],
                )
                results.append((doc_id, inv_id, status))
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

    if len(results) == 1:
        return RedirectResponse(url=f"/invoices/{results[0][1]}", status_code=303)
    return RedirectResponse(
        url=f"/?client_id={client_id}&fy_id={fy_id}&msg=Uploaded+{len(results)}+invoices",
        status_code=303,
    )


@app.post("/watch/scan")
def watch_scan(request: Request, client_id: int = Form(...), fy_id: int = Form(...)):
    """Scan the configured WATCH_DIR for new invoices."""
    with db_session() as conn:
        user = _require_user(request, conn)
        ensure_client_access(conn, user, client_id)
    ingested = scan_watched_folder(client_id=client_id, fy_id=fy_id)
    return RedirectResponse(
        url=f"/?client_id={client_id}&fy_id={fy_id}&msg=Scanned+watched+folder:+{len(ingested)}+new+invoice(s)",
        status_code=303,
    )


@app.post("/invoices/approve-clean")
def approve_clean_invoices(request: Request, client_id: int = Form(...), fy_id: int = Form(...)):
    """Approve all invoices in 'uploaded' status (passed all validation errors)."""
    with db_session() as conn:
        user = _require_user(request, conn)
        ensure_client_access(conn, user, client_id)
        rows = conn.execute(
            """
            SELECT i.id AS invoice_id, d.id AS document_id
            FROM invoices i
            JOIN documents d ON d.id = i.document_id
            WHERE i.client_id = ? AND i.fy_id = ? AND d.status = 'uploaded'
            """,
            (client_id, fy_id),
        ).fetchall()
        for r in rows:
            conn.execute("UPDATE documents SET status = 'approved' WHERE id = ?", (r["document_id"],))
            conn.execute(
                """
                INSERT INTO audit_logs (invoice_id, user_id, action, field_name, old_value, new_value)
                VALUES (?, ?, 'approve', 'status', 'uploaded', 'approved')
                """,
                (r["invoice_id"], user["id"]),
            )
    return RedirectResponse(
        url=f"/?client_id={client_id}&fy_id={fy_id}&msg=Approved+{len(rows)}+clean+invoice(s)",
        status_code=303,
    )


@app.get("/invoices/{invoice_id}", response_class=HTMLResponse)
def invoice_detail(request: Request, invoice_id: int, msg: str = ""):
    """Display the side-by-side review screen with editable fields, rules, and audit log."""
    with db_session() as conn:
        user = get_current_user(request, conn)
        if not user:
            return RedirectResponse(url="/login", status_code=303)

        invoice = conn.execute(
            """
            SELECT i.*, d.filename, d.file_type, d.status, d.error_message,
                   c.name AS client_name, c.gstin AS client_gstin
            FROM invoices i
            JOIN documents d ON d.id = i.document_id
            JOIN clients c ON c.id = i.client_id
            WHERE i.id = ?
            """,
            (invoice_id,),
        ).fetchone()
        if not invoice:
            raise HTTPException(status_code=404, detail="Invoice not found")
        ensure_client_access(conn, user, invoice["client_id"])

        line_items = conn.execute(
            "SELECT * FROM line_items WHERE invoice_id = ? ORDER BY id",
            (invoice_id,),
        ).fetchall()

        validations = conn.execute(
            "SELECT * FROM validation_results WHERE invoice_id = ? ORDER BY passed ASC, id ASC",
            (invoice_id,),
        ).fetchall()

        audit_logs = conn.execute(
            """
            SELECT al.*, COALESCE(u.username, 'system') AS actor
            FROM audit_logs al
            LEFT JOIN users u ON u.id = al.user_id
            WHERE al.invoice_id = ?
            ORDER BY al.id DESC
            """,
            (invoice_id,),
        ).fetchall()

    return templates.TemplateResponse(
        request,
        "invoice_detail.html",
        {
            "user": user,
            "invoice": invoice,
            "line_items": line_items,
            "validations": validations,
            "audit_logs": audit_logs,
            "msg": msg,
        },
    )


@app.post("/invoices/{invoice_id}/update")
def update_invoice_fields(
    request: Request,
    invoice_id: int,
    supplier_name: str = Form(""),
    supplier_gstin: str = Form(""),
    invoice_number: str = Form(""),
    invoice_date: str = Form(""),
    place_of_supply: str = Form(""),
    taxable_value: float = Form(0.0),
    cgst_amount: float = Form(0.0),
    sgst_amount: float = Form(0.0),
    igst_amount: float = Form(0.0),
    total_amount: float = Form(0.0),
    is_reverse_charge: int = Form(0),
):
    """Save edited fields, record per-field audit log entries, and re-run GST validation."""
    with db_session() as conn:
        user = _require_user(request, conn)
        old = conn.execute("SELECT * FROM invoices WHERE id = ?", (invoice_id,)).fetchone()
        if not old:
            raise HTTPException(status_code=404, detail="Invoice not found")
        ensure_client_access(conn, user, old["client_id"])

        new_values = {
            "supplier_name": supplier_name.strip(),
            "supplier_gstin": supplier_gstin.strip().upper(),
            "invoice_number": invoice_number.strip(),
            "invoice_date": invoice_date.strip(),
            "place_of_supply": place_of_supply.strip().zfill(2) if place_of_supply.strip().isdigit() else place_of_supply.strip(),
            "taxable_value": round(float(taxable_value), 2),
            "cgst_amount": round(float(cgst_amount), 2),
            "sgst_amount": round(float(sgst_amount), 2),
            "igst_amount": round(float(igst_amount), 2),
            "total_amount": round(float(total_amount), 2),
            "is_reverse_charge": 1 if is_reverse_charge else 0,
        }

        changed = 0
        for field, new_val in new_values.items():
            old_val = old[field]
            if isinstance(new_val, float):
                is_diff = abs(float(old_val if old_val is not None else 0.0) - new_val) > 1e-6
            else:
                old_str = "" if old_val is None else str(old_val)
                is_diff = old_str != str(new_val)
            if is_diff:
                changed += 1
                conn.execute(
                    """
                    INSERT INTO audit_logs (invoice_id, user_id, action, field_name, old_value, new_value)
                    VALUES (?, ?, 'edit', ?, ?, ?)
                    """,
                    (invoice_id, user["id"], field, str(old_val), str(new_val)),
                )

        conn.execute(
            """
            UPDATE invoices
            SET supplier_name = ?, supplier_gstin = ?, invoice_number = ?,
                invoice_date = ?, place_of_supply = ?, taxable_value = ?,
                cgst_amount = ?, sgst_amount = ?, igst_amount = ?,
                total_amount = ?, is_reverse_charge = ?, updated_at = datetime('now')
            WHERE id = ?
            """,
            (
                new_values["supplier_name"],
                new_values["supplier_gstin"],
                new_values["invoice_number"],
                new_values["invoice_date"],
                new_values["place_of_supply"],
                new_values["taxable_value"],
                new_values["cgst_amount"],
                new_values["sgst_amount"],
                new_values["igst_amount"],
                new_values["total_amount"],
                new_values["is_reverse_charge"],
                invoice_id,
            ),
        )
        conn.execute(
            "UPDATE documents SET status = 'uploaded' WHERE id = ? AND status IN ('approved', 'rejected')",
            (old["document_id"],),
        )
        validate_invoice(conn, invoice_id)

    return RedirectResponse(
        url=f"/invoices/{invoice_id}?msg=Saved+{changed}+field+change(s)+and+re-validated",
        status_code=303,
    )


@app.post("/invoices/{invoice_id}/approve")
def approve_invoice(request: Request, invoice_id: int):
    """Approve an invoice for ledger export."""
    with db_session() as conn:
        user = _require_user(request, conn)
        row = conn.execute(
            """
            SELECT i.client_id, i.document_id, d.status
            FROM invoices i JOIN documents d ON d.id = i.document_id
            WHERE i.id = ?
            """,
            (invoice_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Invoice not found")
        ensure_client_access(conn, user, row["client_id"])
        conn.execute("UPDATE documents SET status = 'approved' WHERE id = ?", (row["document_id"],))
        conn.execute(
            """
            INSERT INTO audit_logs (invoice_id, user_id, action, field_name, old_value, new_value)
            VALUES (?, ?, 'approve', 'status', ?, 'approved')
            """,
            (invoice_id, user["id"], row["status"]),
        )
    return RedirectResponse(url=f"/invoices/{invoice_id}?msg=Invoice+approved+for+export", status_code=303)


@app.post("/invoices/{invoice_id}/reject")
def reject_invoice(request: Request, invoice_id: int):
    """Reject an invoice."""
    with db_session() as conn:
        user = _require_user(request, conn)
        row = conn.execute(
            """
            SELECT i.client_id, i.document_id, d.status
            FROM invoices i JOIN documents d ON d.id = i.document_id
            WHERE i.id = ?
            """,
            (invoice_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Invoice not found")
        ensure_client_access(conn, user, row["client_id"])
        conn.execute("UPDATE documents SET status = 'rejected' WHERE id = ?", (row["document_id"],))
        conn.execute(
            """
            INSERT INTO audit_logs (invoice_id, user_id, action, field_name, old_value, new_value)
            VALUES (?, ?, 'reject', 'status', ?, 'rejected')
            """,
            (invoice_id, user["id"], row["status"]),
        )
    return RedirectResponse(url=f"/invoices/{invoice_id}?msg=Invoice+rejected", status_code=303)


@app.get("/export/csv")
def download_csv(request: Request, client_id: int, fy_id: int):
    """Download approved invoices as CSV."""
    with db_session() as conn:
        user = _require_user(request, conn)
        ensure_client_access(conn, user, client_id)
        csv_text = export_approved_csv(conn, client_id, fy_id)
    return Response(
        content=csv_text,
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="gst_approved_client_{client_id}_fy_{fy_id}.csv"'},
    )


@app.get("/export/tally-xml")
def download_tally_xml(request: Request, client_id: int, fy_id: int):
    """Download approved invoices as Tally-compatible Purchase Voucher XML."""
    with db_session() as conn:
        user = _require_user(request, conn)
        ensure_client_access(conn, user, client_id)
        xml_text = export_tally_xml(conn, client_id, fy_id)
    return Response(
        content=xml_text,
        media_type="application/xml",
        headers={"Content-Disposition": f'attachment; filename="tally_vouchers_client_{client_id}_fy_{fy_id}.xml"'},
    )


@app.get("/register", response_class=HTMLResponse)
def monthly_register(request: Request, client_id: int, fy_id: int):
    """Render the Monthly Purchase Register for approved invoices."""
    with db_session() as conn:
        user = get_current_user(request, conn)
        if not user:
            return RedirectResponse(url="/login", status_code=303)
        ensure_client_access(conn, user, client_id)

        client = conn.execute("SELECT * FROM clients WHERE id = ?", (client_id,)).fetchone()
        fy = conn.execute("SELECT * FROM financial_years WHERE id = ?", (fy_id,)).fetchone()
        if not client or not fy:
            raise HTTPException(status_code=404, detail="Client or Financial Year not found")
        register = build_monthly_register(conn, client_id, fy_id)

    return templates.TemplateResponse(
        request,
        "register.html",
        {"user": user, "client": client, "fy": fy, "register": register},
    )


@app.get("/export/register-csv")
def download_register_csv(request: Request, client_id: int, fy_id: int):
    """Download Monthly Purchase Register summary as CSV."""
    with db_session() as conn:
        user = _require_user(request, conn)
        ensure_client_access(conn, user, client_id)
        csv_text = export_register_csv(conn, client_id, fy_id)
    return Response(
        content=csv_text,
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="purchase_register_client_{client_id}_fy_{fy_id}.csv"'},
    )


@app.get("/documents/{document_id}/file")
def serve_document(request: Request, document_id: int):
    """Serve an uploaded document file for inline viewing."""
    with db_session() as conn:
        user = _require_user(request, conn)
        doc = conn.execute(
            "SELECT client_id, file_path, filename, file_type FROM documents WHERE id = ?",
            (document_id,),
        ).fetchone()
        if not doc or not Path(doc["file_path"]).exists():
            raise HTTPException(status_code=404, detail="Document file not found")
        ensure_client_access(conn, user, doc["client_id"])
    media_type = "application/pdf" if doc["file_type"] == "pdf" else "image/png"
    return FileResponse(doc["file_path"], media_type=media_type, filename=doc["filename"])
