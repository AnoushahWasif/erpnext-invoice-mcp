"""One-off: find the fewest read permissions the connector's user needs to save a draft."""

import re
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).parent.parent))
from demo.invoices import printed_fields  # noqa: E402
from infra.seed import ROLE, Admin  # noqa: E402
from invoice_mcp.config import load_config  # noqa: E402
from invoice_mcp.erp import Erp  # noqa: E402
from invoice_mcp.models import InvoiceFields  # noqa: E402
from invoice_mcp.service import build_document  # noqa: E402

MANAGER = "frappe.core.page.permission_manager.permission_manager"
CANDIDATES = [
    "Item",
    "Company",
    "Account",
    "Cost Center",
    "Currency",
    "Price List",
    "UOM",
    "Payment Terms Template",
    "Fiscal Year",
    "Warehouse",
    "Address",
    "Contact",
    "Supplier Group",
    "Item Group",
    "Accounts Settings",
    "Buying Settings",
    "Purchase Receipt",
    "Project",
    "Tax Category",
    "Item Price",
    "Pricing Rule",
]
c = load_config()
erp, admin = Erp(c.erp_url, c.api_key, c.api_secret), Admin()
admin.login()
user = httpx.Client(
    base_url=c.erp_url, timeout=60, headers={"Authorization": f"token {c.api_key}:{c.api_secret}"}
)
f = InvoiceFields.model_validate(printed_fields("invoice-01.pdf"))
document = build_document(f, erp.supplier(f.supplier_name), erp.purchase_order(f.po_number))


def works(show=False) -> bool:
    r = user.post("/api/resource/Purchase Invoice", json=document | {"docstatus": 0})
    if show or r.status_code != 403 and r.is_error:
        print(r.status_code, re.sub(r"\s+", " ", r.text)[:2500], flush=True)
    if r.is_success:
        admin.http.delete(f"/api/resource/Purchase Invoice/{r.json()['data']['name']}")
    return r.is_success


print("== as seeded")
works(show=True)
granted = []
for d in CANDIDATES:
    r = admin.http.post(
        f"/api/method/{MANAGER}.add", json={"parent": d, "role": ROLE, "permlevel": 0}
    )
    print("grant read", d, r.status_code)
    if r.is_success:
        granted.append(d)
if not works():
    print("== read on all of them is not enough")
    works(show=True)
    admin.method(
        f"{MANAGER}.update",
        doctype="Purchase Invoice",
        role=ROLE,
        permlevel=0,
        ptype="write",
        value=1,
    )
    print("== plus write on Purchase Invoice:", works(show=True))
if works():
    for d in list(granted):
        admin.method(f"{MANAGER}.remove", doctype=d, role=ROLE, permlevel=0)
        if works():
            granted.remove(d)
        else:
            admin.method(f"{MANAGER}.add", parent=d, role=ROLE, permlevel=0)
    print("== NEEDED:", granted, "| works:", works())
