"""Multi-format GST invoice extraction: PDF text, Tesseract OCR for scans/images, and optional LLM."""

import json
import re
import shutil
from datetime import datetime
from pathlib import Path

import pymupdf
import httpx
import pytesseract
from PIL import Image, ImageOps

from app.config import LLM_API_KEY, LLM_BASE_URL, LLM_MODEL
from app.models import ExtractedInvoice, ExtractedLineItem


def _preprocess_image_for_ocr(img: Image.Image) -> Image.Image:
    """Convert to grayscale, boost contrast, and upscale small images for better OCR."""
    gray = ImageOps.grayscale(img)
    gray = ImageOps.autocontrast(gray)
    if gray.width < 1500:
        scale = 1500 / gray.width
        gray = gray.resize((int(gray.width * scale), int(gray.height * scale)), Image.Resampling.BICUBIC)
    return gray


def ocr_image(img: Image.Image) -> str:
    """Run Tesseract OCR on a PIL Image."""
    if not shutil.which("tesseract"):
        raise RuntimeError(
            "Tesseract OCR binary not found on PATH. Install it (e.g. 'brew install tesseract' or 'apt install tesseract-ocr')."
        )
    processed = _preprocess_image_for_ocr(img)
    return pytesseract.image_to_string(processed, config="--psm 6")


def extract_text_from_pdf(file_path: Path) -> tuple[str, str]:
    """Extract text from a PDF, falling back to OCR if it appears to be a scanned PDF."""
    doc = pymupdf.open(str(file_path))
    try:
        pages_text = [page.get_text("text") for page in doc]
        combined = "\n".join(pages_text).strip()
        if len(re.sub(r"\s+", "", combined)) >= 40:
            return combined, "pdf_text"

        # Scanned PDF fallback: render pages and OCR
        ocr_pages: list[str] = []
        mat = pymupdf.Matrix(2.0, 2.0)
        for page in doc:
            pix = page.get_pixmap(matrix=mat)
            img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
            ocr_pages.append(ocr_image(img))
        return "\n".join(ocr_pages).strip(), "pdf_ocr"
    finally:
        doc.close()


def extract_text_from_image(file_path: Path) -> tuple[str, str]:
    """Extract text from a PNG/JPG invoice image using Tesseract OCR."""
    with Image.open(file_path) as img:
        return ocr_image(img).strip(), "image_ocr"


def _normalize_date(raw: str) -> str:
    raw = (raw or "").strip()
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y"):
        try:
            return datetime.strptime(raw, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return raw


def _find_first(pattern: str, text: str, flags: int = re.IGNORECASE) -> str:
    match = re.search(pattern, text, flags)
    return match.group(1).strip() if match else ""


def _find_amount(label_pattern: str, text: str) -> float:
    pattern = rf"{label_pattern}\s*[:\-]?\s*(?:INR|Rs\.?|₹)?\s*([0-9,]+\.[0-9]{{2}}|[0-9,]+)"
    match = re.search(pattern, text, re.IGNORECASE)
    if not match:
        return 0.0
    try:
        return float(match.group(1).replace(",", ""))
    except ValueError:
        return 0.0


def parse_invoice_text(text: str, source: str = "pdf_text") -> ExtractedInvoice:
    """Parse raw invoice text into a strict ExtractedInvoice schema."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]

    supplier_gstin = _find_first(r"Supplier\s+GSTIN\s*[:\-]?\s*([0-9A-Z]{15})", text)
    recipient_gstin = _find_first(r"Recipient\s+GSTIN\s*[:\-]?\s*([0-9A-Z]{15})", text)

    if not supplier_gstin:
        all_gstins = re.findall(r"\b([0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][0-9A-Z]Z[0-9A-Z])\b", text.upper())
        if all_gstins:
            supplier_gstin = all_gstins[0]
        if len(all_gstins) > 1 and not recipient_gstin:
            recipient_gstin = all_gstins[1]

    invoice_number = _find_first(r"Invoice\s*(?:No\.?|Number|#)\s*[:\-]?\s*([A-Z0-9\-\/]+)", text)
    raw_date = _find_first(r"(?:Invoice\s*)?Date\s*[:\-]?\s*(\d{4}-\d{2}-\d{2}|\d{2}[./-]\d{2}[./-]\d{4})", text)
    invoice_date = _normalize_date(raw_date)
    place_of_supply = _find_first(r"Place\s+of\s+Supply\s*[:\-]?\s*(\d{2})", text)

    supplier_name = ""
    for idx, line in enumerate(lines):
        if "supplier gstin" in line.lower() and idx > 0:
            candidate = lines[idx - 1]
            # Strip trailing "Date: ..." if OCR merged columns onto one line
            candidate = re.split(r"\s+(?:Invoice\s*)?Date\s*[:\-]", candidate, flags=re.IGNORECASE)[0].strip()
            if "tax invoice" not in candidate.lower() and "original" not in candidate.lower():
                supplier_name = candidate
                break

    taxable_value = _find_amount(r"Taxable\s+Value", text)
    cgst_amount = _find_amount(r"CGST", text)
    sgst_amount = _find_amount(r"SGST", text)
    igst_amount = _find_amount(r"IGST", text)
    total_amount = _find_amount(r"Grand\s+Total(?:\s*\(INR\))?", text)
    if total_amount == 0.0:
        total_amount = _find_amount(r"Total\s+Amount", text)

    reverse_charge_raw = _find_first(r"Reverse\s+Charge\s*[:\-]?\s*(Yes|No)", text)
    is_reverse_charge = reverse_charge_raw.lower() == "yes"

    # Parse line items: match both PDF layout (with Rate) and image layout (without Rate)
    line_items: list[ExtractedLineItem] = []
    pdf_item_re = re.compile(
        r"^(?P<desc>.+?)\s+(?P<hsn>\d{4,8})\s+(?P<qty>\d+(?:\.\d+)?)\s+"
        r"(?P<rate>[0-9,]+\.\d{2})\s+(?P<taxable>[0-9,]+\.\d{2})\s+"
        r"(?P<gst>\d+(?:\.\d+)?)%\s+(?P<total>[0-9,]+\.\d{2})$"
    )
    img_item_re = re.compile(
        r"^(?P<desc>.+?)\s+(?P<hsn>\d{4,8})\s+(?P<qty>\d+(?:\.\d+)?)\s+"
        r"(?P<taxable>[0-9,]+\.\d{2})\s+(?P<gst>\d+(?:\.\d+)?)%\s+(?P<total>[0-9,]+\.\d{2})$"
    )
    for line in lines:
        m = pdf_item_re.match(line)
        if m:
            line_items.append(
                ExtractedLineItem(
                    description=m.group("desc").strip(),
                    hsn_sac=m.group("hsn"),
                    quantity=float(m.group("qty")),
                    rate=float(m.group("rate").replace(",", "")),
                    taxable_value=float(m.group("taxable").replace(",", "")),
                    tax_rate=float(m.group("gst")),
                    total=float(m.group("total").replace(",", "")),
                )
            )
            continue
        m2 = img_item_re.match(line)
        if m2:
            qty = float(m2.group("qty"))
            taxable = float(m2.group("taxable").replace(",", ""))
            line_items.append(
                ExtractedLineItem(
                    description=m2.group("desc").strip(),
                    hsn_sac=m2.group("hsn"),
                    quantity=qty,
                    rate=round(taxable / qty, 2) if qty > 0 else 0.0,
                    taxable_value=taxable,
                    tax_rate=float(m2.group("gst")),
                    total=float(m2.group("total").replace(",", "")),
                )
            )

    # Fallback: stacked multi-line PDF cells (Description / HSN / Qty / Rate / Taxable / GST% / Total)
    if not line_items:
        i = 0
        while i + 6 < len(lines):
            desc_l, hsn_l, qty_l, rate_l, tax_l, gst_l, tot_l = lines[i : i + 7]
            if (
                re.fullmatch(r"\d{4,8}", hsn_l)
                and re.fullmatch(r"\d+(?:\.\d+)?", qty_l)
                and re.fullmatch(r"[0-9,]+\.\d{2}", rate_l)
                and re.fullmatch(r"[0-9,]+\.\d{2}", tax_l)
                and re.fullmatch(r"\d+(?:\.\d+)?%", gst_l)
                and re.fullmatch(r"[0-9,]+\.\d{2}", tot_l)
            ):
                line_items.append(
                    ExtractedLineItem(
                        description=desc_l,
                        hsn_sac=hsn_l,
                        quantity=float(qty_l),
                        rate=float(rate_l.replace(",", "")),
                        taxable_value=float(tax_l.replace(",", "")),
                        tax_rate=float(gst_l.rstrip("%")),
                        total=float(tot_l.replace(",", "")),
                    )
                )
                i += 7
                continue
            i += 1

    found_core = sum(
        bool(x)
        for x in [supplier_gstin, invoice_number, invoice_date, place_of_supply, taxable_value, total_amount]
    )
    confidence = round(found_core / 6.0, 2)

    return ExtractedInvoice(
        supplier_name=supplier_name,
        supplier_gstin=supplier_gstin.upper(),
        recipient_gstin=recipient_gstin.upper(),
        invoice_number=invoice_number,
        invoice_date=invoice_date,
        place_of_supply=place_of_supply.zfill(2) if place_of_supply.isdigit() else place_of_supply,
        taxable_value=taxable_value,
        cgst_amount=cgst_amount,
        sgst_amount=sgst_amount,
        igst_amount=igst_amount,
        total_amount=total_amount,
        is_reverse_charge=is_reverse_charge,
        line_items=line_items,
        extraction_source=source,
        confidence=confidence,
    )


def _extract_with_llm(text: str, base_source: str) -> ExtractedInvoice | None:
    """Optional OpenAI-compatible / Ollama structured JSON extraction."""
    if not (LLM_API_KEY or LLM_BASE_URL):
        return None

    base_url = (LLM_BASE_URL or "https://api.openai.com/v1").rstrip("/")
    model = LLM_MODEL or "gpt-4o-mini"
    headers = {"Content-Type": "application/json"}
    if LLM_API_KEY:
        headers["Authorization"] = f"Bearer {LLM_API_KEY}"

    schema_hint = (
        "Return ONLY valid JSON matching keys: supplier_name, supplier_gstin, recipient_gstin, "
        "invoice_number, invoice_date (YYYY-MM-DD), place_of_supply (2-digit state code), "
        "taxable_value, cgst_amount, sgst_amount, igst_amount, total_amount, is_reverse_charge (bool), "
        "line_items (list of {description, hsn_sac, quantity, rate, taxable_value, tax_rate, total})."
    )
    payload = {
        "model": model,
        "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": f"Extract Indian GST purchase invoice fields. {schema_hint}"},
            {"role": "user", "content": text[:8000]},
        ],
    }

    try:
        with httpx.Client(timeout=20.0) as client:
            resp = client.post(f"{base_url}/chat/completions", headers=headers, json=payload)
            resp.raise_for_status()
            content = resp.json()["choices"][0]["message"]["content"]
            data = json.loads(content)
            data["extraction_source"] = f"{base_source}+llm"
            data["confidence"] = 0.95
            return ExtractedInvoice.model_validate(data)
    except Exception:
        return None


def extract_invoice_from_file(file_path: Path) -> ExtractedInvoice:
    """Extract structured invoice data from a PDF or image file."""
    ext = file_path.suffix.lower()
    if ext == ".pdf":
        text, source = extract_text_from_pdf(file_path)
    else:
        text, source = extract_text_from_image(file_path)

    llm_result = _extract_with_llm(text, source)
    if llm_result is not None:
        return llm_result
    return parse_invoice_text(text, source=source)
