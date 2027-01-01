import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

from .errors import CheckError

DEFAULT_VAULT_ITEM = "mybk.hcmut.edu.vn"


@dataclass(frozen=True)
class Config:
    vault_item: str = DEFAULT_VAULT_ITEM
    include_courses: frozenset = frozenset()
    exclude_courses: frozenset = frozenset()


def xdg_dir(variable, default):
    """The XDG spec says relative values must be ignored."""
    value = os.environ.get(variable, "")
    base = Path(value) if os.path.isabs(value) else Path.home() / default
    return base / "lms_checker"


def config_path():
    return xdg_dir("XDG_CONFIG_HOME", ".config") / "config.toml"


def _bad(reason):
    message = f"Bad configuration in {config_path()}: {reason}"
    return CheckError(message, message)


def _course_ids(data, key):
    value = data.get(key, [])
    if not isinstance(value, list):
        raise _bad(f"{key} must be a list of course ids")
    ids = frozenset(str(item) for item in value)
    if not all(item.isascii() and item.isdigit() for item in ids):
        raise _bad(f"{key} must contain only numeric course ids")
    return ids


def load_config():
    try:
        data = tomllib.loads(config_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return Config()
    except (OSError, ValueError) as error:
        raise _bad(f"cannot read it ({type(error).__name__})") from None

    unknown = data.keys() - Config.__dataclass_fields__.keys()
    if unknown:
        raise _bad(f"unknown setting {', '.join(sorted(unknown))}")
    vault_item = data.get("vault_item", DEFAULT_VAULT_ITEM)
    if not isinstance(vault_item, str) or not vault_item.strip():
        raise _bad("vault_item must be a non-empty string")
    return Config(
        vault_item=vault_item,
        include_courses=_course_ids(data, "include_courses"),
        exclude_courses=_course_ids(data, "exclude_courses"),
    )
