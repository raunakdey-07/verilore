"""What one test changes must not reach the next one on the same worker."""

from __future__ import annotations

import io
import logging
import os

import pytest
from clean_build import ROOT, build_wheel
from logging_guard import logging_as_it_was


def test_a_server_config_does_not_leave_its_handlers_behind():
    from verilore.cli.main import build_serve_config

    names = ("verilore", "uvicorn", "uvicorn.error", "uvicorn.access")

    def state():
        return [
            (logger.handlers[:], logger.level, logger.propagate)
            for logger in map(logging.getLogger, names)
        ]

    before = state()
    with logging_as_it_was():
        build_serve_config(host="127.0.0.1", port=8000)
        assert logging.getLogger("verilore").handlers, "uvicorn applies its logging at once"
    assert state() == before


def test_a_handler_a_test_added_removed_or_silenced_is_put_back():
    known = logging.getLogger("verilore.tests.known")
    kept = logging.NullHandler()
    known.addHandler(kept)
    with logging_as_it_was():
        known.removeHandler(kept)
        known.disabled = True  # what a migration run in-process does to other loggers
        new = logging.getLogger("verilore.tests.first_seen_here")
        new.addHandler(logging.StreamHandler(io.StringIO()))
        new.setLevel(logging.DEBUG)
    assert known.handlers == [kept] and not known.disabled
    assert new.handlers == [] and new.level == logging.NOTSET
    known.removeHandler(kept)


def test_pytests_own_capture_still_works_afterwards(caplog):
    with logging_as_it_was():
        pass
    logging.getLogger("verilore.tests.capture").warning("still captured")
    assert [record.message for record in caplog.records] == ["still captured"]


def test_a_wheel_is_built_without_touching_the_checkout(tmp_path):
    """Several workers read this checkout, its version included, while one builds."""

    def written():
        made = [ROOT / "build", *ROOT.glob("*.egg-info/*")]
        return {path: path.stat().st_mtime_ns for path in made if path.exists()}

    before = written()
    assert build_wheel(tmp_path).name.startswith("verilore-")
    assert written() == before


@pytest.mark.parametrize("turn", ["first", "second"])
def test_a_setting_made_in_one_test_is_gone_in_the_next(turn):
    assert "VERILORE_MADE_BY_A_TEST" not in os.environ, turn
    os.environ["VERILORE_MADE_BY_A_TEST"] = "1"


def test_the_failing_route_is_gone_when_its_test_ends():
    from test_error_and_log_hygiene import _mount_failing_route
    from verilore.api.main import app

    before = list(app.router.routes)
    remove = _mount_failing_route(app, RuntimeError("mounted for a test"))
    assert len(app.router.routes) == len(before) + 1
    remove()
    assert app.router.routes == before
