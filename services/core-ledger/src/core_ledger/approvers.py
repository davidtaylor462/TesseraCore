"""Secret token per person. Identifies who approved; not a cryptographic signature."""
import json
import os
import secrets
from pathlib import Path

NAMES = ("controller", "cfo")
DEFAULT_PATH = Path(
    os.environ.get("TESSERA_APPROVERS_FILE") or Path(__file__).resolve().parents[4] / "data" / "approvers.json"
)


def ensure_approvers(path: Path = DEFAULT_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return
    with os.fdopen(handle, "w") as file:
        json.dump({name: secrets.token_urlsafe(32) for name in NAMES}, file, indent=2)


def load_approvers(path: Path = DEFAULT_PATH) -> dict[str, str]:
    return json.loads(path.read_text())
