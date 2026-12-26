import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile


def data_paths() -> tuple[Path, Path]:
    directory = Path.home() / ".devcord"
    directory.mkdir(mode=0o700, exist_ok=True)
    if os.environ.get("DEBUG") == "True":
        return directory / "test.db", directory / "test_config.json"
    return directory / "data.db", directory / "config.json"


def read_legacy(path: Path) -> dict:
    if not path.exists():
        return {}
    config = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(config, dict):
        raise ValueError(f"Invalid configuration in {path}")
    return config


def retire_legacy(path: Path, config: dict) -> None:
    # Selection now lives in SQLite. Keep unrelated preferences intact.
    retired = {"session_data", "jira", "current_table", "version"}
    if retired.isdisjoint(config):
        return
    remaining = {k: v for k, v in config.items() if k not in retired}
    with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as f:
        json.dump(remaining, f, indent=2)
    os.replace(f.name, path)
