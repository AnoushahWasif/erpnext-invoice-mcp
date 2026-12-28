import pytest
from pydantic import ValidationError

from invoice_mcp.checks import normal_number


def failed(service, fields, name="invoice-01.pdf"):
    return {c.name: c.detail for c in service.check(name, fields)[1] if not c.passed}


def test_misread_total_is_caught(service, fields):
    assert "total" in failed(service, fields("invoice-01.pdf", total="1201.00"))["matches_pdf"]


def test_model_correcting_a_wrong_total_is_caught(service, fields):
    result = failed(service, fields("invoice-06.pdf", total="682.00"), "invoice-06.pdf")
    assert "total" in result["matches_pdf"]


def test_part_of_an_invoice_number_is_not_enough(service, fields):
    assert (
        "invoice number"
        in failed(service, fields("invoice-01.pdf", invoice_number="BFP"))["matches_pdf"]
    )


def test_dropped_line_is_caught(service, fields):
    f = fields("invoice-01.pdf")
    f.lines.pop()
    assert {"maths", "purchase_order"} <= failed(service, f).keys()


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"supplier": "Copperkite Tools Demo"}, "another supplier"),
        ({"docstatus": 0, "status": "Draft"}, "not open"),
        ({"currency": "EUR"}, "order is in EUR"),
        ({"per_billed": 50.0}, "partly billed"),
        ({"total_taxes_and_charges": 0}, "tax 110.00"),
    ],
)
def test_order_problems(service, fake, fields, change, message):
    fake.orders["DEMO-PO-0001"].update(change)
    assert message in failed(service, fields("invoice-01.pdf"))["purchase_order"]


def test_price_change_and_extra_item(service, fake, fields):
    rows = fake.orders["DEMO-PO-0001"]["items"]
    rows[0]["rate"], rows[1]["item_code"] = 20.0, "LAMP-DESK"
    detail = failed(service, fields("invoice-01.pdf"))["purchase_order"]
    assert "ordered at 20.00" in detail
    assert "PEN-BLUE was not ordered" in detail and "LAMP-DESK was ordered but" in detail


def test_supplier_on_hold(service, fake, fields):
    fake.suppliers[0]["on_hold"] = 1
    assert "on hold" in failed(service, fields("invoice-01.pdf"))["supplier"]


@pytest.mark.parametrize("written", ["CKT-2207", "ckt 2207", "CKT/2207", "CKT_2207"])
def test_same_number_written_differently(written):
    assert normal_number(written) == "CKT2207"


@pytest.mark.parametrize(
    "bad",
    [
        {"total": "-1"},
        {"total": "NaN"},
        {"total": "1.005"},
        {"currency": "usd"},
        {"lines": []},
        {"approved": True},
    ],
)
def test_bad_fields_are_rejected(fields, bad):
    with pytest.raises(ValidationError):
        fields("invoice-01.pdf", **bad)
