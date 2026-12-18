#!/usr/bin/env bash
set -euo pipefail

echo "=== GST Invoice Inbox Installer ==="

if ! command -v python3 >/dev/null 2>&1; then
  echo "Error: python3 is required (Python 3.11+)."
  exit 1
fi

if [ ! -d ".venv" ]; then
  echo "Creating virtual environment (.venv)..."
  python3 -m venv .venv
fi

echo "Installing Python dependencies..."
.venv/bin/pip install --upgrade pip >/dev/null
.venv/bin/pip install -r requirements.txt

if [ ! -f ".env" ] && [ -f ".env.example" ]; then
  cp .env.example .env
  echo "Created .env from .env.example"
fi

if ! command -v tesseract >/dev/null 2>&1; then
  echo "Warning: 'tesseract' OCR binary not found on PATH."
  echo "  PDFs will extract normally, but scanned/image OCR requires Tesseract:"
  echo "  macOS: brew install tesseract | Ubuntu/Debian: sudo apt-get install -y tesseract-ocr"
fi

echo "Initializing database and seeding 150 synthetic sample invoices..."
.venv/bin/python scripts/seed_samples.py

echo ""
echo "Install complete!"
echo "Start the app with:"
echo "  .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8001"
echo ""
echo "Default logins:"
echo "  admin / admin123       (all clients)"
echo "  staff_acme / acme123   (Acme Traders Pvt Ltd only)"
echo "  staff_bharat / bharat123 (Bharat Manufacturing Co only)"
