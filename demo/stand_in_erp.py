"""A small stand-in for the parts of ERPNext's HTTP API the connector uses. It is NOT ERPNext.

It lets the tests and the demo run without Docker: uv run python -m demo.stand_in_erp
Entries live in memory and are gone when it stops.
"""

import json
import threading
from decimal import Decimal
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote

import httpx

from demo import data


class FakeErp(httpx.BaseTransport):
    def __init__(self):
        self.lock = threading.Lock()
        self.crash_after_save = False
        self.posts: list[dict] = []
        self.suppliers = [
            {"name": s, "supplier_name": s, "disabled": 0, "on_hold": 0} for s in data.SUPPLIERS
        ]
        self.orders = {name: self._order(name) for name in data.ORDERS}
        order, number = data.ALREADY_ENTERED
        self.invoices = [
            {
                "name": "PINV-OLD",
                "supplier": data.ORDERS[order][0],
                "docstatus": 0,
                "bill_no": number,
                "custom_invoice_key": None,
                "grand_total": 1,
            }
        ]

    @staticmethod
    def _order(name: str) -> dict:
        supplier, rows = data.ORDERS[name]
        net = sum(Decimal(price) * qty for _, qty, price in rows)
        return {
            "name": name,
            "supplier": supplier,
            "company": data.COMPANY,
            "docstatus": 1,
            "status": "To Receive and Bill",
            "currency": data.CURRENCY,
            "per_billed": 0.0,
            "total_taxes_and_charges": float(net * data.TAX_RATE / 100),
            "items": [
                {"name": f"{name}-{i}", "item_code": item, "qty": float(qty), "rate": float(price)}
                for i, (item, qty, price) in enumerate(rows)
            ],
            "taxes": [
                {
                    "charge_type": "On Net Total",
                    "account_head": "Tax - TLD",
                    "description": "Tax",
                    "rate": float(data.TAX_RATE),
                }
            ],
        }

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        parts = unquote(request.url.path).removeprefix("/api/resource/").split("/", 1)
        if request.method == "POST":
            return self._create(json.loads(request.content))
        if len(parts) == 2:
            return httpx.Response(200, json={"data": self.orders[parts[1]]})
        rows = {
            "Supplier": self.suppliers,
            "Purchase Order": list(self.orders.values()),
            "Purchase Invoice": self.invoices,
        }[parts[0]]
        for field, op, value in json.loads(request.url.params["filters"]):
            rows = [r for r in rows if (r[field] == value) == (op == "=")]
        return httpx.Response(200, json={"data": rows})

    def _create(self, doc: dict) -> httpx.Response:
        with self.lock:
            self.posts.append(doc)
            if any(i["custom_invoice_key"] == doc["custom_invoice_key"] for i in self.invoices):
                return httpx.Response(409, json={"exc_type": "UniqueValidationError"})
            net = sum(Decimal(i["qty"]) * Decimal(i["rate"]) for i in doc["items"])
            total = net * (100 + data.TAX_RATE) / 100
            saved = {**doc, "name": f"PINV-{len(self.invoices):04}", "grand_total": float(total)}
            self.invoices.append(saved)
        if self.crash_after_save:
            self.crash_after_save = False
            raise httpx.ReadTimeout("connection lost")
        return httpx.Response(200, json={"data": saved})


def page(erp: FakeErp) -> str:
    rows = "".join(
        f"<tr><td>{escape(i['name'])}<td>{escape(i['supplier'])}<td>{escape(i['bill_no'])}"
        f"<td>{i['grand_total']:,.2f}<td>Draft"
        for i in erp.invoices
    )
    return (
        "<!doctype html><meta charset=utf-8><meta http-equiv=refresh content=2>"
        "<title>Stand-in ERP</title><style>body{font:16px system-ui;margin:40px}"
        "td,th{padding:8px 20px 8px 0;text-align:left;border-bottom:1px solid #ccc}</style>"
        "<h1>Purchase invoices</h1><p>Stand-in for ERPNext, made-up data."
        f"<table><tr><th>Entry<th>Supplier<th>Invoice<th>Total<th>Status{rows}</table>"
    )


def make_server(erp: FakeErp, port: int = 8080) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/":
                return self._send(200, "text/html; charset=utf-8", page(erp).encode())
            self._forward()

        def do_POST(self):
            self._forward()

        def _forward(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            url = f"http://stand-in{self.path}"
            try:
                r = erp.handle_request(httpx.Request(self.command, url, content=body))
            except (KeyError, ValueError):
                r = httpx.Response(404, json={"exc_type": "DoesNotExistError"})
            self._send(r.status_code, "application/json", r.content)

        def _send(self, status: int, kind: str, body: bytes):
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


if __name__ == "__main__":
    print("Stand-in ERP on http://127.0.0.1:8080 (Ctrl+C stops it)")
    make_server(FakeErp()).serve_forever()
