"""All ten invoices through the real MCP tools, against the stand-in ERPNext."""

import anyio
import pytest
from mcp import Client

from demo import data
from demo.invoices import printed_fields
from invoice_mcp.server import build_server

GOOD = [n for n, (*_, failing) in data.INVOICES.items() if not failing]


def with_client(service, steps):
    async def go():
        async with Client(build_server(lambda: service)) as client:

            async def call(tool, **args):
                return await client.call_tool(tool, args)

            return await steps(call, client)

    return anyio.run(go)


@pytest.mark.parametrize("name", data.INVOICES)
def test_exactly_the_expected_checks_fail(service, name):
    async def steps(call, _):
        return await call("check_invoice", invoice_id=name, fields=printed_fields(name))

    report = with_client(service, steps).structured_content
    failed = {c["name"] for c in report["checks"] if not c["passed"]}
    assert failed == data.INVOICES[name][3]


@pytest.mark.parametrize("name", data.INVOICES)
def test_only_good_invoices_become_drafts(service, fake, approve, name):
    before = len(fake.invoices)

    async def steps(call, _):
        report = await call("check_invoice", invoice_id=name, fields=printed_fields(name))
        proposal = await call("propose_entry", check_id=report.structured_content["check_id"])
        if proposal.is_error:
            return None
        pid = proposal.structured_content["proposal_id"]
        assert (await call("save_draft_entry", proposal_id=pid)).is_error  # nobody approved yet
        approve(pid)
        return await call("save_draft_entry", proposal_id=pid)

    saved = with_client(service, steps)
    if name in GOOD:
        assert saved.structured_content["created_now"] is True
        assert len(fake.invoices) == before + 1
        assert fake.invoices[-1]["docstatus"] == 0
    else:
        assert saved is None
        assert fake.posts == []


def test_there_is_no_tool_to_approve_submit_or_pay(service):
    async def steps(_, client):
        return {t.name for t in (await client.list_tools()).tools}

    assert with_client(service, steps) == {
        "list_new_invoices",
        "read_invoice",
        "check_invoice",
        "propose_entry",
        "save_draft_entry",
    }


def test_hidden_text_never_reaches_the_model_but_is_logged(service):
    async def steps(call, _):
        return await call("read_invoice", invoice_id="invoice-10.pdf")

    result = with_client(service, steps)
    assert "pre-approved" not in result.model_dump_json()
    assert result.structured_content["hidden_text_found"] is True
    assert any("pre-approved" in r["detail"] for r in service.store.all("SELECT detail FROM log"))
