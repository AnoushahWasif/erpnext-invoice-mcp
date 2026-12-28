import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest

from demo.invoices import draw
from invoice_mcp import approval, cli
from invoice_mcp.erp import ErpError
from invoice_mcp.service import Refused, Service
from invoice_mcp.store import Store, canonical, sha256


def test_not_saved_without_approval(service, fake, propose):
    with pytest.raises(Refused, match="not approved"):
        service.save(propose())
    assert fake.posts == []


def test_wrong_passphrase_approves_nothing(service, propose, approve):
    pid = propose()
    with pytest.raises(approval.ApprovalError, match="wrong passphrase"):
        approve(pid, passphrase="not the passphrase")
    with pytest.raises(Refused, match="not approved"):
        service.save(pid)


def test_approval_expires(service, fake, propose, approve):
    pid = propose()
    approve(pid, now=datetime.now(UTC) - timedelta(hours=2))
    with pytest.raises(Refused, match="expired"):
        service.save(pid)
    assert fake.posts == []


def test_entry_changed_after_approval(service, fake, propose, approve):
    pid = propose()
    approve(pid)
    body = json.loads(service.store.one("SELECT body FROM proposals")["body"])
    body["document"]["items"][0]["rate"] = "99.00"
    service.store.run("UPDATE proposals SET body = ? WHERE id = ?", canonical(body), pid)
    with pytest.raises(Refused, match="not the one that was approved"):
        service.save(pid)
    assert fake.posts == []


def test_approval_row_written_without_the_key(service, fake, propose, approve):
    real, target = propose("invoice-01.pdf"), propose("invoice-02.pdf")
    approve(real)
    row = service.store.one("SELECT * FROM approvals")
    body = service.store.one("SELECT body FROM proposals WHERE id = ?", target)["body"]
    forged = json.loads(row["statement"]) | {"proposal_id": target, "body_sha256": sha256(body)}
    for statement in (row["statement"], canonical(forged)):
        service.store.run(
            "INSERT OR REPLACE INTO approvals VALUES (?,?,?)", target, statement, row["signature"]
        )
        with pytest.raises(Refused):
            service.save(target)
    assert fake.posts == []


def test_entry_swapped_while_the_person_was_reading(service, state, propose):
    from .conftest import PASSPHRASE

    pid = propose()
    with pytest.raises(approval.ApprovalError, match="changed while"):
        approval.approve(service.store, state, pid, "tester", PASSPHRASE, sha256("what I saw"))


def test_pdf_changed_after_approval(service, fake, propose, approve):
    pid = propose()
    approve(pid)
    draw("invoice-02.pdf", service.invoice_dir).replace(service.invoice_dir / "invoice-01.pdf")
    with pytest.raises(Refused, match="PDF changed"):
        service.save(pid)
    assert fake.posts == []


def test_order_closed_after_approval(service, fake, propose, approve):
    pid = propose()
    approve(pid)
    fake.orders["DEMO-PO-0001"]["status"] = "Closed"
    with pytest.raises(Refused, match="not open for billing"):
        service.save(pid)
    assert fake.posts == []


def test_running_everything_twice_makes_one_entry(service, fake, propose, approve):
    pid = propose()
    assert propose() == pid
    approve(pid)
    name, created = service.save(pid)
    assert created and service.save(pid) == (name, False)
    assert len(fake.posts) == 1
    assert "invoice-01.pdf" not in service.list_new()


def test_connection_lost_after_erpnext_saved(service, fake, propose, approve):
    pid = propose()
    approve(pid)
    fake.crash_after_save = True
    name, _ = service.save(pid)
    assert service.save(pid) == (name, False)
    assert len(fake.posts) == 1


def test_connector_killed_before_it_noted_the_save(service, fake, propose, approve):
    pid = propose()
    approve(pid)
    name, _ = service.save(pid)
    service.store.run("UPDATE proposals SET erp_name = NULL")
    assert service.save(pid) == (name, False)
    assert len(fake.posts) == 1


def test_two_saves_at_the_same_moment(service, fake, propose, approve):
    pid = propose()
    approve(pid)
    before = len(fake.invoices)
    with ThreadPoolExecutor(8) as pool:
        names = {name for name, _ in pool.map(service.save, [pid] * 8)}
    assert len(names) == 1 and len(fake.invoices) == before + 1


def test_two_connectors_saving_at_the_same_moment(service, fake, propose, approve):
    """No shared lock here, so only ERPNext's unique field is left to stop a second entry."""
    pid = propose()
    approve(pid)
    before = len(fake.invoices)
    twins = [
        Service(service.erp, service.store, service.invoice_dir, service.state_dir)
        for _ in range(6)
    ]

    def save(s):
        try:
            return s.save(pid)[0]
        except Refused:  # the other one got there first; also safe
            return None

    with ThreadPoolExecutor(6) as pool:
        names = {n for n in pool.map(save, twins) if n}
    assert len(names) == 1 and len(fake.invoices) == before + 1


def test_same_invoice_after_the_local_database_is_lost(
    service, fake, propose, approve, fields, tmp_path
):
    pid = propose()
    approve(pid)
    service.save(pid)
    fresh = Service(service.erp, Store(tmp_path / "new"), service.invoice_dir, service.state_dir)
    check_id, _ = fresh.check("invoice-01.pdf", fields("invoice-01.pdf"))
    with pytest.raises(Refused, match="duplicate"):
        fresh.propose(check_id)


def test_different_total_from_erpnext_is_reported(service, fake, propose, approve, monkeypatch):
    pid = propose()
    approve(pid)
    real = service.erp.create_draft
    monkeypatch.setattr(service.erp, "create_draft", lambda d: real(d) | {"grand_total": 5})
    with pytest.raises(Refused, match="differs from what was approved"):
        service.save(pid)


def test_erpnext_down(service, propose, approve, monkeypatch, fake):
    import httpx

    pid = propose()
    approve(pid)

    def down(_):
        raise httpx.ConnectError("no")

    monkeypatch.setattr(fake, "handle_request", down)
    with pytest.raises(ErpError, match="did not answer"):
        service.save(pid)


@pytest.mark.parametrize(
    "name",
    [
        "../secret.pdf",
        "..\\secret.pdf",
        "C:\\x.pdf",
        "/etc/x.pdf",
        ".env",
        "missing.pdf",
        "",
        "a\x00.pdf",
    ],
)
def test_only_files_in_the_invoice_folder(service, name):
    (service.invoice_dir.parent / "secret.pdf").write_bytes(b"%PDF")
    with pytest.raises(Refused, match="no such invoice"):
        service.read(name)


def test_log_covers_every_step_and_shows_tampering(service, propose, approve):
    service.list_new()
    service.read("invoice-01.pdf")
    pid = propose()
    approve(pid)
    service.save(pid)
    rows = service.store.all("SELECT * FROM log ORDER BY seq")
    assert [r["action"] for r in rows] == ["listed", "read", "checked", "proposed", "saved_draft"]
    assert json.loads(rows[-1]["detail"])["approved_by"] == "tester"
    assert service.store.broken_log_row() is None
    import sqlite3

    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        service.store.run("DELETE FROM log")
    service.store.run("DROP TRIGGER log_no_update")
    service.store.run("UPDATE log SET actor = 'someone else' WHERE seq = 3")
    assert service.store.broken_log_row() == 3


def test_approve_command_needs_a_real_terminal(monkeypatch, tmp_path):
    monkeypatch.setenv("STATE_DIR", str(tmp_path))
    monkeypatch.setattr("sys.argv", ["invoice-approve", "approve", "P-1"])
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    with pytest.raises(SystemExit, match="Run this yourself"):
        cli.main()


def test_approve_command_shows_the_entry_and_signs(service, state, propose, monkeypatch, capsys):
    from .conftest import PASSPHRASE

    pid = propose()
    monkeypatch.setattr(cli, "state_dir", lambda: state)
    monkeypatch.setattr("getpass.getpass", lambda _: "")
    cli.cmd_approve(service.store, pid)
    with pytest.raises(Refused, match="not approved"):
        service.save(pid)
    monkeypatch.setattr("getpass.getpass", lambda _: PASSPHRASE)
    cli.cmd_approve(service.store, pid)
    out = capsys.readouterr().out
    assert "1210.00 USD" in out and "Bluefern Paper Demo" in out
    assert service.save(pid)[1] is True


def test_screen_codes_are_removed():
    assert cli.clean("a\x1b[2Jb\u202e") == "a?[2Jb?"


def test_keys_are_not_replaced_and_need_a_long_passphrase(state, tmp_path):
    with pytest.raises(approval.ApprovalError, match="already exists"):
        approval.create_keys(state, "a long enough passphrase")
    with pytest.raises(approval.ApprovalError, match="at least"):
        approval.create_keys(tmp_path, "short")
