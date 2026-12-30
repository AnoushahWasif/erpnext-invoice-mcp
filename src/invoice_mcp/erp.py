"""The only code that talks to ERPNext. It can look things up and create a draft, nothing else."""

import json
import re
from urllib.parse import quote

import httpx


class ErpError(Exception):
    pass


class Erp:
    def __init__(
        self, url: str, key: str, secret: str, transport: httpx.BaseTransport | None = None
    ):
        self._http = httpx.Client(
            base_url=url,
            headers={"Authorization": f"token {key}:{secret}", "Accept": "application/json"},
            timeout=30,
            transport=transport,
        )

    def _call(self, method: str, path: str, **kwargs: object) -> object:
        try:
            r = self._http.request(method, path, **kwargs)
        except httpx.HTTPError as e:
            raise ErpError(f"ERPNext did not answer ({type(e).__name__})") from e
        if r.is_error:
            raise ErpError(f"ERPNext refused: HTTP {r.status_code} {_reason(r)}".strip())
        try:
            return r.json()["data"]
        except (ValueError, KeyError, TypeError):
            raise ErpError("ERPNext sent an answer that isn't the expected JSON") from None

    def _list(self, doctype: str, filters: list, fields: list[str]) -> list[dict]:
        params = {
            "filters": json.dumps(filters),
            "fields": json.dumps(fields),
            "limit_page_length": 0,  # no limit: a missed page could miss a duplicate
        }
        return self._call("GET", f"/api/resource/{quote(doctype)}", params=params)

    def supplier(self, name: str) -> dict | None:
        fields = ["name", "supplier_name", "disabled", "on_hold"]
        found = self._list("Supplier", [["supplier_name", "=", name]], fields)
        # MariaDB also matches accents loosely, so compare again here
        found = [s for s in found if s["supplier_name"].casefold() == name.casefold()]
        if len(found) > 1:
            raise ErpError(f"{len(found)} suppliers are called '{name}'")
        return found[0] if found else None

    def purchase_order(self, name: str) -> dict | None:
        found = self._list("Purchase Order", [["name", "=", name]], ["name"])
        if not found:
            return None
        return self._call(
            "GET", f"/api/resource/Purchase%20Order/{quote(found[0]['name'], safe='')}"
        )

    def invoices_from(self, supplier: str) -> list[dict]:
        filters = [["supplier", "=", supplier], ["docstatus", "!=", 2]]
        return self._list("Purchase Invoice", filters, ["name", "bill_no"])

    def invoice_with_key(self, key: str) -> dict | None:
        fields = ["name", "docstatus", "grand_total"]
        found = self._list("Purchase Invoice", [["custom_invoice_key", "=", key]], fields)
        return found[0] if found else None

    def create_draft(self, document: dict) -> dict:
        return self._call(
            "POST", "/api/resource/Purchase%20Invoice", json={**document, "docstatus": 0}
        )


def _reason(r: httpx.Response) -> str:
    """ERPNext puts the readable reason in a JSON list of JSON strings, with HTML in it."""
    try:
        body = r.json()
        texts = [json.loads(m)["message"] for m in json.loads(body.get("_server_messages", "[]"))]
        reason = " ".join(texts) or body.get("exception") or body.get("exc_type") or ""
    except (ValueError, KeyError, TypeError, AttributeError):
        return ""
    return " ".join(re.sub(r"<[^>]*>", "", str(reason)).split())[:300]
