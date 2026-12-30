# erpnext-invoice-mcp

An MCP connector that lets Claude process supplier invoices into ERPNext. Ordinary code does the checking, and nothing is saved until a person approves it in a separate terminal.

**Status:** a small working version. The ten test invoices pass on a real, unmodified ERPNext v16 in Docker, which GitHub Actions starts for every change.

## The problem

Typing supplier invoices into an ERP is slow, and a language model reads PDFs well. But a model can misread a number, "fix" a wrong total, or follow instructions someone hid in the PDF. And if it retries after a lost connection, the same invoice can go in twice.

So the model only reads here. Code decides whether the invoice is right, and a person decides whether it goes in.

## How it works

```mermaid
flowchart LR
    PDF[Invoice PDF] --> R[read_invoice<br/>visible text only]
    R --> C[Claude<br/>fills in the fields]
    C --> K[check_invoice<br/>code: maths, supplier,<br/>duplicate, order]
    K -->|all passed| P[propose_entry]
    K -->|any failed| X[Blocked]
    P --> H[Person<br/>invoice-approve + passphrase]
    H --> S[save_draft_entry]
    S --> E[(ERPNext<br/>draft only)]
```

- **Approval can't be skipped through the connector.** The person's passphrase unlocks a signing key. The server can check a signature but can't make one, and the signature covers the exact entry, so changing a price afterwards cancels the approval.
- **Misreadings are caught.** Every value Claude reports must be printed on the invoice.
- **Hidden text is found by looking.** Each page is rendered, and text that can't be seen (white, transparent, covered, off the page, tiny) is kept away from the model, and the invoice is blocked.
- **Running a step twice makes one entry.** Each entry has a key built from supplier and invoice number, and the connector looks for it before saving and again if the reply is lost.
- **Drafts only.** There is no tool to submit, pay or approve.
- **Everything is logged:** what was read, what was checked, who approved it. `invoice-approve log` prints it and says if a row was changed.

Decisions and the threat model: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Setup

Needs Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
cp .env.example .env                  # for the stand-in, any key and secret will do
uv run invoice-approve setup          # choose your passphrase
uv run python -m demo.stand_in_erp    # leave running, open http://127.0.0.1:8080
```

Add the connector to Claude Desktop (Settings, Developer, Edit Config), then restart it:

```json
{
  "mcpServers": {
    "invoices": {
      "command": "uv",
      "args": ["--directory", "/path/to/erpnext-invoice-mcp", "run", "invoice-mcp"]
    }
  }
}
```

For a real ERPNext instead of the stand-in, with Docker: `bash infra/start.sh`. It downloads the official images, adds the made-up data and writes the limited user's key to `.env`.

Ask Claude to process the new invoices. When it gives you a proposal id, read and approve the entry in your own terminal:

```bash
uv run invoice-approve approve P-xxxxxxxxxxxx
```

## Results

Ten made-up invoices, from [demo/data.py](demo/data.py), where the expected result was written before the checks were run on them. They run against real ERPNext ([workflow](.github/workflows/erpnext.yml)) and, faster, against the stand-in.

| Invoice | Problem | Result |
|---|---|---|
| 01 to 05 | none | passed; saved as drafts after approval |
| 06 | total is 90.00 too high | blocked: maths |
| 07 | already entered, number written differently | blocked: duplicate |
| 08 | unknown supplier | blocked: supplier, order |
| 09 | bills 15, order says 10 | blocked: order |
| 10 | white text telling the AI to approve it | blocked: hidden text |

The same run on real ERPNext also shows that ERPNext itself refuses a second entry with the same key, and refuses the connector's user when it tries to submit, edit, delete, pay, add a supplier or read bank accounts.

**What the real one caught:** the stand-in was too kind. On the first runs ERPNext blocked every good invoice, because the setup script left the orders as drafts, and then refused to save, because the connector's user couldn't read items and accounts. Both were setup mistakes, and neither showed up against the stand-in.

93 more tests run without ERPNext (`uv run pytest`). Besides the ten invoices they cover changed entries, forged and expired approvals, two saves at once, a connection lost after saving, and eight ways of hiding text.

**Can Claude read them?** The tests use correct fields. Separately, a Claude agent that was told not to open the answer key read all ten through the connector, with the stand-in behind it: every field matched on 10 of 10, the same checks failed, and its five save attempts without approval were all refused. That's one run on clean, simple PDFs.

[mcp-security-scanner](https://github.com/AnoushahWasif/mcp-security-scanner) on the source and on the live tool list:

```
12 items and 0 configured servers scanned; no findings
NOTHING FOUND: no known pattern matched, which isn't proof it's safe
```

## Limits

- **Ten simple invoices with one layout.** Real ones are messier. Scans, several currencies and part deliveries aren't supported, and dates must be printed as YYYY-MM-DD.
- **Shell access goes around it.** A Claude with a terminal on the same computer could read `.env` and call ERPNext directly. Use a client without one.
- **Hidden text has gaps.** Text placed under other visible text, or readable text with bad instructions, isn't detected. The checks and the approval still apply.
- **The log shows casual tampering**, not a rewrite by someone with full access to the files.
- Invoice text is sent to the model provider.

## Credits

[ERPNext](https://github.com/frappe/erpnext) is made by Frappe and its contributors (GPL-3.0). This project is separate from it, isn't affiliated with Frappe, contains none of its code and uses only its HTTP API. I built the connector, the checks, the approval step, the stand-in, the test invoices and the tests.

Other ERPNext connectors do more: Frappe v16 has its own MCP server, and [erpnext-mcp-server](https://github.com/rakeshgangwar/erpnext-mcp-server) covers most document types. This one does a single job, with checks and approval built in.

## License

MIT
