"""Load and validate config.yaml.

Fail fast: every problem with the config must surface here, at startup, naming
the exact key — not twenty minutes into a run as a KeyError in the writer.
"""

from pathlib import Path

from de_common.config import ConfigError, load_yaml

# Top-level sections every config must have.
REQUIRED_SECTIONS = ["run", "paths", "sources", "validation", "output"]

# Keys inside paths: that must be present.
REQUIRED_PATHS = ["input_dir", "store_master", "output_clean", "output_rejected"]

# Of those, the ones that must already exist on disk. Output paths are absent on
# purpose: the writer creates them, and demanding they exist would make a fresh
# clone fail for no reason.
MUST_EXIST = ["input_dir", "store_master"]


def load_config(path: str | Path = "config.yaml") -> dict:
    """Read config.yaml (with ${ENV} expansion), validate it, return a dict.

    File reading lives in the shared de_common package (Day 2 uses it too);
    the pipeline-specific structural checks stay here.
    """
    path = Path(path)
    cfg = load_yaml(path)
    _validate(cfg, config_path=path)
    return cfg


def _validate(cfg: dict, config_path: Path) -> None:
    """Structural and filesystem checks.

    Collects every problem and raises once. Reporting the first error only means
    the user fixes one key, re-runs, finds the next, re-runs, and so on.
    """
    problems: list[str] = []

    # --- structure -------------------------------------------------------
    missing_sections = [s for s in REQUIRED_SECTIONS if s not in cfg]
    if missing_sections:
        # Nothing below can be trusted without the sections, so stop here.
        raise ConfigError(
            f"{config_path}: missing required section(s): {', '.join(missing_sections)}"
        )

    paths = cfg["paths"] or {}
    missing_paths = [k for k in REQUIRED_PATHS if k not in paths]
    if missing_paths:
        problems.append(f"paths: missing key(s): {', '.join(missing_paths)}")

    # --- filesystem ------------------------------------------------------
    for key in MUST_EXIST:
        value = paths.get(key)
        if value is None:
            continue  # already reported above
        if not Path(value).exists():
            problems.append(f"paths.{key}: '{value}' does not exist")

    # --- sources ---------------------------------------------------------
    sources = cfg["sources"] or {}
    if not sources:
        problems.append("sources: must define at least one source")
    for name, src in sources.items():
        if not isinstance(src, dict):
            problems.append(f"sources.{name}: must be a mapping")
            continue
        if "pattern" not in src:
            problems.append(f"sources.{name}.pattern: required")
        elif "{date}" not in src["pattern"]:
            problems.append(
                f"sources.{name}.pattern: must contain the '{{date}}' placeholder, "
                f"got '{src['pattern']}'"
            )

    # --- validation rules ------------------------------------------------
    rules = cfg["validation"] or {}

    countries = rules.get("allowed_countries")
    if not isinstance(countries, list) or not countries:
        problems.append("validation.allowed_countries: must be a non-empty list")
    else:
        # The Norway problem: unquoted NO parses as boolean False in YAML 1.1.
        # If that happened, this catches it instead of silently rejecting rows.
        bad = [c for c in countries if not isinstance(c, str)]
        if bad:
            problems.append(
                f"validation.allowed_countries: non-string entries {bad} — "
                "quote every country code in the YAML"
            )

    mandatory = rules.get("mandatory_fields")
    if not isinstance(mandatory, list) or not mandatory:
        problems.append("validation.mandatory_fields: must be a non-empty list")

    # --- numeric knobs ---------------------------------------------------
    # isinstance(True, int) is True in Python, so booleans are excluded explicitly.
    def _positive_int(section: str, key: str, minimum: int = 1) -> None:
        value = cfg[section].get(key)
        if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
            problems.append(
                f"{section}.{key}: must be an integer >= {minimum}, got {value!r}"
            )

    _positive_int("run", "chunk_size")
    _positive_int("validation", "min_quantity")

    # --- output ----------------------------------------------------------
    partition_by = cfg["output"].get("partition_by")
    if not isinstance(partition_by, list) or not partition_by:
        problems.append("output.partition_by: must be a non-empty list")

    if problems:
        bullets = "\n  - ".join(problems)
        raise ConfigError(f"{config_path} is invalid:\n  - {bullets}")


def resolve_source_path(cfg: dict, source: str, date_compact: str) -> Path:
    """Build the input file path for one source on one date.

    date_compact is YYYYMMDD, e.g. "20261124".
    Turns 'sales_orders_{date}.csv' into Path('data/sales_orders_20261124.csv').
    """
    try:
        pattern = cfg["sources"][source]["pattern"]
    except KeyError as exc:
        known = ", ".join(cfg.get("sources", {}))
        raise ConfigError(
            f"unknown source '{source}' (configured sources: {known})"
        ) from exc

    return Path(cfg["paths"]["input_dir"]) / pattern.format(date=date_compact)
