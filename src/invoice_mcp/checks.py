"""The checks. Plain code, no model, and no network: callers pass in what ERPNext said."""

import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from .models import Check, InvoiceFields

CENT = Decimal("0.01")
OPEN_PO = {"To Receive and Bill", "To Bill"}


def normal_number(invoice_number: str) -> str:
    """INV-001, inv 001 and INV/001 are the same invoice number."""
    return re.sub(r"[\W_]", "", invoice_number).upper()


def dec(value: object) -> Decimal:
    return Decimal(str(value or 0))


def run_checks(
    fields: InvoiceFields,
    visible: str,
    hidden: str,
    supplier: dict | None,
    po: dict | None,
    existing: list[dict],
) -> list[Check]:
    return [
        check_hidden_text(hidden),
        check_against_pdf(fields, visible),
        check_maths(fields),
        check_supplier(fields, supplier),
        check_duplicate(fields, existing),
        check_po(fields, supplier, po),
    ]


def check_hidden_text(hidden: str) -> Check:
    if hidden:
        detail = f"{len(hidden)} characters on the page can't be seen by a person"
        return Check(name="hidden_text", passed=False, detail=detail)
    return Check(name="hidden_text", passed=True, detail="no hidden text")


def check_against_pdf(fields: InvoiceFields, visible: str) -> Check:
    """Catches misreadings: every reported value must be printed on the invoice."""
    text = " ".join(visible.split()).casefold()
    numbers = set()
    for token in re.findall(r"(?<![\w.,-])\d[\d,]*(?:\.\d+)?(?![\w-])", text):
        try:
            numbers.add(Decimal(token.replace(",", "")))
        except InvalidOperation:
            continue

    def has(value: str) -> bool:
        wanted = re.escape(" ".join(value.split()).casefold())
        return re.search(rf"(?<![\w-]){wanted}(?![\w-])", text) is not None

    wanted_text = {
        "supplier name": fields.supplier_name,
        "invoice number": fields.invoice_number,
        "invoice date": fields.invoice_date.isoformat(),
        "currency": fields.currency,
        "PO number": fields.po_number,
    }
    wanted_numbers = {"subtotal": fields.subtotal, "tax": fields.tax, "total": fields.total}
    for i, line in enumerate(fields.lines, 1):
        wanted_text[f"line {i} item"] = line.item_code
        wanted_numbers[f"line {i} quantity"] = line.quantity
        wanted_numbers[f"line {i} unit price"] = line.unit_price
        wanted_numbers[f"line {i} amount"] = line.amount
    missing = [name for name, value in wanted_text.items() if not has(value)]
    missing += [name for name, value in wanted_numbers.items() if value not in numbers]
    detail = f"not printed on the invoice: {', '.join(missing)}" if missing else "all values found"
    return Check(name="matches_pdf", passed=not missing, detail=detail)


def check_maths(fields: InvoiceFields) -> Check:
    problems = []
    for i, line in enumerate(fields.lines, 1):
        expected = (line.quantity * line.unit_price).quantize(CENT, ROUND_HALF_UP)
        if expected != line.amount:
            problems.append(f"line {i} should be {expected}, invoice says {line.amount}")
    lines_sum = sum((line.amount for line in fields.lines), Decimal(0))
    if lines_sum != fields.subtotal:
        problems.append(f"lines add up to {lines_sum}, subtotal says {fields.subtotal}")
    if fields.subtotal + fields.tax != fields.total:
        problems.append(
            f"subtotal + tax is {fields.subtotal + fields.tax}, total says {fields.total}"
        )
    return Check(name="maths", passed=not problems, detail="; ".join(problems) or "adds up")


def check_supplier(fields: InvoiceFields, supplier: dict | None) -> Check:
    if supplier is None:
        detail = f"'{fields.supplier_name}' is not a supplier in ERPNext"
    elif supplier.get("disabled") or supplier.get("on_hold"):
        detail = "supplier is disabled or on hold"
    else:
        return Check(name="supplier", passed=True, detail=f"found: {supplier['name']}")
    return Check(name="supplier", passed=False, detail=detail)


def check_duplicate(fields: InvoiceFields, existing: list[dict]) -> Check:
    number = normal_number(fields.invoice_number)
    if not number:
        return Check(
            name="duplicate", passed=False, detail="invoice number has no letters or digits"
        )
    for doc in existing:
        if normal_number(doc.get("bill_no") or "") == number:
            detail = f"already in ERPNext as {doc['name']}"
            return Check(name="duplicate", passed=False, detail=detail)
    return Check(name="duplicate", passed=True, detail="not in ERPNext yet")


def check_po(fields: InvoiceFields, supplier: dict | None, po: dict | None) -> Check:
    if po is None:
        detail = f"purchase order {fields.po_number} not found"
        return Check(name="purchase_order", passed=False, detail=detail)
    problems = []
    if supplier is None or po["supplier"] != supplier["name"]:
        problems.append("the order belongs to another supplier")
    if po["docstatus"] != 1 or po["status"] not in OPEN_PO:
        problems.append(f"the order is not open for billing (status: {po['status']})")
    if po["currency"] != fields.currency:
        problems.append(f"order is in {po['currency']}, invoice in {fields.currency}")
    if dec(po.get("per_billed")) > 0:
        problems.append("the order is already partly billed; not supported in this version")

    ordered = {row["item_code"]: row for row in po["items"]}
    billed = {line.item_code: line for line in fields.lines}
    if len(ordered) != len(po["items"]) or len(billed) != len(fields.lines):
        problems.append("the same item appears on two lines; not supported in this version")
    for code, line in billed.items():
        row = ordered.get(code)
        if row is None:
            problems.append(f"{code} was not ordered")
            continue
        if line.quantity != dec(row["qty"]):
            problems.append(
                f"{code}: billed {line.quantity}, ordered {dec(row['qty']).normalize():f}"
            )
        if line.unit_price != dec(row["rate"]):
            problems.append(f"{code}: price {line.unit_price}, ordered at {dec(row['rate']):.2f}")
    problems += [f"{code} was ordered but not billed" for code in ordered if code not in billed]
    if fields.tax != dec(po.get("total_taxes_and_charges")):
        order_tax = dec(po.get("total_taxes_and_charges"))
        problems.append(f"tax {fields.tax}, order says {order_tax:.2f}")
    detail = "; ".join(problems) or f"matches {po['name']}"
    return Check(name="purchase_order", passed=not problems, detail=detail)
