from datetime import date
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

Text = Annotated[str, Field(min_length=1, max_length=140)]
Money = Annotated[Decimal, Field(ge=0, max_digits=14, decimal_places=2)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class InvoiceLine(Strict):
    item_code: Text
    quantity: Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=3)]
    unit_price: Money
    amount: Money


class InvoiceFields(Strict):
    """What the invoice says, copied exactly as printed. Do not correct or work out any value."""

    supplier_name: Text
    invoice_number: Text
    invoice_date: date
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")]
    po_number: Text
    lines: Annotated[list[InvoiceLine], Field(min_length=1, max_length=100)]
    subtotal: Money
    tax: Money
    total: Money


class Check(BaseModel):
    name: str
    passed: bool
    detail: str
