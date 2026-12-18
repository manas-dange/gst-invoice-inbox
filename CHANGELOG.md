# Changelog

All notable changes to **GST Invoice Inbox** are documented in this file.

## [1.0.0] - 2026-12-18

### Added
- Multi-client workspace with SQLite schema (`users`, `clients`, `user_clients`, `financial_years`, `documents`, `invoices`, `line_items`, `validation_results`, `audit_logs`).
- Session-based authentication (`/login`, `/logout`) with `scrypt` password hashing, signed HTTP-only cookies, and strict per-client access isolation (`403 Forbidden` on unauthorized client access).
- Synthetic dataset generator (`scripts/generate_samples.py`) producing 150 GST purchase invoices (105 PDFs, 45 photographed-style PNGs) with labeled planted errors.
- Multi-format extraction (`app/extractor.py`): direct PDF text via `pymupdf`, scanned PDF & image OCR via `pytesseract` + `Pillow` preprocessing, and optional OpenAI-compatible / Ollama LLM structured extraction.
- GST validation engine (`app/validator.py`): GSTIN format & mod-36 checksum, state code vs. Place of Supply, CGST+SGST vs. IGST split logic, line-item totals, ±₹1.00 grand total rounding tolerance, and duplicate invoice detection per client & financial year.
- Side-by-side review queue (`/invoices/{id}`) with editable fields, rule-by-rule explanations, per-field audit logging, and single/batch approve & reject actions.
- Ledger exports (`app/exporter.py`): Approved Invoices CSV, Tally-compatible Purchase Voucher XML with structural & balance validation, and Monthly Purchase Register.
- Bulk upload, watched-folder scanner (`WATCH_DIR`), processing status dashboard, one-command installer (`install.sh`), `Dockerfile`, `docker-compose.yml`, extraction accuracy report (`docs/accuracy_report.md`), and `pytest` test suite.
