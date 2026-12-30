# Architecture (v1)

Written before the code. Later changes get a new numbered decision at the bottom.

## Context

A supplier sends a PDF invoice. Claude reads it, ordinary code checks it against ERPNext, a person approves it, and a **draft** Purchase Invoice is saved. Submitting and paying stay in ERPNext, done by a person.

```mermaid
flowchart LR
    PDF[Invoice PDFs] --> S[MCP server<br/>5 tools]
    C[Claude] <-->|stdio| S
    S <-->|HTTP API<br/>limited user| E[(ERPNext<br/>Docker, unmodified)]
    S --> D[(SQLite<br/>proposals, approvals, log)]
    H[Person] -->|own terminal<br/>+ passphrase| A[invoice-approve]
    A -->|signed approval| D
```

## Data flow

1. `list_new_invoices` lists PDFs that have no saved draft.
2. `read_invoice` returns the text a person could see on the page. Hidden text is held back and reported.
3. Claude turns the text into fields and calls `check_invoice`. Code runs every check.
4. `propose_entry` accepts only a check where everything passed. It stores the exact entry and its SHA-256.
5. The person runs `invoice-approve approve <id>`, reads the entry and types a passphrase.
6. `save_draft_entry` verifies the signature, runs the checks again and creates the draft.

## Decisions

1. **Approval is outside the MCP connection.** MCP can ask the user a question (elicitation), but the client answers it, and Claude Code can be configured to answer automatically. A separate command keeps the decision out of the client.
2. **Approvals are Ed25519 signatures.** The private key is encrypted with the passphrase. The server only uses the public key, so it can check an approval but not make one. The signature covers the entry's hash, the approver and an expiry time.
3. **The model reads, code decides.** Every value Claude reports must appear in the PDF's visible text. Maths uses `Decimal`.
4. **Any failed check blocks the invoice.** No override in v1; a person can still enter it in ERPNext by hand.
5. **Hidden means "not visible when rendered".** Each page is rendered and each character's area is checked for contrast, which covers white, invisible, covered and off-page text with one rule. Text under 4 pt counts as hidden too.
6. **Duplicates are stopped twice.** A lookup before proposing and saving, then a unique custom field in ERPNext (`custom_invoice_key`, from supplier + invoice number). The second also covers a crash or two saves at once. A custom field is configuration; ERPNext's code is not changed.
7. **Drafts only, twice.** The client has no submit call and always sends `docstatus: 0`. The ERPNext user's role has no submit permission.
8. **The log is a SQLite table that refuses updates and deletes**, and each row includes the hash of the row before it.
9. **A stand-in for ERPNext's API runs the tests and the demo** (29 Dec 2026). Docker wasn't available on the dev laptop. It copies only the calls the connector makes, so it proves the connector's logic and not ERPNext's behaviour: the unique field and the role without submit still need a run on real ERPNext.
10. **Real ERPNext runs in GitHub Actions** (30 Dec 2026), from the official images at a pinned version. The connector's role can read suppliers, orders, invoices, items and accounts, and create invoices. Items and accounts were added after ERPNext refused to save without them; removing either breaks saving.

## Threat model (STRIDE)

| Threat | Example | Answer | What remains |
|---|---|---|---|
| Spoofing | Something pretends to be the approver | Passphrase-protected signing key | Someone who has the passphrase |
| Tampering | Entry changed after approval | Signature covers the entry's hash; the PDF's hash is checked again | Replacing the public key file with access to the laptop |
| Repudiation | "I never approved that" | Signed approval and chained log | Someone with file access can rebuild the whole log |
| Information disclosure | API secret leaks | `.env` ignored by git, never logged or returned | Invoice text goes to the model provider |
| Denial of service | Huge or broken PDF | Size and page limits, clear errors | |
| Elevation of privilege | Invoice text tells Claude to approve or submit | No tool can approve or submit; ERPNext role can't submit | A client with shell access can read `.env` and call ERPNext directly, still limited to that role |

## Not in v1

Scanned images (OCR), more than one currency, partial deliveries, email inbox, web page.
