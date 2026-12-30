"""Command-line interface.

The boundary rule: a string that *might* be a date is converted to a real
date object HERE. Business logic downstream never parses user input.
"""

import argparse
from datetime import date, datetime


def parse_iso_date(value: str) -> date:
    """argparse type= converter for --date.

    Raising ArgumentTypeError makes argparse print usage and exit 2 for us,
    instead of a traceback. The error names the expected format.
    """
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"invalid date '{value}' — expected YYYY-MM-DD, e.g. 2026-11-24"
        ) from None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pipeline",
        description="RetailCo daily sales ingestion: CSV + nested JSON -> validated Parquet.",
    )
    parser.add_argument(
        "--date",
        required=True,
        type=parse_iso_date,
        help="business date to process, YYYY-MM-DD (e.g. 2026-11-24)",
    )
    parser.add_argument(
        "--config",
        default="config.yaml",
        help="path to config.yaml (default: %(default)s)",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="logging verbosity (default: %(default)s)",
    )
    return parser


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """argv is a parameter, not read from sys.argv directly, so tests can
    call parse_args(["--date", "2026-11-24"]) without touching global state."""
    return build_parser().parse_args(argv)
