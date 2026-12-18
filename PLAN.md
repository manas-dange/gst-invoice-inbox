# GST Invoice Inbox — 5-Day Build Plan

A multi-client GST purchase invoice inbox for CA firms: upload PDFs and scans, extract structured fields, validate against Indian GST rules, route doubtful invoices to a side-by-side review queue, and export approved batches to CSV, Tally XML, and Monthly Purchase Register.

## Architecture (Simple & Self-Contained)

- **Backend & UI**: Python 3.11+ with FastAPI, Jinja2 server-rendered templates, and minimal vanilla JS (no complex frontend build chain).
- **Database**: SQLite (single-file DB with foreign keys enabled, zero external DB setup).
- **PDF & OCR**: `pymupdf` (`fitz`) for direct PDF text extraction and PDF-to-image rendering; `pytesseract` + `Pillow` for scanned/photographed invoices.
- **Structured Extraction**: Strict Pydantic schema (`InvoiceExtraction`) powered by a deterministic layout/regex extractor (works offline out of the box) with optional LLM API / Ollama structured extraction when configured via environment variables.
- **Packaging**: Single-command local install (`./install.sh` / `uv` or `pip`) + `Dockerfile` for clean-machine reproducibility.

---

## Day 1: Data Model, Synthetic Dataset & Thin Slice

**Goal**: Working app skeleton, complete SQLite schema, 150 synthetic GST invoices (PDFs + photographed-style images with planted errors), and a working single-PDF upload → extract → display page.

- [x] **1.1 Project Setup**
  - Initialize Python project (`pyproject.toml`, `requirements.txt`, `.gitignore`, `.env.example`).
  - Create clean directory layout: `app/` (`db.py`, `models.py`, `extractor.py`, `main.py`), `app/templates/`, `app/static/`, `scripts/`, `tests/`, `sample_data/`.
- [x] **1.2 Data Model (`app/db.py`, `app/models.py`)**
  - `users`: id, username, password_hash, full_name, role (`admin` | `staff`), created_at.
  - `user_clients`: user_id, client_id (per-client access control).
  - `clients`: id, name, gstin, state_code, created_at.
  - `financial_years`: id, client_id, label (e.g. `2025-26`), start_date, end_date.
  - `documents`: id, client_id, fy_id, filename, file_path, file_type (`pdf` | `image`), file_size, file_hash, uploaded_by, uploaded_at, status (`uploaded` | `processing` | `needs_review` | `approved` | `rejected` | `error`), error_message.
  - `invoices`: id, document_id, client_id, fy_id, supplier_name, supplier_gstin, invoice_number, invoice_date, place_of_supply, taxable_value, cgst_amount, sgst_amount, igst_amount, total_amount, is_reverse_charge, extraction_source, confidence, updated_at.
  - `line_items`: id, invoice_id, description, hsn_sac, quantity, rate, taxable_value, tax_rate, cgst, sgst, igst, total.
  - `validation_results`: id, invoice_id, rule_code, severity (`error` | `warning`), passed, message, field_name.
  - `audit_logs`: id, invoice_id, user_id, action, field_name, old_value, new_value, created_at.
- [x] **1.3 Synthetic GST Invoice Generator (`scripts/generate_samples.py`)**
  - Generate **150 realistic Indian GST purchase invoices** across 3 sample clients (`Acme Traders Pvt Ltd`, `Bharat Manufacturing Co`, `Zenith Retail LLP`) in FY `2025-26`.
  - Mix of **text PDFs** (via `reportlab`) and **photographed/scanned-style images** (rendered via `Pillow` with slight rotation, paper texture/noise, and lighting gradient).
  - Include valid-format fake GSTINs (passing the official mod-36 checksum) and realistic HSN codes, GST rates (5%, 12%, 18%, 28%), intra-state (CGST+SGST) and inter-state (IGST) bills.
  - Plant specific, labeled errors in ~35% of invoices (saved in `sample_data/manifest.json` for accuracy & validation testing):
    - Wrong GSTIN checksum / invalid format
    - State code vs. Place of Supply mismatch
    - CGST + SGST vs. IGST split mismatch (intra-state charged IGST or inter-state charged CGST/SGST)
    - Line-item sum / arithmetic total mismatch
    - Rounding discrepancy beyond tolerance
    - Duplicate invoice numbers within the same client & financial year
- [x] **1.4 Day 1 Thin Slice (`app/main.py`, `app/extractor.py`, templates)**
  - Start FastAPI app with `/health` endpoint and basic upload page.
  - Upload one PDF → save to local storage → extract text with `pymupdf` → parse fields into Pydantic schema → save to SQLite → display extracted fields + document preview on `/invoices/{id}`.

---

## Day 2: OCR, Structured Extraction & GST Validation Engine

**Goal**: Full extraction pipeline (PDF text + Tesseract OCR for scans/images + optional LLM) and complete GST validation rules with duplicate detection.

- [x] **2.1 OCR & Multi-Format Extraction (`app/extractor.py`)**
  - Detect text-based PDF vs. scanned PDF (low/empty text) vs. image (`png`, `jpg`, `jpeg`).
  - Run `pytesseract` with preprocessing (grayscale, contrast/thresholding) on scans/images.
  - Strict Pydantic schema (`ExtractedInvoice`, `ExtractedLineItem`) with field-level normalization (dates, amounts, GSTIN uppercase/trim).
  - Optional LLM structured extraction adapter (OpenAI-compatible / Gemini / Ollama) behind `LLM_API_KEY` / `LLM_BASE_URL` env vars, falling back cleanly to deterministic parser.
- [x] **2.2 GST Validation Engine (`app/validator.py`)**
  - `GSTIN_FORMAT_CHECKSUM`: 15-char regex + official mod-36 check digit verification (for both supplier and client/recipient GSTIN).
  - `STATE_POS_MATCH`: Validate supplier/recipient state codes (01–38) and Place of Supply logic.
  - `TAX_SPLIT_LOGIC`: Intra-state (supplier state == POS) must use CGST + SGST (equal split) and IGST == 0; inter-state (supplier state != POS) must use IGST and CGST == SGST == 0.
  - `LINE_TOTALS_CHECK`: Sum of line taxable values == invoice taxable value; line tax amounts match rate.
  - `INVOICE_TOTAL_ROUNDING`: `taxable_value + cgst + sgst + igst` matches `total_amount` within ±₹1.00 rounding tolerance.
  - `DUPLICATE_INVOICE`: Detect same `(client_id, fy_id, supplier_gstin, invoice_number)` across existing invoices.
  - Route invoices with any failed `error` rule to `needs_review`; clean ones can be auto-flagged `ready_to_approve` or `approved` per client setting.
- [x] **2.3 Bulk Upload & Watched Folder**
  - Support multi-file upload in the UI.
  - Add a simple background/on-demand watched-folder poller (`WATCH_DIR` per client or subfolder) that ingests new PDFs/images automatically.

---

## Day 3: Review Queue, Exports & Processing Dashboard

**Goal**: End-to-end CA staff workflow from upload to review to Tally/CSV/register export.

- [x] **3.1 Processing Dashboard & Client Inbox**
  - Dashboard showing counts by status (`uploaded`, `needs_review`, `approved`, `rejected`, `error`) scoped to client & financial year.
  - Filterable invoice table with status badges, supplier, invoice no, total, and failed rule count.
- [x] **3.2 Side-by-Side Review Queue (`/invoices/{id}`)**
  - Left pane: embedded PDF viewer or high-res image viewer with zoom.
  - Right pane: editable extracted fields + line items + list of every validation rule (passed/failed with plain-English explanation).
  - Re-run validation on save; record every field change in `audit_logs` (`old_value` → `new_value`, user, timestamp).
  - Actions: **Save & Re-validate**, **Approve**, **Reject**.
- [x] **3.3 Exports (`app/exporter.py`)**
  - **CSV Export**: Approved invoices for selected client & FY (all header + tax columns).
  - **Tally-Compatible XML Export**: Standard Tally `ENVELOPE` → `BODY` → `IMPORTDATA` → `REQUESTDATA` → `TALLYMESSAGE` Purchase Voucher XML, plus an XSD/XML structure validator check.
  - **Monthly Purchase Register**: Month-wise summary + invoice breakdown (taxable, CGST, SGST, IGST, total) matching approved invoices exactly.

---

## Day 4: Auth, Isolation, Packaging & Automated Tests

**Goal**: Multi-client security, one-command install with sample data, and comprehensive test suite + accuracy report.

- [x] **4.1 Authentication & Per-Client Isolation (`app/auth.py`)**
  - Login/logout with `scrypt`/`bcrypt` hashed passwords and signed HTTP-only session cookies.
  - Seed default users (`admin`, `staff_acme`, `staff_bharat`) with clear credentials in README.
  - Enforce client-level authorization on every route (inbox, document view/download, review, export, dashboard): staff of Client A get `403`/`404` on Client B.
  - File upload hardening: allowed extensions/MIME types (`.pdf`, `.png`, `.jpg`, `.jpeg`), max file size limit (e.g. 15 MB), safe filename sanitization.
- [x] **4.2 One-Command Install & Sample Seeding**
  - `install.sh` (or `Makefile`): creates venv, installs dependencies, initializes SQLite DB, generates/loads 3 sample clients + 150 synthetic invoices, runs initial extraction/validation.
  - `Dockerfile` and `docker-compose.yml` for containerized zero-friction run.
- [x] **4.3 Tests & Extraction Accuracy Report (`tests/`, `scripts/accuracy_report.py`)**
  - Unit tests for every GST validation rule (valid + planted-error cases).
  - Integration tests for auth/client isolation, audit logging, upload, review edit, CSV export, Tally XML schema validation, and monthly register totals.
  - Run extraction on all 150 synthetic invoices against `sample_data/manifest.json` and output a field-level extraction accuracy report (`docs/accuracy_report.md` / CLI output).

---

## Day 5: Polish, Documentation & Release

**Goal**: Fix weakest extraction fields, verify clean-machine install from README alone, and package release.

- [x] **5.1 Accuracy Tuning & UI Polish**
  - Inspect worst-performing fields from Day 4 accuracy report (especially on photographed-style images) and improve regex/OCR preprocessing.
  - Polish empty states, error messages, inline help, and consistent labels across all screens.
- [x] **5.2 Documentation**
  - Write `README.md`: overview, prerequisites, 1-command install, configuration (`.env` / optional LLM), usage walkthrough, troubleshooting, and uninstall.
  - Write `CHANGELOG.md` for `v1.0.0`.
- [x] **5.3 Clean-Machine Verification & Release Artifact**
  - Test fresh install from `README.md` in a clean directory/container.
  - Run full `pytest` suite and accuracy report.
  - Package versioned release zip (`gst-invoice-inbox-v1.0.0.zip`) with source, `README.md`, `CHANGELOG.md`, `sample_data/`, and accuracy report.
