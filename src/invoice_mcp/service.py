"""The five steps, without any MCP in them."""

import json
import re
import secrets
import threading
from pathlib import Path

from . import approval, checks
from .erp import Erp, ErpError
from .models import Check, InvoiceFields
from .pdf import PdfError, PdfText, read_pdf
from .store import Store, canonical, sha256

ACTOR = "mcp-server"
FILE_NAME = re.compile(r"[\w][\w .-]{0,100}\.pdf", re.IGNORECASE)


class Refused(Exception):
    """A request the connector turns down; the message is safe to show to the model."""


class Service:
    def __init__(self, erp: Erp, store: Store, invoice_dir: Path, state_dir: Path):
        self.erp, self.store = erp, store
        self.invoice_dir, self.state_dir = invoice_dir, state_dir
        self._saving = threading.Lock()

    def list_new(self) -> list[str]:
        saved = self.store.all("SELECT invoice_id FROM proposals WHERE erp_name IS NOT NULL")
        done = {r["invoice_id"] for r in saved}
        names = sorted(
            p.name for p in self.invoice_dir.glob("*.pdf") if FILE_NAME.fullmatch(p.name)
        )
        new = [n for n in names if n not in done]
        self.store.log(ACTOR, "listed", count=len(new))
        return new

    def read(self, invoice_id: str) -> PdfText:
        pdf = self._pdf(invoice_id)
        # The hidden text goes to the log for a person, never to the model.
        self.store.log(
            ACTOR, "read", invoice=invoice_id, pdf_sha256=pdf.sha256, hidden_text=pdf.hidden[:500]
        )
        return pdf

    def check(self, invoice_id: str, fields: InvoiceFields) -> tuple[str, list[Check]]:
        pdf = self._pdf(invoice_id)
        results, _ = self._run_checks(pdf, fields)
        check_id = f"C-{secrets.token_hex(4)}"
        passed = all(c.passed for c in results)
        dumped = [c.model_dump() for c in results]
        self.store.run(
            "INSERT INTO checks VALUES (?,?,?,?,?,?)",
            check_id,
            invoice_id,
            pdf.sha256,
            canonical(fields.model_dump(mode="json")),
            int(passed),
            canonical(dumped),
        )
        self.store.log(
            ACTOR,
            "checked",
            invoice=invoice_id,
            check=check_id,
            passed=passed,
            failed=[c.name for c in results if not c.passed],
        )
        return check_id, results

    def propose(self, check_id: str) -> tuple[str, dict]:
        row = self.store.one("SELECT * FROM checks WHERE id = ?", check_id)
        if row is None:
            raise Refused("unknown check id")
        if not row["passed"]:
            failed = [c["name"] for c in json.loads(row["results"]) if not c["passed"]]
            self.store.log(ACTOR, "proposal_refused", check=check_id, failed=failed)
            raise Refused(f"this invoice failed: {', '.join(failed)}. It can't be proposed")
        fields = InvoiceFields.model_validate_json(row["fields"])
        pdf = self._pdf(row["invoice_id"])
        if pdf.sha256 != row["pdf_sha256"]:
            raise Refused("the PDF changed since it was checked, check it again")
        results, found = self._run_checks(pdf, fields)
        self._require_passed(results)
        document = build_document(fields, *found)
        body = {
            "invoice_id": row["invoice_id"],
            "pdf_sha256": pdf.sha256,
            "fields": fields.model_dump(mode="json"),
            "document": document,
        }
        text = canonical(body)
        # Same entry, same id: proposing twice doesn't leave two things to approve.
        proposal_id = f"P-{sha256(text)[:12]}"
        self.store.run(
            "INSERT OR IGNORE INTO proposals (id, invoice_id, invoice_key, body) VALUES (?,?,?,?)",
            proposal_id,
            row["invoice_id"],
            document["custom_invoice_key"],
            text,
        )
        self.store.log(
            ACTOR,
            "proposed",
            invoice=row["invoice_id"],
            check=check_id,
            proposal=proposal_id,
            body_sha256=sha256(text),
        )
        return proposal_id, body

    def save(self, proposal_id: str) -> tuple[str, bool]:
        """Returns the ERPNext name, and whether this call created it."""
        with self._saving:
            return self._save(proposal_id)

    def _save(self, proposal_id: str) -> tuple[str, bool]:
        proposal = self.store.one("SELECT * FROM proposals WHERE id = ?", proposal_id)
        if proposal is None:
            raise Refused("unknown proposal id")
        if proposal["erp_name"]:
            self.store.log(ACTOR, "already_saved", proposal=proposal_id, erp=proposal["erp_name"])
            return proposal["erp_name"], False
        try:
            approver = approval.verify(self.store, self.state_dir, proposal_id, proposal["body"])
        except approval.ApprovalError as e:
            self.store.log(ACTOR, "save_refused", proposal=proposal_id, reason=str(e))
            raise Refused(str(e)) from None

        # An earlier attempt may have saved it and crashed before writing that down here.
        if done := self.erp.invoice_with_key(proposal["invoice_key"]):
            return self._saved(proposal_id, done["name"], approver, created=False)

        body = json.loads(proposal["body"])
        pdf = self._pdf(body["invoice_id"])
        if pdf.sha256 != body["pdf_sha256"]:
            self.store.log(ACTOR, "save_refused", proposal=proposal_id, reason="PDF changed")
            raise Refused("the PDF changed since it was approved")
        fields = InvoiceFields.model_validate(body["fields"])
        try:
            self._require_passed(self._run_checks(pdf, fields)[0])
        except Refused as e:
            self.store.log(ACTOR, "save_refused", proposal=proposal_id, reason=str(e))
            raise

        try:
            doc = self.erp.create_draft(body["document"])
        except ErpError as e:
            # No answer doesn't mean nothing was saved.
            if done := self.erp.invoice_with_key(proposal["invoice_key"]):
                return self._saved(proposal_id, done["name"], approver, created=True)
            self.store.log(ACTOR, "save_failed", proposal=proposal_id, reason=str(e))
            raise
        name, created = self._saved(proposal_id, doc["name"], approver, created=True)
        if doc.get("docstatus") != 0 or checks.dec(doc.get("grand_total")) != fields.total:
            self.store.log(
                ACTOR,
                "saved_but_different",
                proposal=proposal_id,
                erp=name,
                grand_total=str(doc.get("grand_total")),
                docstatus=doc.get("docstatus"),
            )
            raise Refused(
                f"{name} was saved, but ERPNext's total or status differs from what was "
                "approved. A person must look at it in ERPNext"
            )
        return name, created

    def _saved(self, proposal_id: str, name: str, approver: str, created: bool) -> tuple[str, bool]:
        self.store.run("UPDATE proposals SET erp_name = ? WHERE id = ?", name, proposal_id)
        self.store.log(
            ACTOR,
            "saved_draft",
            proposal=proposal_id,
            erp=name,
            approved_by=approver,
            created_now=created,
        )
        return name, created

    def _pdf(self, invoice_id: str) -> PdfText:
        path = self.invoice_dir / invoice_id
        if not FILE_NAME.fullmatch(invoice_id) or path.is_symlink() or not path.is_file():
            raise Refused("no such invoice, use a name from list_new_invoices")
        try:
            return read_pdf(path)
        except PdfError as e:
            self.store.log(ACTOR, "unreadable", invoice=invoice_id, reason=str(e))
            raise Refused(f"can't read this invoice: {e}") from None

    def _run_checks(self, pdf: PdfText, fields: InvoiceFields) -> tuple[list[Check], tuple]:
        supplier = self.erp.supplier(fields.supplier_name)
        po = self.erp.purchase_order(fields.po_number)
        existing = self.erp.invoices_from(supplier["name"]) if supplier else []
        results = checks.run_checks(fields, pdf.visible, pdf.hidden, supplier, po, existing)
        return results, (supplier, po)

    @staticmethod
    def _require_passed(results: list[Check]) -> None:
        if failed := [f"{c.name} ({c.detail})" for c in results if not c.passed]:
            raise Refused(f"no longer passes: {'; '.join(failed)}")


def invoice_key(supplier: str, invoice_number: str) -> str:
    return sha256(canonical([supplier, checks.normal_number(invoice_number)]))[:32]


def build_document(fields: InvoiceFields, supplier: dict, po: dict) -> dict:
    rows = {row["item_code"]: row for row in po["items"]}
    return {
        "supplier": supplier["name"],
        "company": po["company"],
        "currency": fields.currency,
        "bill_no": fields.invoice_number,
        "bill_date": fields.invoice_date.isoformat(),
        "custom_invoice_key": invoice_key(supplier["name"], fields.invoice_number),
        "items": [
            {
                "item_code": line.item_code,
                "qty": str(line.quantity),
                "rate": str(line.unit_price),
                "purchase_order": po["name"],
                "po_detail": rows[line.item_code]["name"],
            }
            for line in fields.lines
        ],
        "taxes": [
            {k: tax[k] for k in ("charge_type", "account_head", "description", "rate")}
            for tax in po.get("taxes", [])
        ],
    }
