"""A stand-in for ERPNext's HTTP API, with the same made-up data."""

import json
import threading
from decimal import Decimal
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
