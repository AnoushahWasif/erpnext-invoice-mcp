import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


@dataclass(frozen=True)
class Config:
    erp_url: str
    api_key: str
    api_secret: str
    invoice_dir: Path
    state_dir: Path

    def __repr__(self) -> str:  # the default would print the secret
        return f"Config(erp_url={self.erp_url!r})"


def state_dir() -> Path:
    load_dotenv()
    return Path(os.getenv("STATE_DIR", "state")).resolve()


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
        invoice_dir=Path(os.getenv("INVOICE_DIR", "invoices")).resolve(),
        state_dir=state_dir(),
    )
