"""Put the process's logging back the way a test found it.

`build_serve_config` hands uvicorn a logging setup, and uvicorn applies it as soon as
the config is built: a handler on the `verilore` logger, at INFO, writing to whatever
`sys.stderr` is at that moment. In a test that is pytest's capture, which is closed
when the test ends. The next test on that worker that synced a document then printed
"--- Logging error --- ... I/O operation on closed file" into the output it was about
to read as JSON. Which test that was depended on how the files were shared out, so CI
was green on every pull request and red on `main`.

Migrations run in-process and a library imported for the first time do the same, so
this covers every logger instead of one test's four.
"""

from __future__ import annotations

import logging
from contextlib import contextmanager


def _loggers() -> dict[str, logging.Logger]:
    known = logging.Logger.manager.loggerDict.items()
    found = {name: logger for name, logger in known if isinstance(logger, logging.Logger)}
    return {"": logging.getLogger(), **found}


def _belongs_to_pytest(handler: logging.Handler) -> bool:
    # pytest swaps its own handlers on the root logger between a test's phases.
    return type(handler).__module__.startswith("_pytest.")


@contextmanager
def logging_as_it_was():
    """Restore every logger's handlers, level, propagation and `disabled` flag."""
    before = {
        name: (logger.handlers[:], logger.level, logger.propagate, logger.disabled)
        for name, logger in _loggers().items()
    }
    try:
        yield
    finally:
        untouched = ([], logging.NOTSET, True, False)
        for name, logger in _loggers().items():
            handlers, level, propagate, disabled = before.get(name, untouched)
            for handler in logger.handlers[:]:
                if handler not in handlers and not _belongs_to_pytest(handler):
                    logger.removeHandler(handler)
            for handler in handlers:
                if handler not in logger.handlers and not _belongs_to_pytest(handler):
                    logger.addHandler(handler)
            logger.propagate, logger.disabled = propagate, disabled
            if logger.level != level:
                logger.setLevel(level)
