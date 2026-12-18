# Field-Level Extraction Accuracy Report

Evaluated against `sample_data/manifest.json` (150 total synthetic invoices: 105 PDFs, 45 photographed-style PNGs).

## 1. Text PDFs (105/105 evaluated)

| Field | Exact Matches | Total | Accuracy |
|---|---:|---:|---:|
| `supplier_name` | 105 | 105 | 100.0% |
| `supplier_gstin` | 105 | 105 | 100.0% |
| `invoice_number` | 105 | 105 | 100.0% |
| `invoice_date` | 105 | 105 | 100.0% |
| `place_of_supply` | 105 | 105 | 100.0% |
| `taxable_value` | 105 | 105 | 100.0% |
| `cgst_amount` | 105 | 105 | 100.0% |
| `sgst_amount` | 105 | 105 | 100.0% |
| `igst_amount` | 105 | 105 | 100.0% |
| `total_amount` | 105 | 105 | 100.0% |
| `line_items_count` | 105 | 105 | 100.0% |

## 2. Photographed-Style Images (45 PNGs)

Tesseract OCR binary (`tesseract`) was not installed on the local host when this report was generated. Run this script inside Docker (`docker compose run --rm gst-inbox python scripts/accuracy_report.py`) or after installing `tesseract` to measure image OCR accuracy.
