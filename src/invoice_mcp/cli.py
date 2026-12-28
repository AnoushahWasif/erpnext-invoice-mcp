"""The person's side: see the exact entry, then approve it. Never reachable through MCP."""

import argparse
import getpass
import json
import sys

from . import approval
from .config import state_dir
from .store import Store, sha256


def clean(value: object) -> str:
    """Drop control characters, so invoice text can't redraw the screen."""
    return "".join(c if c.isprintable() else "?" for c in str(value))


def show(body: dict) -> None:
    fields, doc = body["fields"], body["document"]
    print(f"\n  File      {clean(body['invoice_id'])}")
    print(f"  Supplier  {clean(doc['supplier'])}")
    print(f"  Invoice   {clean(doc['bill_no'])}  dated {clean(doc['bill_date'])}")
    print(f"  Order     {clean(fields['po_number'])}")
    for line in fields["lines"]:
        print(
            f"    {clean(line['item_code']):<20} {line['quantity']:>8} x {line['unit_price']:>10}"
            f" = {line['amount']:>12}"
        )
    print(f"  Subtotal  {fields['subtotal']}\n  Tax       {fields['tax']}")
    print(f"  TOTAL     {fields['total']} {clean(fields['currency'])}\n")


def cmd_setup(store: Store) -> None:
    first = getpass.getpass("New passphrase (12+ characters): ")
    if first != getpass.getpass("Again: "):
        raise approval.ApprovalError("the two passphrases differ")
    approval.create_keys(state_dir(), first)
    store.log(getpass.getuser(), "key_created")
    print("Approval key created.")


def cmd_pending(store: Store) -> None:
    rows = store.all("SELECT id, invoice_id FROM proposals WHERE erp_name IS NULL")
    for r in rows:
        print(f"{r['id']}  {clean(r['invoice_id'])}")
    if not rows:
        print("Nothing is waiting.")


def cmd_approve(store: Store, proposal_id: str) -> None:
    row = store.one("SELECT body, erp_name FROM proposals WHERE id = ?", proposal_id)
    if row is None:
        raise approval.ApprovalError("unknown proposal id")
    if row["erp_name"]:
        raise approval.ApprovalError(f"already saved as {row['erp_name']}")
    show(json.loads(row["body"]))
    passphrase = getpass.getpass("Passphrase to approve this draft (empty to stop): ")
    who = getpass.getuser()
    if not passphrase:
        store.log(who, "approval_declined", proposal=proposal_id)
        print("Not approved.")
        return
    try:
        approval.approve(store, state_dir(), proposal_id, who, passphrase, sha256(row["body"]))
    except approval.ApprovalError as e:
        store.log(who, "approval_failed", proposal=proposal_id, reason=str(e))
        raise
    store.log(who, "approved", proposal=proposal_id, body_sha256=sha256(row["body"]))
    print("Approved for one hour. Claude can now save the draft.")


def cmd_log(store: Store) -> None:
    for r in store.all("SELECT * FROM log ORDER BY seq"):
        who, detail = clean(r["actor"]), clean(r["detail"])
        print(f"{r['seq']:>4} {r['at']} {who:<12} {r['action']:<18} {detail}")
    broken = store.broken_log_row()
    print("Log is intact." if broken is None else f"LOG WAS CHANGED at row {broken}.")


def main() -> None:
    parser = argparse.ArgumentParser(prog="invoice-approve")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("setup", help="create the approval key")
    sub.add_parser("pending", help="entries not saved yet")
    sub.add_parser("approve", help="read an entry and approve it").add_argument("proposal_id")
    sub.add_parser("log", help="everything that happened")
    args = parser.parse_args()
    if args.command in ("setup", "approve") and not sys.stdin.isatty():
        sys.exit("Run this yourself in a terminal; the passphrase can't be piped in.")
    store = Store(state_dir())
    try:
        if args.command == "approve":
            cmd_approve(store, args.proposal_id)
        else:
            {"setup": cmd_setup, "pending": cmd_pending, "log": cmd_log}[args.command](store)
    except approval.ApprovalError as e:
        sys.exit(f"Not done: {e}")
