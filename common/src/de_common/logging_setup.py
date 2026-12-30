"""Logging configuration: every line carries the run ID.

Why a run ID: several executions write into the same log file or aggregator.
The run ID is how you grep one run's story out of the pile. In a distributed
system this is the same idea as a correlation ID.
"""

import logging
import sys
import uuid


class RunIdFilter(logging.Filter):
    """Inject run_id onto every LogRecord.

    run_id is not a standard LogRecord attribute, so '%(run_id)s' in the format
    string would raise KeyError without this. A Filter is the lightest hook that
    can mutate a record: it is called for every record, and returning True lets
    the record through unchanged apart from the attribute we added.
    """

    def __init__(self, run_id: str) -> None:
        super().__init__()
        self.run_id = run_id

    def filter(self, record: logging.LogRecord) -> bool:
        record.run_id = self.run_id
        return True


def new_run_id() -> str:
    """Short, unique-enough id for one execution."""
    return uuid.uuid4().hex[:8]


def setup_logging(run_id: str, level: str = "INFO") -> None:
    """Configure the root logger. Call exactly once, early.

    basicConfig is a no-op if the root logger already has handlers, so calling
    it twice silently does nothing the second time — a classic source of
    "why is my log format being ignored".
    """
    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(RunIdFilter(run_id))

    logging.basicConfig(
        level=level.upper(),
        format="%(asctime)s %(levelname)-8s [run=%(run_id)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=[handler],
        force=True,  # replace any handlers a library installed before us
    )
