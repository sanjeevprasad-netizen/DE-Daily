"""YAML config loading shared by every pipeline.

Two rules:
  * Config files hold paths, rules and *references* to secrets, never secrets.
    A value written as ``${VAR}`` or ``${VAR:-default}`` is replaced from the
    environment when the file is loaded.
  * Failures name the file and the problem, not a bare traceback.
"""

import os
import re
from pathlib import Path

import yaml


class ConfigError(Exception):
    """Raised when a config file is missing, malformed or incomplete."""


_ENV_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")


def require_env(name: str) -> str:
    """Return a required environment variable or raise ConfigError (never log the value)."""
    value = os.environ.get(name)
    if not value:
        raise ConfigError(f"required environment variable {name} is not set")
    return value


def _interpolate(node):
    if isinstance(node, str):
        def repl(m: re.Match) -> str:
            name, default = m.group(1), m.group(2)
            if name in os.environ:
                return os.environ[name]
            if default is not None:
                return default
            raise ConfigError(f"config references ${{{name}}} but it is not set")
        return _ENV_RE.sub(repl, node)
    if isinstance(node, dict):
        return {k: _interpolate(v) for k, v in node.items()}
    if isinstance(node, list):
        return [_interpolate(v) for v in node]
    return node


def load_yaml(path: str | Path) -> dict:
    """safe_load a YAML mapping and expand ${ENV} references."""
    path = Path(path)
    if not path.is_file():
        raise ConfigError(
            f"config file not found: {path} (resolved to {path.resolve()}). "
            "Run from the project root, or pass --config."
        )
    try:
        with path.open("r", encoding="utf-8") as fh:
            cfg = yaml.safe_load(fh)  # safe_load: yaml.load can execute code
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path} is not valid YAML: {exc}") from exc
    if not isinstance(cfg, dict):
        raise ConfigError(f"{path} must contain a mapping at the top level")
    return _interpolate(cfg)


def load_dotenv(path: str | Path = ".env") -> bool:
    """Minimal .env reader: KEY=VALUE lines into os.environ (existing env wins).

    Returns False if there is no file. The .env file is never committed.
    """
    path = Path(path)
    if not path.is_file():
        return False
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip("'\""))
    return True
