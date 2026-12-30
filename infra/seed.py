"""Set up a fresh ERPNext for the demo, using only its public API.

Creates the made-up company, suppliers and orders, the unique field, and a user that can read
what the checks need and create drafts. Writes that user's key to .env.
"""

import json
import sys
import time
from datetime import date
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).parent.parent))
from demo import data  # noqa: E402

URL = "http://127.0.0.1:8080"
USER = "invoice-connector@example.com"
ROLE = "Invoice Drafter"
ABBR = "TLD"


class Admin:
    def __init__(self):
        self.http = httpx.Client(base_url=URL, timeout=300)

    def login(self) -> None:
        for _ in range(60):
            try:
                r = self.http.post(
                    "/api/method/login", data={"usr": "Administrator", "pwd": "admin"}
                )
                if r.is_success:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(2)
        sys.exit("ERPNext did not come up")

    def method(self, name: str, **args: object) -> object:
        r = self.http.post(f"/api/method/{name}", json=args)
        if r.is_error:
            sys.exit(f"{name}: HTTP {r.status_code} {r.text[:1500]}")
        return r.json().get("message")

    def create(self, doctype: str, **fields: object) -> dict:
        r = self.http.post(f"/api/resource/{doctype}", json=fields)
        if r.is_error:
            sys.exit(f"{doctype}: HTTP {r.status_code} {r.text[:1500]}")
        return r.json()["data"]

    def submit(self, doctype: str, name: str) -> None:
        r = self.http.put(f"/api/resource/{doctype}/{name}", json={"docstatus": 1})
        if r.is_error:
            sys.exit(f"submit {name}: HTTP {r.status_code} {r.text[:1500]}")


def set_up_company(erp: Admin) -> None:
    year = date.today().year
    args = {
        "language": "English",
        "country": "United States",
        "timezone": "America/New_York",
        "currency": data.CURRENCY,
        "company_name": data.COMPANY,
        "company_abbr": ABBR,
        "chart_of_accounts": "Standard",
        "fy_start_date": f"{year}-01-01",
        "fy_end_date": f"{year}-12-31",
        "setup_demo": 0,
    }
    result = erp.method(
        "frappe.desk.page.setup_wizard.setup_wizard.setup_complete", args=json.dumps(args)
    )
    if not result or result.get("status") != "ok":
        sys.exit(f"setup wizard: {result}")


def add_settings(erp: Admin) -> None:
    erp.create(
        "Custom Field",
        dt="Purchase Invoice",
        fieldname="custom_invoice_key",
        label="Invoice Key",
        fieldtype="Data",
        insert_after="bill_no",
        unique=1,
        read_only=1,
        no_copy=1,
    )
    erp.create(
        "Property Setter",
        doctype_or_field="DocField",
        doc_type="Purchase Order",
        field_name="naming_series",
        property="options",
        property_type="Text",
        value="PUR-ORD-.YYYY.-\nDEMO-PO-.####",
    )


def add_user(erp: Admin) -> dict:
    erp.create("Role", role_name=ROLE, desk_access=0)
    manager = "frappe.core.page.permission_manager.permission_manager"
    # ERPNext reads the item and tax account as this user when it saves the draft
    for doctype in ("Supplier", "Purchase Order", "Purchase Invoice", "Item", "Account"):
        erp.method(f"{manager}.add", parent=doctype, role=ROLE, permlevel=0)  # read only
    erp.method(
        f"{manager}.update",
        doctype="Purchase Invoice",
        role=ROLE,
        permlevel=0,
        ptype="create",
        value=1,
    )
    erp.create(
        "User",
        email=USER,
        first_name="Invoice Connector",
        send_welcome_email=0,
        roles=[{"role": ROLE}],
    )
    return erp.method("frappe.core.doctype.user.user.generate_keys", user=USER)


def add_orders(erp: Admin) -> None:
    for supplier in data.SUPPLIERS:
        erp.create("Supplier", supplier_name=supplier, supplier_group="Local")
    for code, name in data.ITEMS.items():
        erp.create(
            "Item",
            item_code=code,
            item_name=name,
            item_group="Products",
            stock_uom="Nos",
            is_stock_item=0,
        )
    account = erp.create(
        "Account",
        account_name="Demo Purchase Tax",
        parent_account=f"Duties and Taxes - {ABBR}",
        company=data.COMPANY,
        account_type="Tax",
    )
    today = date.today().isoformat()
    for number, (supplier, rows) in data.ORDERS.items():
        order = erp.create(
            "Purchase Order",
            naming_series="DEMO-PO-.####",
            supplier=supplier,
            company=data.COMPANY,
            currency=data.CURRENCY,
            transaction_date=today,
            schedule_date=today,
            items=[
                {"item_code": i, "qty": q, "rate": p, "schedule_date": today} for i, q, p in rows
            ],
            taxes=[
                {
                    "charge_type": "On Net Total",
                    "account_head": account["name"],
                    "description": "Tax",
                    "rate": data.TAX_RATE,
                }
            ],
        )
        if order["name"] != number:
            sys.exit(f"expected {number}, ERPNext made {order['name']}: start from an empty site")
        # In one step with the create, ERPNext would leave the status at Draft
        erp.submit("Purchase Order", number)
    number, bill_no = data.ALREADY_ENTERED
    supplier, rows = data.ORDERS[number]
    erp.create(
        "Purchase Invoice",
        supplier=supplier,
        company=data.COMPANY,
        bill_no=bill_no,
        bill_date=data.INVOICE_DATE,
        items=[{"item_code": i, "qty": q, "rate": p} for i, q, p in rows],
    )


def main() -> None:
    erp = Admin()
    erp.login()
    set_up_company(erp)
    erp.login()
    add_settings(erp)
    add_orders(erp)
    keys = add_user(erp)
    Path(".env").write_text(
        f"ERPNEXT_URL={URL}\nERPNEXT_API_KEY={keys['api_key']}\n"
        f"ERPNEXT_API_SECRET={keys['api_secret']}\nINVOICE_DIR=invoices\nSTATE_DIR=state\n"
    )
    print("ERPNext is ready and .env has the limited user's key.")


if __name__ == "__main__":
    main()
