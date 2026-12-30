"""The ten invoices against a real ERPNext. Start one with infra/start.sh, then: pytest -m live"""

import httpx
import pytest

from demo import data
from demo.invoices import printed_fields
from invoice_mcp import approval
from invoice_mcp.config import load_config
from invoice_mcp.erp import Erp, ErpError
from invoice_mcp.models import InvoiceFields
from invoice_mcp.service import Refused, Service
from invoice_mcp.store import Store, sha256

from .conftest import PASSPHRASE

pytestmark = pytest.mark.live
INVOICES = "/api/resource/Purchase Invoice"


@pytest.fixture(scope="module")
def config():
    return load_config()


@pytest.fixture(scope="module")
def user(config):
    token = f"token {config.api_key}:{config.api_secret}"
    return httpx.Client(base_url=config.erp_url, headers={"Authorization": token}, timeout=60)


@pytest.fixture(scope="module")
def admin(config):
    http = httpx.Client(base_url=config.erp_url, timeout=60)
    http.post("/api/method/login", data={"usr": "Administrator", "pwd": "admin"}).raise_for_status()
    return http


def drafts(admin):
    params = {"filters": '[["custom_invoice_key","is","set"]]', "limit_page_length": 0}
    return [d["name"] for d in admin.get(INVOICES, params=params).json()["data"]]


@pytest.fixture
def live(config, admin, state, tmp_path):
    for name in drafts(admin):
        admin.delete(f"{INVOICES}/{name}").raise_for_status()
    erp = Erp(config.erp_url, config.api_key, config.api_secret)
    return Service(erp, Store(tmp_path), config.invoice_dir, state)


def process(service, state, name):
    check_id, results = service.check(name, InvoiceFields.model_validate(printed_fields(name)))
    failed = {c.name for c in results if not c.passed}
    print([f"{c.name}: {c.detail}" for c in results if not c.passed])  # shown if a test fails
    if failed:
        with pytest.raises(Refused):
            service.propose(check_id)
        return failed, None
    pid, _ = service.propose(check_id)
    with pytest.raises(Refused, match="not approved"):
        service.save(pid)
    body = service.store.one("SELECT body FROM proposals WHERE id = ?", pid)["body"]
    approval.approve(service.store, state, pid, "tester", PASSPHRASE, sha256(body))
    return failed, pid


@pytest.mark.parametrize("name", data.INVOICES)
def test_invoice(live, state, admin, name):
    failed, pid = process(live, state, name)
    assert failed == data.INVOICES[name][3]
    if failed:
        assert drafts(admin) == []
        return
    saved, created = live.save(pid)
    assert created and drafts(admin) == [saved]
    doc = admin.get(f"{INVOICES}/{saved}").json()["data"]
    fields = printed_fields(name)
    assert doc["docstatus"] == 0
    assert f"{doc['grand_total']:.2f}" == fields["total"]
    assert doc["items"][0]["purchase_order"] == fields["po_number"]


def test_erpnext_itself_refuses_a_second_entry(live, state, admin):
    """Skip the connector's own lookups, so only the unique field is left."""
    _, pid = process(live, state, "invoice-01.pdf")
    saved, _ = live.save(pid)
    assert live.save(pid) == (saved, False)
    _, body = live.propose(
        live.check(
            "invoice-02.pdf", InvoiceFields.model_validate(printed_fields("invoice-02.pdf"))
        )[0]
    )
    key = admin.get(f"{INVOICES}/{saved}").json()["data"]["custom_invoice_key"]
    with pytest.raises(ErpError, match="refused"):
        live.erp.create_draft(body["document"] | {"custom_invoice_key": key})
    assert drafts(admin) == [saved]


def test_the_connectors_user_cannot_submit_pay_or_delete(live, state, admin, user):
    _, pid = process(live, state, "invoice-01.pdf")
    saved, _ = live.save(pid)
    path = f"{INVOICES}/{saved}"
    _, body = live.propose(
        live.check(
            "invoice-02.pdf", InvoiceFields.model_validate(printed_fields("invoice-02.pdf"))
        )[0]
    )

    attempts = {
        "create already submitted": user.post(INVOICES, json=body["document"] | {"docstatus": 1}),
        "submit the draft": user.put(path, json={"docstatus": 1}),
        "submit by method": user.post(path, params={"run_method": "submit"}),
        "edit the draft": user.put(path, json={"remarks": "x"}),
        "delete the draft": user.delete(path),
        "pay": user.post("/api/resource/Payment Entry", json={"payment_type": "Pay"}),
        "add a supplier": user.post("/api/resource/Supplier", json={"supplier_name": "X"}),
        "read bank accounts": user.get("/api/resource/Bank Account"),
    }
    assert {what: r.status_code for what, r in attempts.items()} == dict.fromkeys(attempts, 403)
    assert admin.get(path).json()["data"]["docstatus"] == 0
    assert drafts(admin) == [saved]
