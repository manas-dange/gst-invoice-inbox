"""GST purchase invoice validation rules and duplicate detection."""

import sqlite3
from dataclasses import dataclass

from app.gstin import STATE_CODES, is_valid_gstin


@dataclass
class ValidationResult:
    rule_code: str
    severity: str  # 'error' | 'warning'
    passed: bool
    message: str
    field_name: str = ""


def validate_invoice(
    conn: sqlite3.Connection,
    invoice_id: int,
) -> tuple[list[ValidationResult], bool]:
    """Run all GST validation rules on an invoice and persist results.

    Returns (results, has_errors).
    """
    row = conn.execute(
        """
        SELECT i.*, c.state_code AS client_state_code, c.gstin AS client_gstin
        FROM invoices i
        JOIN clients c ON c.id = i.client_id
        WHERE i.id = ?
        """,
        (invoice_id,),
    ).fetchone()
    if not row:
        raise ValueError(f"Invoice {invoice_id} not found")

    line_items = conn.execute(
        "SELECT * FROM line_items WHERE invoice_id = ? ORDER BY id",
        (invoice_id,),
    ).fetchall()

    results: list[ValidationResult] = []
    supplier_gstin = (row["supplier_gstin"] or "").strip().upper()
    pos = (row["place_of_supply"] or "").strip().zfill(2) if (row["place_of_supply"] or "").strip() else ""
    client_state = (row["client_state_code"] or "").strip().zfill(2)
    taxable = float(row["taxable_value"] or 0.0)
    cgst = float(row["cgst_amount"] or 0.0)
    sgst = float(row["sgst_amount"] or 0.0)
    igst = float(row["igst_amount"] or 0.0)
    total = float(row["total_amount"] or 0.0)
    inv_no = (row["invoice_number"] or "").strip()

    # 1. GSTIN Format & Checksum
    gstin_ok, gstin_err = is_valid_gstin(supplier_gstin)
    results.append(
        ValidationResult(
            rule_code="GSTIN_FORMAT_CHECKSUM",
            severity="error",
            passed=gstin_ok,
            message="Supplier GSTIN format and checksum are valid." if gstin_ok else gstin_err,
            field_name="supplier_gstin",
        )
    )

    # 2. State Code vs Place of Supply
    if pos not in STATE_CODES:
        results.append(
            ValidationResult(
                rule_code="STATE_POS_MATCH",
                severity="error",
                passed=False,
                message=f"Place of Supply '{pos or 'missing'}' is not a valid GST state code.",
                field_name="place_of_supply",
            )
        )
    elif pos != client_state:
        results.append(
            ValidationResult(
                rule_code="STATE_POS_MATCH",
                severity="error",
                passed=False,
                message=(
                    f"Place of Supply '{pos}' ({STATE_CODES[pos]}) does not match "
                    f"client state '{client_state}' ({STATE_CODES.get(client_state, 'Unknown')})."
                ),
                field_name="place_of_supply",
            )
        )
    else:
        results.append(
            ValidationResult(
                rule_code="STATE_POS_MATCH",
                severity="error",
                passed=True,
                message=f"Place of Supply '{pos}' ({STATE_CODES[pos]}) matches client state.",
                field_name="place_of_supply",
            )
        )

    # 3. CGST + SGST vs IGST Split Logic
    supplier_state = supplier_gstin[:2] if len(supplier_gstin) >= 2 else ""
    if supplier_state in STATE_CODES and pos in STATE_CODES:
        intra_state = supplier_state == pos
        tax_sum = cgst + sgst + igst
        if intra_state:
            if igst > 0.01:
                results.append(
                    ValidationResult(
                        rule_code="TAX_SPLIT_LOGIC",
                        severity="error",
                        passed=False,
                        message=(
                            f"Intra-state supply (state {supplier_state} == POS {pos}) must charge "
                            f"CGST + SGST, but IGST of ₹{igst:.2f} was charged."
                        ),
                        field_name="igst_amount",
                    )
                )
            elif abs(cgst - sgst) > 0.05:
                results.append(
                    ValidationResult(
                        rule_code="TAX_SPLIT_LOGIC",
                        severity="error",
                        passed=False,
                        message=f"Intra-state CGST (₹{cgst:.2f}) and SGST (₹{sgst:.2f}) must be equal.",
                        field_name="cgst_amount",
                    )
                )
            elif taxable > 0 and tax_sum <= 0:
                results.append(
                    ValidationResult(
                        rule_code="TAX_SPLIT_LOGIC",
                        severity="warning",
                        passed=False,
                        message="Taxable value is positive but total GST is ₹0.00.",
                        field_name="cgst_amount",
                    )
                )
            else:
                results.append(
                    ValidationResult(
                        rule_code="TAX_SPLIT_LOGIC",
                        severity="error",
                        passed=True,
                        message=f"Intra-state CGST + SGST split (₹{cgst:.2f} + ₹{sgst:.2f}) is valid.",
                        field_name="cgst_amount",
                    )
                )
        else:
            if cgst > 0.01 or sgst > 0.01:
                results.append(
                    ValidationResult(
                        rule_code="TAX_SPLIT_LOGIC",
                        severity="error",
                        passed=False,
                        message=(
                            f"Inter-state supply (supplier {supplier_state} != POS {pos}) must charge "
                            f"IGST only, but CGST (₹{cgst:.2f}) / SGST (₹{sgst:.2f}) were charged."
                        ),
                        field_name="igst_amount",
                    )
                )
            elif taxable > 0 and igst <= 0:
                results.append(
                    ValidationResult(
                        rule_code="TAX_SPLIT_LOGIC",
                        severity="warning",
                        passed=False,
                        message="Inter-state taxable value is positive but IGST is ₹0.00.",
                        field_name="igst_amount",
                    )
                )
            else:
                results.append(
                    ValidationResult(
                        rule_code="TAX_SPLIT_LOGIC",
                        severity="error",
                        passed=True,
                        message=f"Inter-state IGST (₹{igst:.2f}) is valid.",
                        field_name="igst_amount",
                    )
                )
    else:
        results.append(
            ValidationResult(
                rule_code="TAX_SPLIT_LOGIC",
                severity="error",
                passed=False,
                message="Cannot verify CGST/SGST vs IGST split without valid supplier state and Place of Supply.",
                field_name="place_of_supply",
            )
        )

    # 4. Line-Item Totals Check
    if line_items:
        line_taxable_sum = round(sum(float(item["taxable_value"]) for item in line_items), 2)
        if abs(line_taxable_sum - taxable) > 0.50:
            results.append(
                ValidationResult(
                    rule_code="LINE_TOTALS_CHECK",
                    severity="error",
                    passed=False,
                    message=(
                        f"Sum of line taxable values (₹{line_taxable_sum:.2f}) does not match "
                        f"invoice taxable value (₹{taxable:.2f})."
                    ),
                    field_name="taxable_value",
                )
            )
        else:
            bad_lines = []
            for idx, item in enumerate(line_items, start=1):
                expected_line_total = round(float(item["taxable_value"]) * (1.0 + float(item["tax_rate"]) / 100.0), 2)
                if abs(expected_line_total - float(item["total"])) > 0.50:
                    bad_lines.append(f"line {idx} (expected ₹{expected_line_total:.2f}, got ₹{float(item['total']):.2f})")
            if bad_lines:
                results.append(
                    ValidationResult(
                        rule_code="LINE_TOTALS_CHECK",
                        severity="error",
                        passed=False,
                        message="Line-item tax arithmetic mismatch on " + ", ".join(bad_lines) + ".",
                        field_name="taxable_value",
                    )
                )
            else:
                results.append(
                    ValidationResult(
                        rule_code="LINE_TOTALS_CHECK",
                        severity="error",
                        passed=True,
                        message=f"All {len(line_items)} line item(s) match invoice taxable value.",
                        field_name="taxable_value",
                    )
                )
    else:
        results.append(
            ValidationResult(
                rule_code="LINE_TOTALS_CHECK",
                severity="warning",
                passed=True,
                message="No line items extracted; skipped line-level sum check.",
                field_name="taxable_value",
            )
        )

    # 5. Invoice Grand Total & Rounding Tolerance (±₹1.00)
    expected_grand = round(taxable + cgst + sgst + igst, 2)
    diff = round(total - expected_grand, 2)
    if abs(diff) > 1.00:
        results.append(
            ValidationResult(
                rule_code="INVOICE_TOTAL_ROUNDING",
                severity="error",
                passed=False,
                message=(
                    f"Grand total (₹{total:.2f}) differs from taxable + taxes (₹{expected_grand:.2f}) "
                    f"by ₹{diff:+.2f} (exceeds ±₹1.00 rounding tolerance)."
                ),
                field_name="total_amount",
            )
        )
    else:
        results.append(
            ValidationResult(
                rule_code="INVOICE_TOTAL_ROUNDING",
                severity="error",
                passed=True,
                message=f"Grand total (₹{total:.2f}) matches taxable + taxes within rounding tolerance.",
                field_name="total_amount",
            )
        )

    # 6. Duplicate Invoice Detection (same client, FY, supplier GSTIN, invoice number)
    if inv_no and supplier_gstin:
        dup = conn.execute(
            """
            SELECT id FROM invoices
            WHERE client_id = ? AND fy_id = ?
              AND UPPER(supplier_gstin) = ?
              AND UPPER(invoice_number) = ?
              AND id != ?
            ORDER BY id ASC
            LIMIT 1
            """,
            (row["client_id"], row["fy_id"], supplier_gstin, inv_no.upper(), invoice_id),
        ).fetchone()
        if dup:
            results.append(
                ValidationResult(
                    rule_code="DUPLICATE_INVOICE",
                    severity="error",
                    passed=False,
                    message=(
                        f"Duplicate invoice '{inv_no}' from supplier {supplier_gstin} "
                        f"(matches existing Invoice #{dup['id']} in this financial year)."
                    ),
                    field_name="invoice_number",
                )
            )
        else:
            results.append(
                ValidationResult(
                    rule_code="DUPLICATE_INVOICE",
                    severity="error",
                    passed=True,
                    message="No duplicate invoice found in this client's financial year.",
                    field_name="invoice_number",
                )
            )
    else:
        results.append(
            ValidationResult(
                rule_code="DUPLICATE_INVOICE",
                severity="error",
                passed=False,
                message="Missing invoice number or supplier GSTIN; cannot verify uniqueness.",
                field_name="invoice_number",
            )
        )

    # Persist validation results (replace previous results for this invoice)
    conn.execute("DELETE FROM validation_results WHERE invoice_id = ?", (invoice_id,))
    for res in results:
        conn.execute(
            """
            INSERT INTO validation_results (invoice_id, rule_code, severity, passed, message, field_name)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (invoice_id, res.rule_code, res.severity, int(res.passed), res.message, res.field_name),
        )

    has_errors = any((not r.passed) and r.severity == "error" for r in results)
    new_status = "needs_review" if has_errors else "uploaded"
    conn.execute(
        "UPDATE documents SET status = ? WHERE id = ? AND status NOT IN ('approved', 'rejected')",
        (new_status, row["document_id"]),
    )
    return results, has_errors
