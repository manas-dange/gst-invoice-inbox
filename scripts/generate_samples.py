"""Generate 150 synthetic GST purchase invoices (PDFs + photographed-style images) with planted errors."""

import json
import random
import sys
from datetime import date, timedelta
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from app.gstin import STATE_CODES, make_valid_gstin  # noqa: E402

CLIENTS = [
    {"name": "Acme Traders Pvt Ltd", "gstin": make_valid_gstin("27", "AABCA1234E"), "state": "27"},
    {"name": "Bharat Manufacturing Co", "gstin": make_valid_gstin("29", "AABCB5678F"), "state": "29"},
    {"name": "Zenith Retail LLP", "gstin": make_valid_gstin("07", "AABCZ9012G"), "state": "07"},
]

SUPPLIERS = [
    ("Shree Ganesh Enterprises", "27", "AABCS1122K"),
    ("Kaveri Industrial Supplies", "29", "AAACK3344L"),
    ("Metro Office Solutions", "07", "AABCM5566M"),
    ("Narmada Packaging Pvt Ltd", "24", "AAACN7788N"),
    ("Dakshin Logistics & Freight", "33", "AABCD9900P"),
    ("Himalaya Paper Mills", "09", "AABCH2233Q"),
    ("Surya Electricals LLP", "27", "AABCS4455R"),
    ("Vindhya Steel & Hardware", "29", "AAACV6677T"),
    ("Capital IT Peripherals", "07", "AABCC8899U"),
    ("Deccan Chemicals Corp", "36", "AAACD1020V"),
]

ITEMS_CATALOG = [
    ("Corrugated Packaging Boxes", "4819", 18, 45.0),
    ("A4 Copier Paper 75 GSM (Ream)", "4802", 12, 240.0),
    ("Industrial Lubricant Oil (Litre)", "2710", 18, 380.0),
    ("LED Floodlight 50W", "9405", 18, 1250.0),
    ("Steel Fasteners & Bolts (Kg)", "7318", 18, 160.0),
    ("Barcode Thermal Labels (Roll)", "4821", 12, 320.0),
    ("Courier & Freight Charges", "9965", 18, 1800.0),
    ("Office Desk Chair Ergonomic", "9401", 18, 6500.0),
    ("Printer Toner Cartridge", "8443", 18, 2200.0),
    ("Cotton Packing Twine (Kg)", "5607", 5, 190.0),
    ("Split AC 1.5 Ton Inverter", "8415", 28, 34000.0),
    ("IT Support & Maintenance", "9983", 18, 8500.0),
]

ERROR_TYPES = [
    "bad_gstin_checksum",
    "state_pos_mismatch",
    "tax_split_mismatch",
    "line_total_mismatch",
    "total_rounding_error",
    "duplicate_invoice",
]


def _render_pdf(inv: dict, out_path: Path) -> None:
    """Render a clean, realistic GST tax invoice PDF using ReportLab."""
    c = canvas.Canvas(str(out_path), pagesize=A4)
    width, height = A4
    y = height - 45

    c.setFont("Helvetica-Bold", 15)
    c.drawString(40, y, "TAX INVOICE")
    c.setFont("Helvetica", 9)
    c.drawRightString(width - 40, y, "Original for Recipient")
    y -= 24

    c.setFont("Helvetica-Bold", 11)
    c.drawString(40, y, inv["supplier_name"])
    c.setFont("Helvetica", 9.5)
    y -= 14
    c.drawString(40, y, f"Supplier GSTIN: {inv['supplier_gstin']}")
    y -= 14
    c.drawString(40, y, f"Supplier State: {inv['supplier_state']} ({STATE_CODES.get(inv['supplier_state'], '')})")

    # Right side invoice metadata
    meta_y = height - 69
    c.drawRightString(width - 40, meta_y, f"Invoice No: {inv['invoice_number']}")
    c.drawRightString(width - 40, meta_y - 14, f"Invoice Date: {inv['invoice_date']}")
    c.drawRightString(width - 40, meta_y - 28, f"Place of Supply: {inv['place_of_supply']} ({STATE_CODES.get(inv['place_of_supply'], 'Unknown')})")

    y -= 22
    c.line(40, y, width - 40, y)
    y -= 16

    c.setFont("Helvetica-Bold", 10)
    c.drawString(40, y, "Bill To:")
    c.setFont("Helvetica", 9.5)
    y -= 14
    c.drawString(40, y, inv["client_name"])
    y -= 14
    c.drawString(40, y, f"Recipient GSTIN: {inv['client_gstin']}")
    y -= 22

    # Table header
    c.line(40, y, width - 40, y)
    y -= 14
    c.setFont("Helvetica-Bold", 9)
    c.drawString(42, y, "Description")
    c.drawString(230, y, "HSN/SAC")
    c.drawRightString(315, y, "Qty")
    c.drawRightString(375, y, "Rate")
    c.drawRightString(450, y, "Taxable")
    c.drawRightString(500, y, "GST%")
    c.drawRightString(width - 42, y, "Total")
    y -= 6
    c.line(40, y, width - 40, y)
    y -= 14

    c.setFont("Helvetica", 9)
    for item in inv["line_items"]:
        c.drawString(42, y, item["description"][:32])
        c.drawString(230, y, item["hsn_sac"])
        c.drawRightString(315, y, f"{item['quantity']:.0f}")
        c.drawRightString(375, y, f"{item['rate']:.2f}")
        c.drawRightString(450, y, f"{item['taxable_value']:.2f}")
        c.drawRightString(500, y, f"{item['tax_rate']:.0f}%")
        c.drawRightString(width - 42, y, f"{item['total']:.2f}")
        y -= 16

    y -= 8
    c.line(40, y, width - 40, y)
    y -= 18

    # Totals block
    c.setFont("Helvetica", 9.5)
    c.drawRightString(460, y, "Taxable Value:")
    c.drawRightString(width - 42, y, f"{inv['taxable_value']:.2f}")
    y -= 15
    c.drawRightString(460, y, "CGST:")
    c.drawRightString(width - 42, y, f"{inv['cgst_amount']:.2f}")
    y -= 15
    c.drawRightString(460, y, "SGST:")
    c.drawRightString(width - 42, y, f"{inv['sgst_amount']:.2f}")
    y -= 15
    c.drawRightString(460, y, "IGST:")
    c.drawRightString(width - 42, y, f"{inv['igst_amount']:.2f}")
    y -= 18
    c.setFont("Helvetica-Bold", 11)
    c.drawRightString(460, y, "Grand Total (INR):")
    c.drawRightString(width - 42, y, f"{inv['total_amount']:.2f}")

    y -= 30
    c.setFont("Helvetica", 8.5)
    c.drawString(40, y, "Reverse Charge: No")
    c.drawString(40, y - 12, "This is a computer-generated synthetic GST invoice for testing.")
    c.save()


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Load a clean TrueType font on macOS/Linux, falling back to default."""
    candidates = [
        "/System/Library/Fonts/Helvetica.ttc",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _render_photo_image(inv: dict, out_path: Path, rng: random.Random) -> None:
    """Render a photographed-style GST invoice PNG with slight skew and lighting."""
    w, h = 1240, 1754
    img = Image.new("RGB", (w, h), color=(248, 246, 240))
    draw = ImageDraw.Draw(img)

    font_title = _load_font(34, bold=True)
    font_h = _load_font(24, bold=True)
    font_b = _load_font(21)

    y = 70
    draw.text((70, y), "TAX INVOICE", fill=(20, 20, 20), font=font_title)
    draw.text((880, y + 6), f"Invoice No: {inv['invoice_number']}", fill=(20, 20, 20), font=font_b)
    y += 55
    draw.text((70, y), inv["supplier_name"], fill=(15, 15, 15), font=font_h)
    draw.text((880, y), f"Date: {inv['invoice_date']}", fill=(20, 20, 20), font=font_b)
    y += 34
    draw.text((70, y), f"Supplier GSTIN: {inv['supplier_gstin']}", fill=(30, 30, 30), font=font_b)
    draw.text((880, y), f"Place of Supply: {inv['place_of_supply']}", fill=(20, 20, 20), font=font_b)
    y += 45

    draw.line([(70, y), (w - 70, y)], fill=(60, 60, 60), width=2)
    y += 22
    draw.text((70, y), f"Bill To: {inv['client_name']}", fill=(20, 20, 20), font=font_h)
    y += 32
    draw.text((70, y), f"Recipient GSTIN: {inv['client_gstin']}", fill=(30, 30, 30), font=font_b)
    y += 45

    draw.line([(70, y), (w - 70, y)], fill=(60, 60, 60), width=2)
    y += 18
    draw.text((70, y), "Description", fill=(20, 20, 20), font=font_h)
    draw.text((520, y), "HSN", fill=(20, 20, 20), font=font_h)
    draw.text((660, y), "Qty", fill=(20, 20, 20), font=font_h)
    draw.text((770, y), "Taxable", fill=(20, 20, 20), font=font_h)
    draw.text((930, y), "GST%", fill=(20, 20, 20), font=font_h)
    draw.text((1050, y), "Total", fill=(20, 20, 20), font=font_h)
    y += 34
    draw.line([(70, y), (w - 70, y)], fill=(60, 60, 60), width=2)
    y += 18

    for item in inv["line_items"]:
        draw.text((70, y), item["description"][:28], fill=(25, 25, 25), font=font_b)
        draw.text((520, y), item["hsn_sac"], fill=(25, 25, 25), font=font_b)
        draw.text((660, y), f"{item['quantity']:.0f}", fill=(25, 25, 25), font=font_b)
        draw.text((770, y), f"{item['taxable_value']:.2f}", fill=(25, 25, 25), font=font_b)
        draw.text((930, y), f"{item['tax_rate']:.0f}%", fill=(25, 25, 25), font=font_b)
        draw.text((1050, y), f"{item['total']:.2f}", fill=(25, 25, 25), font=font_b)
        y += 36

    y += 20
    draw.line([(70, y), (w - 70, y)], fill=(60, 60, 60), width=2)
    y += 28
    for label, val in [
        ("Taxable Value", inv["taxable_value"]),
        ("CGST", inv["cgst_amount"]),
        ("SGST", inv["sgst_amount"]),
        ("IGST", inv["igst_amount"]),
    ]:
        draw.text((760, y), f"{label}:", fill=(25, 25, 25), font=font_b)
        draw.text((1020, y), f"{val:.2f}", fill=(25, 25, 25), font=font_b)
        y += 34

    y += 8
    draw.text((760, y), "Grand Total (INR):", fill=(10, 10, 10), font=font_h)
    draw.text((1020, y), f"{inv['total_amount']:.2f}", fill=(10, 10, 10), font=font_h)

    # Photographed-style subtle rotation and slight blur
    angle = rng.uniform(-1.5, 1.5)
    img = img.rotate(angle, resample=Image.BICUBIC, fillcolor=(232, 230, 224))
    img = img.filter(ImageFilter.GaussianBlur(radius=0.4))
    img.save(out_path, format="PNG")


def generate_dataset(output_dir: Path, count: int = 150, seed: int = 42) -> list[dict]:
    """Generate `count` synthetic GST invoices and save manifest.json."""
    rng = random.Random(seed)
    output_dir.mkdir(parents=True, exist_ok=True)
    manifest: list[dict] = []
    start_date = date(2025, 4, 1)

    # Track clean invoices per client so we can plant realistic duplicates
    clean_history: dict[str, list[dict]] = {c["gstin"]: [] for c in CLIENTS}

    for idx in range(1, count + 1):
        client = CLIENTS[(idx - 1) % len(CLIENTS)]
        sup_name, sup_state, sup_pan = rng.choice(SUPPLIERS)
        sup_gstin = make_valid_gstin(sup_state, sup_pan)
        inv_date = (start_date + timedelta(days=rng.randint(0, 330))).isoformat()
        inv_no = f"INV-2526-{idx:04d}"
        pos = client["state"]

        # Build 1-3 line items
        num_items = rng.randint(1, 3)
        chosen = rng.sample(ITEMS_CATALOG, num_items)
        line_items = []
        taxable_sum = 0.0
        cgst_sum = 0.0
        sgst_sum = 0.0
        igst_sum = 0.0
        intra_state = sup_state == pos

        for desc, hsn, gst_rate, base_rate in chosen:
            qty = rng.randint(1, 15)
            rate = round(base_rate * rng.uniform(0.9, 1.15), 2)
            line_taxable = round(qty * rate, 2)
            tax_amt = round(line_taxable * gst_rate / 100.0, 2)
            if intra_state:
                cgst = round(tax_amt / 2.0, 2)
                sgst = round(tax_amt - cgst, 2)
                igst = 0.0
            else:
                cgst = 0.0
                sgst = 0.0
                igst = tax_amt
            line_total = round(line_taxable + cgst + sgst + igst, 2)
            line_items.append(
                {
                    "description": desc,
                    "hsn_sac": hsn,
                    "quantity": float(qty),
                    "rate": rate,
                    "taxable_value": line_taxable,
                    "tax_rate": float(gst_rate),
                    "cgst": cgst,
                    "sgst": sgst,
                    "igst": igst,
                    "total": line_total,
                }
            )
            taxable_sum = round(taxable_sum + line_taxable, 2)
            cgst_sum = round(cgst_sum + cgst, 2)
            sgst_sum = round(sgst_sum + sgst, 2)
            igst_sum = round(igst_sum + igst, 2)

        total_amount = round(taxable_sum + cgst_sum + sgst_sum + igst_sum, 2)
        planted_errors: list[str] = []

        # Plant errors on ~35% of invoices (after first 12 clean ones so duplicates have targets)
        if idx > 12 and rng.random() < 0.35:
            err = ERROR_TYPES[(idx // 3) % len(ERROR_TYPES)]
            if err == "bad_gstin_checksum":
                wrong_char = "X" if sup_gstin[-1] != "X" else "Y"
                sup_gstin = sup_gstin[:-1] + wrong_char
                planted_errors.append("bad_gstin_checksum")
            elif err == "state_pos_mismatch":
                other_states = [s for s in ["27", "29", "07", "24", "33"] if s != client["state"]]
                pos = rng.choice(other_states)
                planted_errors.append("state_pos_mismatch")
            elif err == "tax_split_mismatch":
                if intra_state:
                    igst_sum = round(cgst_sum + sgst_sum, 2)
                    cgst_sum = 0.0
                    sgst_sum = 0.0
                else:
                    half = round(igst_sum / 2.0, 2)
                    cgst_sum = half
                    sgst_sum = round(igst_sum - half, 2)
                    igst_sum = 0.0
                planted_errors.append("tax_split_mismatch")
            elif err == "line_total_mismatch":
                taxable_sum = round(taxable_sum + rng.choice([25.0, 100.0, -50.0]), 2)
                total_amount = round(taxable_sum + cgst_sum + sgst_sum + igst_sum, 2)
                planted_errors.append("line_total_mismatch")
            elif err == "total_rounding_error":
                total_amount = round(total_amount + rng.choice([12.0, 45.0, -18.0]), 2)
                planted_errors.append("total_rounding_error")
            elif err == "duplicate_invoice" and clean_history[client["gstin"]]:
                orig = rng.choice(clean_history[client["gstin"]])
                sup_name = orig["supplier_name"]
                sup_gstin = orig["supplier_gstin"]
                sup_state = orig["supplier_state"]
                inv_no = orig["invoice_number"]
                planted_errors.append("duplicate_invoice")

        is_image = (idx % 10) in (3, 7, 9)  # 30% photographed-style images, 70% PDFs
        ext = "png" if is_image else "pdf"
        client_slug = client["name"].split()[0].lower()
        rel_name = f"{client_slug}/{idx:04d}_{inv_no}.{ext}"
        out_path = output_dir / rel_name
        out_path.parent.mkdir(parents=True, exist_ok=True)

        inv_record = {
            "id": idx,
            "file": rel_name,
            "file_type": "image" if is_image else "pdf",
            "client_name": client["name"],
            "client_gstin": client["gstin"],
            "client_state": client["state"],
            "supplier_name": sup_name,
            "supplier_gstin": sup_gstin,
            "supplier_state": sup_state,
            "invoice_number": inv_no,
            "invoice_date": inv_date,
            "place_of_supply": pos,
            "taxable_value": taxable_sum,
            "cgst_amount": cgst_sum,
            "sgst_amount": sgst_sum,
            "igst_amount": igst_sum,
            "total_amount": total_amount,
            "line_items": line_items,
            "planted_errors": planted_errors,
        }

        if not planted_errors:
            clean_history[client["gstin"]].append(inv_record)

        if is_image:
            _render_photo_image(inv_record, out_path, rng)
        else:
            _render_pdf(inv_record, out_path)

        manifest.append(inv_record)

    manifest_path = output_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


if __name__ == "__main__":
    out = ROOT_DIR / "sample_data"
    records = generate_dataset(out, count=150, seed=42)
    err_count = sum(1 for r in records if r["planted_errors"])
    img_count = sum(1 for r in records if r["file_type"] == "image")
    print(f"Generated {len(records)} invoices in {out} ({len(records) - err_count} clean, {err_count} with planted errors, {img_count} images).")
