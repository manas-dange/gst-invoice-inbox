"""Exports for approved GST purchase invoices: CSV, Tally-compatible XML, and Monthly Purchase Register."""

import csv
import io
import sqlite3
import xml.etree.ElementTree as ET
from collections import defaultdict


def fetch_approved_invoices(conn: sqlite3.Connection, client_id: int, fy_id: int) -> list[sqlite3.Row]:
    """Fetch all approved invoices for a client and financial year, ordered by date and ID."""
    return conn.execute(
        """
        SELECT i.*, d.filename, c.name AS client_name, c.gstin AS client_gstin, fy.label AS fy_label
        FROM invoices i
        JOIN documents d ON d.id = i.document_id
        JOIN clients c ON c.id = i.client_id
        JOIN financial_years fy ON fy.id = i.fy_id
        WHERE i.client_id = ? AND i.fy_id = ? AND d.status = 'approved'
        ORDER BY i.invoice_date ASC, i.id ASC
        """,
        (client_id, fy_id),
    ).fetchall()


def export_approved_csv(conn: sqlite3.Connection, client_id: int, fy_id: int) -> str:
    """Export approved invoices as a CSV string."""
    rows = fetch_approved_invoices(conn, client_id, fy_id)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "Invoice ID",
            "Client",
            "Financial Year",
            "Invoice Date",
            "Invoice Number",
            "Supplier Name",
            "Supplier GSTIN",
            "Place of Supply",
            "Reverse Charge",
            "Taxable Value",
            "CGST",
            "SGST",
            "IGST",
            "Total Amount",
            "Source File",
        ]
    )
    for r in rows:
        writer.writerow(
            [
                r["id"],
                r["client_name"],
                r["fy_label"],
                r["invoice_date"],
                r["invoice_number"],
                r["supplier_name"],
                r["supplier_gstin"],
                r["place_of_supply"],
                "Yes" if r["is_reverse_charge"] else "No",
                f"{float(r['taxable_value']):.2f}",
                f"{float(r['cgst_amount']):.2f}",
                f"{float(r['sgst_amount']):.2f}",
                f"{float(r['igst_amount']):.2f}",
                f"{float(r['total_amount']):.2f}",
                r["filename"],
            ]
        )
    return buf.getvalue()


def _tally_date(iso_date: str) -> str:
    """Convert YYYY-MM-DD to Tally YYYYMMDD format."""
    cleaned = (iso_date or "").replace("-", "").strip()
    return cleaned if len(cleaned) == 8 and cleaned.isdigit() else "20250401"


def _add_ledger_entry(voucher_el: ET.Element, ledger_name: str, is_deemed_positive: str, amount: float) -> None:
    """Append an ALLLEDGERENTRIES.LIST block to a Tally VOUCHER."""
    entry = ET.SubElement(voucher_el, "ALLLEDGERENTRIES.LIST")
    ET.SubElement(entry, "LEDGERNAME").text = ledger_name
    ET.SubElement(entry, "ISDEEMEDPOSITIVE").text = is_deemed_positive
    # In Tally XML, debits (ISDEEMEDPOSITIVE=Yes) are negative; credits (No) are positive
    signed_amt = -abs(amount) if is_deemed_positive == "Yes" else abs(amount)
    ET.SubElement(entry, "AMOUNT").text = f"{signed_amt:.2f}"


def export_tally_xml(conn: sqlite3.Connection, client_id: int, fy_id: int) -> str:
    """Export approved invoices as Tally-compatible Purchase Voucher import XML."""
    rows = fetch_approved_invoices(conn, client_id, fy_id)
    envelope = ET.Element("ENVELOPE")

    header = ET.SubElement(envelope, "HEADER")
    ET.SubElement(header, "TALLYREQUEST").text = "Import Data"

    body = ET.SubElement(envelope, "BODY")
    import_data = ET.SubElement(body, "IMPORTDATA")
    req_desc = ET.SubElement(import_data, "REQUESTDESC")
    ET.SubElement(req_desc, "REPORTNAME").text = "Vouchers"
    req_data = ET.SubElement(import_data, "REQUESTDATA")

    for r in rows:
        tmsg = ET.SubElement(req_data, "TALLYMESSAGE", {"xmlns:UDF": "TallyUDF"})
        vch = ET.SubElement(tmsg, "VOUCHER", {"VCHTYPE": "Purchase", "ACTION": "Create"})
        tally_dt = _tally_date(r["invoice_date"])
        supplier = r["supplier_name"] or "Sundry Creditor"

        ET.SubElement(vch, "DATE").text = tally_dt
        ET.SubElement(vch, "VOUCHERTYPENAME").text = "Purchase"
        ET.SubElement(vch, "VOUCHERNUMBER").text = r["invoice_number"] or str(r["id"])
        ET.SubElement(vch, "REFERENCE").text = r["invoice_number"] or str(r["id"])
        ET.SubElement(vch, "PARTYLEDGERNAME").text = supplier
        ET.SubElement(vch, "PARTYGSTIN").text = r["supplier_gstin"] or ""
        ET.SubElement(vch, "PLACEOFSUPPLY").text = r["place_of_supply"] or ""
        ET.SubElement(vch, "NARRATION").text = f"GST Purchase Invoice {r['invoice_number']} ({r['filename']})"

        total = round(float(r["total_amount"]), 2)
        taxable = round(float(r["taxable_value"]), 2)
        cgst = round(float(r["cgst_amount"]), 2)
        sgst = round(float(r["sgst_amount"]), 2)
        igst = round(float(r["igst_amount"]), 2)

        # Credit party ledger for total payable
        _add_ledger_entry(vch, supplier, "No", total)
        # Debit purchase & tax ledgers
        if taxable > 0:
            _add_ledger_entry(vch, "GST Purchases", "Yes", taxable)
        if cgst > 0:
            _add_ledger_entry(vch, "Input CGST", "Yes", cgst)
        if sgst > 0:
            _add_ledger_entry(vch, "Input SGST", "Yes", sgst)
        if igst > 0:
            _add_ledger_entry(vch, "Input IGST", "Yes", igst)

        # Rounding adjustment if total differs slightly from sum of components
        diff = round(total - (taxable + cgst + sgst + igst), 2)
        if abs(diff) > 0:
            _add_ledger_entry(vch, "Round Off", "Yes" if diff > 0 else "No", abs(diff))

    ET.indent(envelope, space="  ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(envelope, encoding="unicode")


def validate_tally_xml(xml_text: str) -> tuple[bool, list[str]]:
    """Verify Tally XML structure and that every voucher's debit/credit entries balance."""
    errors: list[str] = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        return False, [f"XML parse error: {exc}"]

    if root.tag != "ENVELOPE":
        errors.append(f"Root tag must be ENVELOPE, got {root.tag}")
    req_data = root.find("./BODY/IMPORTDATA/REQUESTDATA")
    if req_data is None:
        errors.append("Missing BODY/IMPORTDATA/REQUESTDATA element")
        return False, errors

    vouchers = req_data.findall("./TALLYMESSAGE/VOUCHER")
    for idx, vch in enumerate(vouchers, start=1):
        for req_tag in ("DATE", "VOUCHERTYPENAME", "VOUCHERNUMBER", "PARTYLEDGERNAME"):
            if vch.find(req_tag) is None or not (vch.find(req_tag).text or "").strip():
                errors.append(f"Voucher #{idx} missing required tag {req_tag}")

        entries = vch.findall("./ALLLEDGERENTRIES.LIST")
        if not entries:
            errors.append(f"Voucher #{idx} has no ALLLEDGERENTRIES.LIST")
            continue
        balance = 0.0
        for entry in entries:
            amt_el = entry.find("AMOUNT")
            if amt_el is None or amt_el.text is None:
                errors.append(f"Voucher #{idx} ledger entry missing AMOUNT")
                continue
            balance += float(amt_el.text)
        if abs(balance) > 0.02:
            errors.append(f"Voucher #{idx} ledger entries do not balance (net {balance:.2f})")

    return len(errors) == 0, errors


def build_monthly_register(conn: sqlite3.Connection, client_id: int, fy_id: int) -> dict:
    """Compute monthly purchase register totals and invoice list for approved invoices."""
    rows = fetch_approved_invoices(conn, client_id, fy_id)
    monthly: dict[str, dict] = defaultdict(
        lambda: {
            "month": "",
            "invoice_count": 0,
            "taxable_value": 0.0,
            "cgst_amount": 0.0,
            "sgst_amount": 0.0,
            "igst_amount": 0.0,
            "total_amount": 0.0,
        }
    )
    grand = {
        "invoice_count": 0,
        "taxable_value": 0.0,
        "cgst_amount": 0.0,
        "sgst_amount": 0.0,
        "igst_amount": 0.0,
        "total_amount": 0.0,
    }

    for r in rows:
        dt = (r["invoice_date"] or "").strip()
        month_key = dt[:7] if len(dt) >= 7 else "Unknown"
        bucket = monthly[month_key]
        bucket["month"] = month_key
        bucket["invoice_count"] += 1
        bucket["taxable_value"] = round(bucket["taxable_value"] + float(r["taxable_value"]), 2)
        bucket["cgst_amount"] = round(bucket["cgst_amount"] + float(r["cgst_amount"]), 2)
        bucket["sgst_amount"] = round(bucket["sgst_amount"] + float(r["sgst_amount"]), 2)
        bucket["igst_amount"] = round(bucket["igst_amount"] + float(r["igst_amount"]), 2)
        bucket["total_amount"] = round(bucket["total_amount"] + float(r["total_amount"]), 2)

        grand["invoice_count"] += 1
        grand["taxable_value"] = round(grand["taxable_value"] + float(r["taxable_value"]), 2)
        grand["cgst_amount"] = round(grand["cgst_amount"] + float(r["cgst_amount"]), 2)
        grand["sgst_amount"] = round(grand["sgst_amount"] + float(r["sgst_amount"]), 2)
        grand["igst_amount"] = round(grand["igst_amount"] + float(r["igst_amount"]), 2)
        grand["total_amount"] = round(grand["total_amount"] + float(r["total_amount"]), 2)

    months_list = [monthly[k] for k in sorted(monthly.keys())]
    return {"months": months_list, "grand_total": grand, "invoices": rows}


def export_register_csv(conn: sqlite3.Connection, client_id: int, fy_id: int) -> str:
    """Export Monthly Purchase Register summary as CSV."""
    reg = build_monthly_register(conn, client_id, fy_id)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Month", "Invoice Count", "Taxable Value", "CGST", "SGST", "IGST", "Total Amount"])
    for m in reg["months"]:
        writer.writerow(
            [
                m["month"],
                m["invoice_count"],
                f"{m['taxable_value']:.2f}",
                f"{m['cgst_amount']:.2f}",
                f"{m['sgst_amount']:.2f}",
                f"{m['igst_amount']:.2f}",
                f"{m['total_amount']:.2f}",
            ]
        )
    gt = reg["grand_total"]
    writer.writerow(
        [
            "GRAND TOTAL",
            gt["invoice_count"],
            f"{gt['taxable_value']:.2f}",
            f"{gt['cgst_amount']:.2f}",
            f"{gt['sgst_amount']:.2f}",
            f"{gt['igst_amount']:.2f}",
            f"{gt['total_amount']:.2f}",
        ]
    )
    return buf.getvalue()
