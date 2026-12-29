"""The way Claude runs it: a separate process over stdio, talking real HTTP."""

import os
import sys
import threading
from pathlib import Path

import anyio
from mcp import Client, StdioServerParameters, stdio_client

from demo.invoices import printed_fields
from demo.stand_in_erp import make_server


def test_whole_flow_over_stdio_and_http(fake, service, state, approve):
    http = make_server(fake, port=0)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    params = StdioServerParameters(
        command=sys.executable,
        args=["-c", "from invoice_mcp.server import main; main()"],
        env={
            **os.environ,
            "ERPNEXT_URL": f"http://127.0.0.1:{http.server_port}",
            "ERPNEXT_API_KEY": "k",
            "ERPNEXT_API_SECRET": "s",
            "INVOICE_DIR": str(service.invoice_dir),
            "STATE_DIR": str(state),
        },
        cwd=Path(__file__).parent.parent,
    )
    service.store = type(service.store)(state)

    async def go():
        async with Client(stdio_client(params)) as client:
            name = "invoice-01.pdf"
            args = {"invoice_id": name, "fields": printed_fields(name)}
            report = (await client.call_tool("check_invoice", args)).structured_content
            proposal = await client.call_tool("propose_entry", {"check_id": report["check_id"]})
            args = {"proposal_id": proposal.structured_content["proposal_id"]}
            refused = await client.call_tool("save_draft_entry", args)
            assert refused.is_error and "not approved yet" in refused.content[0].text
            approve(args["proposal_id"])
            return (await client.call_tool("save_draft_entry", args)).structured_content

    try:
        saved = anyio.run(go)
    finally:
        http.shutdown()
    assert saved["status"] == "draft" and fake.invoices[-1]["name"] == saved["erpnext_name"]
