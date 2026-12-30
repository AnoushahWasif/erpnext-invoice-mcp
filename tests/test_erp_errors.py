import json

import httpx
import pytest

from invoice_mcp.erp import Erp, ErpError


def erp_that_answers(response):
    return Erp("http://erp.test", "k", "s", transport=httpx.MockTransport(lambda _: response))


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (
            {"_server_messages": json.dumps([json.dumps({"message": "No <b>access</b> here"})])},
            "HTTP 403 No access here",
        ),
        ({"exc_type": "PermissionError"}, "HTTP 403 PermissionError"),
        ({"_server_messages": "not json"}, "HTTP 403"),
        ([], "HTTP 403"),
    ],
)
def test_the_reason_is_readable(body, expected):
    with pytest.raises(ErpError) as e:
        erp_that_answers(httpx.Response(403, json=body)).invoices_from("X")
    assert str(e.value) == f"ERPNext refused: {expected}"


def test_a_page_that_is_not_json():
    with pytest.raises(ErpError, match="isn't the expected JSON"):
        erp_that_answers(httpx.Response(200, text="<html>")).invoices_from("X")
