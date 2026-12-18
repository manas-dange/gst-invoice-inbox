"""Measure field-level extraction accuracy against sample_data/manifest.json."""

import json
import shutil
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from app.extractor import extract_invoice_from_file  # noqa: E402

SAMPLE_DIR = ROOT_DIR / "sample_data"
REPORT_PATH = ROOT_DIR / "docs" / "accuracy_report.md"

STR_FIELDS = [
    "supplier_name",
    "supplier_gstin",
    "invoice_number",
    "invoice_date",
    "place_of_supply",
]
NUM_FIELDS = [
    "taxable_value",
    "cgst_amount",
    "sgst_amount",
    "igst_amount",
    "total_amount",
]


def _evaluate_subset(records: list[dict]) -> tuple[int, dict[str, int]]:
    hits = {f: 0 for f in STR_FIELDS + NUM_FIELDS + ["line_items_count"]}
    evaluated = 0
    for rec in records:
        path = SAMPLE_DIR / rec["file"]
        try:
            ext = extract_invoice_from_file(path)
        except Exception:
            continue
        evaluated += 1
        for f in STR_FIELDS:
            if (getattr(ext, f) or "").strip().lower() == str(rec[f]).strip().lower():
                hits[f] += 1
        for f in NUM_FIELDS:
            if abs(float(getattr(ext, f)) - float(rec[f])) <= 0.01:
                hits[f] += 1
        if len(ext.line_items) == len(rec["line_items"]):
            hits["line_items_count"] += 1
    return evaluated, hits


def main() -> None:
    manifest = json.loads((SAMPLE_DIR / "manifest.json").read_text(encoding="utf-8"))
    pdfs = [r for r in manifest if r["file_type"] == "pdf"]
    images = [r for r in manifest if r["file_type"] == "image"]

    pdf_eval, pdf_hits = _evaluate_subset(pdfs)
    has_tesseract = shutil.which("tesseract") is not None
    img_eval, img_hits = _evaluate_subset(images) if has_tesseract else (0, {})

    lines = [
        "# Field-Level Extraction Accuracy Report",
        "",
        f"Evaluated against `sample_data/manifest.json` ({len(manifest)} total synthetic invoices: {len(pdfs)} PDFs, {len(images)} photographed-style PNGs).",
        "",
        f"## 1. Text PDFs ({pdf_eval}/{len(pdfs)} evaluated)",
        "",
        "| Field | Exact Matches | Total | Accuracy |",
        "|---|---:|---:|---:|",
    ]
    for f in STR_FIELDS + NUM_FIELDS + ["line_items_count"]:
        cnt = pdf_hits.get(f, 0)
        pct = (cnt / pdf_eval * 100.0) if pdf_eval else 0.0
        lines.append(f"| `{f}` | {cnt} | {pdf_eval} | {pct:.1f}% |")

    lines.extend(["", f"## 2. Photographed-Style Images ({len(images)} PNGs)", ""])
    if has_tesseract and img_eval > 0:
        lines.extend(
            [
                f"Tesseract OCR evaluated {img_eval}/{len(images)} images:",
                "",
                "| Field | Exact Matches | Total | Accuracy |",
                "|---|---:|---:|---:|",
            ]
        )
        for f in STR_FIELDS + NUM_FIELDS + ["line_items_count"]:
            cnt = img_hits.get(f, 0)
            pct = (cnt / img_eval * 100.0) if img_eval else 0.0
            lines.append(f"| `{f}` | {cnt} | {img_eval} | {pct:.1f}% |")
    else:
        lines.append(
            "Tesseract OCR binary (`tesseract`) was not installed on the local host when this report was generated. "
            "Run this script inside Docker (`docker compose run --rm gst-inbox python scripts/accuracy_report.py`) "
            "or after installing `tesseract` to measure image OCR accuracy."
        )

    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Wrote accuracy report to {REPORT_PATH}")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
