"""Token handling. The token only ever lives in the environment (or a gitignored .env file)."""
from __future__ import annotations

import os
from pathlib import Path

TOKEN_VAR = "DHAN_ACCESS_TOKEN"
CLIENT_VAR = "DHAN_CLIENT_ID"


def load_dotenv(*paths: Path) -> None:
    """Minimal .env reader: KEY=VALUE lines, '#' comments. Values already in the environment win."""
    for path in paths:
        if not path or not Path(path).is_file():
            continue
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def default_env_paths() -> list[Path]:
    lab_root = Path(__file__).resolve().parents[2]
    # the folder you run from, the lab folder, and the repository root (where the main app's .env lives)
    return [Path.cwd() / ".env", lab_root / ".env", lab_root.parent / ".env"]


def get_credentials() -> tuple[str, str]:
    load_dotenv(*default_env_paths())
    return os.environ.get(TOKEN_VAR, "").strip(), os.environ.get(CLIENT_VAR, "").strip()


class Redactor:
    """Replaces every occurrence of the secret in a string. Used on anything that might be printed."""

    def __init__(self, *secrets: str):
        self.secrets = [s for s in secrets if s and len(s) >= 6]

    def __call__(self, text) -> str:
        text = str(text)
        for s in self.secrets:
            text = text.replace(s, "***")
        return text
