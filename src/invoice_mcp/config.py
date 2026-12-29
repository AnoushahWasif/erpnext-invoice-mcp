import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import find_dotenv, load_dotenv


@dataclass(frozen=True)
class Config:
    erp_url: str
    api_key: str
    api_secret: str
    invoice_dir: Path
    state_dir: Path

    def __repr__(self) -> str:  # the default would print the secret
        return f"Config(erp_url={self.erp_url!r})"


def folder(variable: str, default: str) -> Path:
    # Relative to .env, not the current folder: Claude and the person's terminal start elsewhere,
    # and must still share one database.
    load_dotenv()
    env_file = find_dotenv()
    base = Path(env_file).parent if env_file else Path.cwd()
    return (base / os.getenv(variable, default)).resolve()


def state_dir() -> Path:
    return folder("STATE_DIR", "state")


def load_config() -> Config:
    load_dotenv()
    missing = [
        n for n in ("ERPNEXT_URL", "ERPNEXT_API_KEY", "ERPNEXT_API_SECRET") if not os.getenv(n)
    ]
    if missing:
        raise SystemExit(f"Missing in .env: {', '.join(missing)}")
    return Config(
        erp_url=os.environ["ERPNEXT_URL"].rstrip("/"),
        api_key=os.environ["ERPNEXT_API_KEY"],
        api_secret=os.environ["ERPNEXT_API_SECRET"],
        invoice_dir=folder("INVOICE_DIR", "invoices"),
        state_dir=state_dir(),
    )
