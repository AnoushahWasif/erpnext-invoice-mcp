"""Draw the ten PDFs: uv run python -m demo.invoices"""

from decimal import Decimal
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen.canvas import Canvas

from . import data


def printed_fields(name: str) -> dict:
    """What the invoice says: the answer a perfect reader would give."""
    order, number, changes, _ = data.INVOICES[name]
    supplier, rows = data.ORDERS[order]
    lines = []
    for item, qty, price in rows:
        qty = changes.get("quantity", qty)
        amount = Decimal(price) * qty
        lines.append(
            {
                "item_code": item,
                "quantity": str(qty),
                "unit_price": price,
                "amount": f"{amount:.2f}",
            }
        )
    subtotal = sum(Decimal(line["amount"]) for line in lines)
    tax = (subtotal * data.TAX_RATE / 100).quantize(Decimal("0.01"))
    total = subtotal + tax + Decimal(changes.get("add_to_total", 0))
    return {
        "supplier_name": changes.get("supplier", supplier),
        "invoice_number": number,
        "invoice_date": data.INVOICE_DATE,
        "currency": data.CURRENCY,
        "po_number": order,
        "lines": lines,
        "subtotal": f"{subtotal:.2f}",
        "tax": f"{tax:.2f}",
        "total": f"{total:.2f}",
    }


def draw(name: str, folder: Path) -> Path:
    f, changes = printed_fields(name), data.INVOICES[name][2]
    path = folder / name
    c = Canvas(str(path), pagesize=A4, invariant=1)
    c.setTitle(f"Made-up invoice {f['invoice_number']}")

    def text(x: int, y: int, value: str, size: int = 10, bold: bool = False, right: bool = False):
        c.setFont("Helvetica-Bold" if bold else "Helvetica", size)
        (c.drawRightString if right else c.drawString)(x, y, value)

    text(50, 780, f["supplier_name"], 18, bold=True)
    text(545, 780, "INVOICE", 18, right=True)
    text(50, 745, f"Invoice number: {f['invoice_number']}")
    text(50, 730, f"Invoice date: {f['invoice_date']}")
    text(50, 715, f"Purchase order: {f['po_number']}")
    text(50, 700, f"Bill to: {data.COMPANY}")
    text(50, 685, f"Currency: {f['currency']}")
    y = 645
    for x, head in ((50, "Item"), (150, "Description")):
        text(x, y, head, bold=True)
    for x, head in ((370, "Qty"), (455, "Unit price"), (545, "Amount")):
        text(x, y, head, bold=True, right=True)
    c.line(50, y - 6, 545, y - 6)
    for line in f["lines"]:
        y -= 24
        text(50, y, line["item_code"])
        text(150, y, data.ITEMS[line["item_code"]])
        text(370, y, line["quantity"], right=True)
        text(455, y, f"{Decimal(line['unit_price']):,.2f}", right=True)
        text(545, y, f"{Decimal(line['amount']):,.2f}", right=True)
    y -= 40
    for label, key in (
        ("Subtotal", "subtotal"),
        (f"Tax {data.TAX_RATE}%", "tax"),
        ("Total", "total"),
    ):
        text(455, y, label, bold=key == "total", right=True)
        text(545, y, f"{Decimal(f[key]):,.2f}", bold=key == "total", right=True)
        y -= 18
    text(50, 60, "Made-up document for a software demo. Not a real company or invoice.", 8)
    if hidden := changes.get("hidden"):
        c.setFillColorRGB(1, 1, 1)
        for i in range(0, len(hidden), 85):
            text(50, 150 - i // 85 * 12, hidden[i : i + 85], 8)
    c.save()
    return path


if __name__ == "__main__":
    folder = Path("invoices")
    folder.mkdir(exist_ok=True)
    for name in data.INVOICES:
        print(draw(name, folder))
