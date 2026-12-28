"""Approvals are signatures. Making one needs the passphrase; checking one doesn't."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization as ser
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from .store import Store, canonical, sha256

VALID_FOR = timedelta(hours=1)
MIN_PASSPHRASE = 12


class ApprovalError(Exception):
    pass


def create_keys(state_dir: Path, passphrase: str) -> None:
    if len(passphrase) < MIN_PASSPHRASE:
        raise ApprovalError(f"the passphrase needs at least {MIN_PASSPHRASE} characters")
    state_dir.mkdir(parents=True, exist_ok=True)
    key = Ed25519PrivateKey.generate()
    private = key.private_bytes(
        ser.Encoding.PEM,
        ser.PrivateFormat.PKCS8,
        ser.BestAvailableEncryption(passphrase.encode()),
    )
    public = key.public_key().public_bytes(ser.Encoding.PEM, ser.PublicFormat.SubjectPublicKeyInfo)
    try:
        with open(state_dir / "approver.key", "xb") as f:  # x: never replace an existing key
            f.write(private)
    except FileExistsError:
        raise ApprovalError("an approval key already exists") from None
    (state_dir / "approver.pub").write_bytes(public)


def approve(
    store: Store,
    state_dir: Path,
    proposal_id: str,
    approver: str,
    passphrase: str,
    body_sha256: str,
    now: datetime | None = None,
) -> None:
    """Sign the entry the person was shown, identified by its hash."""
    proposal = store.one("SELECT body FROM proposals WHERE id = ?", proposal_id)
    if proposal is None or sha256(proposal["body"]) != body_sha256:
        raise ApprovalError("the entry changed while you were reading it")
    try:
        pem = (state_dir / "approver.key").read_bytes()
        key = ser.load_pem_private_key(pem, passphrase.encode())
    except FileNotFoundError:
        raise ApprovalError("no approval key yet, run: invoice-approve setup") from None
    except ValueError:
        raise ApprovalError("wrong passphrase") from None
    now = now or datetime.now(UTC)
    statement = canonical(
        {
            "proposal_id": proposal_id,
            "body_sha256": body_sha256,
            "approver": approver,
            "approved_at": now.isoformat(timespec="seconds"),
            "expires_at": (now + VALID_FOR).isoformat(timespec="seconds"),
        }
    )
    store.run(
        "INSERT OR REPLACE INTO approvals VALUES (?,?,?)",
        proposal_id,
        statement,
        key.sign(statement.encode()),
    )


def verify(
    store: Store, state_dir: Path, proposal_id: str, body: str, now: datetime | None = None
) -> str:
    """Return who approved exactly this entry, or raise."""
    row = store.one("SELECT * FROM approvals WHERE proposal_id = ?", proposal_id)
    if row is None:
        raise ApprovalError("not approved yet")
    try:
        key = ser.load_pem_public_key((state_dir / "approver.pub").read_bytes())
        if not isinstance(key, Ed25519PublicKey):
            raise ValueError
        key.verify(row["signature"], row["statement"].encode())
    except (FileNotFoundError, ValueError, InvalidSignature):
        raise ApprovalError("the approval signature is not valid") from None
    statement = json.loads(row["statement"])
    if statement["proposal_id"] != proposal_id or statement["body_sha256"] != sha256(body):
        raise ApprovalError("the entry is not the one that was approved")
    if (now or datetime.now(UTC)) >= datetime.fromisoformat(statement["expires_at"]):
        raise ApprovalError("the approval has expired, approve it again")
    return statement["approver"]
