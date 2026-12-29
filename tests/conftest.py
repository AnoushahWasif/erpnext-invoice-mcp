import pytest

from demo import data
from demo.invoices import draw, printed_fields
from demo.stand_in_erp import FakeErp
from invoice_mcp import approval
from invoice_mcp.erp import Erp
from invoice_mcp.models import InvoiceFields
from invoice_mcp.service import Service
from invoice_mcp.store import Store, sha256

PASSPHRASE = "only for the tests"


@pytest.fixture(scope="session")
def state(tmp_path_factory):
    folder = tmp_path_factory.mktemp("keys")
    approval.create_keys(folder, PASSPHRASE)
    return folder


@pytest.fixture
def fake():
    return FakeErp()


@pytest.fixture
def service(fake, state, tmp_path):
    folder = tmp_path / "invoices"
    folder.mkdir()
    for name in data.INVOICES:
        draw(name, folder)
    erp = Erp("http://erp.test", "key", "secret", transport=fake)
    return Service(erp, Store(tmp_path / "state"), folder, state)


@pytest.fixture
def fields():
    return lambda name, **changes: InvoiceFields.model_validate(printed_fields(name) | changes)


@pytest.fixture
def propose(service, fields):
    def go(name="invoice-01.pdf"):
        return service.propose(service.check(name, fields(name))[0])[0]

    return go


@pytest.fixture
def approve(service, state):
    def go(proposal_id, **kwargs):
        body = service.store.one("SELECT body FROM proposals WHERE id = ?", proposal_id)["body"]
        approval.approve(
            service.store,
            state,
            proposal_id,
            "tester",
            kwargs.pop("passphrase", PASSPHRASE),
            sha256(body),
            **kwargs,
        )

    return go
