# GST Invoice Inbox

A multi-client GST purchase invoice workbench for CA firms. Accounts staff upload or drop PDFs and scanned/photographed invoices, the app extracts structured fields, validates them against Indian GST rules, routes doubtful invoices to a side-by-side review queue, logs every edit, and exports approved invoices to CSV, Tally-compatible Purchase Voucher XML, and a Monthly Purchase Register.

---

## Features

- **Multi-Client & Financial Year Isolation**: Separate workspaces per client and financial year (`2025-26`). Staff users only see and access their assigned clients.
- **Multi-Format Extraction**:
  - Embedded-text PDFs parsed directly via `pymupdf`.
  - Scanned PDFs and PNG/JPG photos processed via Tesseract OCR (`pytesseract` + `Pillow` preprocessing).
  - Strict Pydantic schema (`ExtractedInvoice`) with optional OpenAI-compatible / Ollama LLM structured extraction via environment variables.
- **GST Validation Engine**:
  - `GSTIN_FORMAT_CHECKSUM`: 15-character format and mod-36 check digit verification.
  - `STATE_POS_MATCH`: State code validity and Place of Supply vs. client state.
  - `TAX_SPLIT_LOGIC`: Intra-state CGST + SGST equal split vs. inter-state IGST.
  - `LINE_TOTALS_CHECK`: Line-item taxable sum and per-line tax arithmetic.
  - `INVOICE_TOTAL_ROUNDING`: Grand total within ±₹1.00 of taxable + taxes.
  - `DUPLICATE_INVOICE`: Duplicate `(supplier_gstin, invoice_number)` detection within the same client and financial year.
- **Side-by-Side Review Queue & Audit Log**: View the source PDF/image next to editable fields and plain-English rule explanations. Every field edit, approval, and rejection is recorded in `audit_logs`.
- **Ledger Exports**:
  - Approved Invoices CSV
  - Tally-compatible Purchase Voucher XML (`ENVELOPE` → `VOUCHER` with balanced `ALLLEDGERENTRIES.LIST`)
  - Monthly Purchase Register (web summary + CSV download)
- **Bulk Upload & Watched Folder**: Upload multiple files at once or scan a configured `WATCH_DIR`.

---

## Prerequisites

- **Option A (Local Python)**: Python 3.11+ and `tesseract` OCR binary (optional for text PDFs; required for scanned PDFs and PNG/JPG images).
  - macOS: `brew install tesseract`
  - Ubuntu/Debian: `sudo apt-get update && sudo apt-get install -y tesseract-ocr`
- **Option B (Docker)**: Docker & Docker Compose (includes `tesseract-ocr` out of the box).

---

## Quick Install & Run (Under 5 Minutes)

### Option A: One-Command Local Install

```bash
./install.sh
```

This creates `.venv`, installs dependencies from `requirements.txt`, creates `.env` from `.env.example`, initializes SQLite (`data/gst_inbox.db`), and seeds **3 sample clients** and **150 synthetic GST invoices** (105 PDFs + 45 photographed-style PNGs with planted errors).

Start the server:

```bash
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8001
```

Open **http://127.0.0.1:8001** in your browser.

### Option B: Docker Compose

```bash
docker compose up --build
```

Open **http://127.0.0.1:8001** in your browser.

---

## Default Accounts

| Username | Password | Role | Client Access |
|---|---|---|---|
| `admin` | `admin123` | `admin` | All clients (`Acme Traders Pvt Ltd`, `Bharat Manufacturing Co`, `Zenith Retail LLP`) |
| `staff_acme` | `acme123` | `staff` | `Acme Traders Pvt Ltd` only |
| `staff_bharat` | `bharat123` | `staff` | `Bharat Manufacturing Co` only |
| `staff_zenith` | `zenith123` | `staff` | `Zenith Retail LLP` only |

---

## Configuration (`.env`)

Copy `.env.example` to `.env` to customize settings:

| Variable | Default | Description |
|---|---|---|
| `APP_SECRET_KEY` | `dev-secret-key-...` | Secret key used to sign session cookies. Change in production. |
| `DATABASE_PATH` | `data/gst_inbox.db` | Path to SQLite database file. |
| `UPLOAD_DIR` | `data/uploads` | Directory where uploaded invoice files are stored. |
| `MAX_UPLOAD_MB` | `15` | Maximum upload file size in MB. |
| `WATCH_DIR` | *(empty)* | Optional folder path to scan for new PDFs/images via the **Scan Watched Folder** button. |
| `LLM_API_KEY` | *(empty)* | Optional OpenAI-compatible API key for LLM-assisted structured extraction. |
| `LLM_BASE_URL` | *(empty)* | Optional base URL (e.g. `http://localhost:11434/v1` for Ollama). |
| `LLM_MODEL` | *(empty)* | Optional model name (defaults to `gpt-4o-mini` when `LLM_API_KEY` is set). |

---

## Usage Walkthrough

1. **Sign In**: Log in at `/login` (e.g., `admin / admin123` or `staff_acme / acme123`).
2. **Dashboard & Filters**: View status counts (`Needs Review`, `Ready (Clean)`, `Approved`, `Rejected`, `Errors`). Click any status card to filter the inbox.
3. **Upload Invoices**: Select a client and financial year, choose one or more `.pdf`, `.png`, `.jpg`, or `.jpeg` files, and click **Upload & Validate**.
4. **Review & Fix Errors**: Click **Review** on any `needs_review` invoice. Compare the source document on the left with the extracted fields on the right, fix any flagged field, click **Save & Re-validate**, and inspect the **Audit Log**.
5. **Approve & Export**: Approve individual invoices or click **Approve Clean** to batch-approve passing invoices. Use **Export CSV**, **Export Tally XML**, or **Monthly Register** to download ledger-ready outputs.

---

## Running Tests & Accuracy Report

Run the full automated test suite:

```bash
.venv/bin/pytest -v
```

Generate the field-level extraction accuracy report (`docs/accuracy_report.md`):

```bash
.venv/bin/python scripts/accuracy_report.py
```

---

## Troubleshooting

- **Port 8000 already in use**: Run with `--port 8001` (or any free port), e.g. `.venv/bin/uvicorn app.main:app --port 8001`.
- **Image/scan uploads show `error: Tesseract OCR binary not found on PATH`**: Install `tesseract` (`brew install tesseract` on macOS, `sudo apt-get install tesseract-ocr` on Linux) or run via Docker (`docker compose up --build`).
- **Reset database and sample data**: Delete `data/gst_inbox.db` and `data/uploads/`, then re-run `.venv/bin/python scripts/seed_samples.py`.

---

## Uninstall

To remove the application and all local data:

```bash
rm -rf .venv data/ sample_data/ .env
```

If running via Docker:

```bash
docker compose down -v --rmi local
```
