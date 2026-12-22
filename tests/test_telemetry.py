"""Tracing costs nothing until something records it."""

from __future__ import annotations

from contextlib import contextmanager

import pytest

from verilore.api.services import telemetry


class Span:
    def __init__(self, recording: bool):
        self.recording = recording
        self.attributes: dict = {}
        self.exceptions: list = []

    def is_recording(self) -> bool:
        return self.recording

    def set_attribute(self, key, value) -> None:
        self.attributes[key] = value

    def record_exception(self, exc) -> None:
        self.exceptions.append(exc)

    def set_status(self, *_) -> None:
        pass


@pytest.fixture
def tracing(monkeypatch):
    """Start spans on a tracer that records, or on one that does not."""

    def start(recording: bool) -> Span:
        span = Span(recording)

        class Tracer:
            @contextmanager
            def start_as_current_span(self, _operation):
                yield span

        monkeypatch.setattr(telemetry, "_tracer", Tracer)
        return span

    return start


def test_a_span_nobody_records_is_none_so_callers_skip_the_work(tracing):
    span = tracing(recording=False)
    with telemetry.span("memory.recall", corpus="docs") as active:
        assert active is None
    assert span.attributes == {}


def test_a_recorded_span_takes_attributes(tracing):
    span = tracing(recording=True)
    with telemetry.span("memory.recall", corpus="docs") as active:
        active.set_attribute("result.claims", 1)
    assert span.attributes == {"corpus": "docs", "result.claims": 1}


def test_a_failure_reaches_the_caller_and_the_span(tracing):
    span = tracing(recording=True)
    with pytest.raises(ValueError, match="broken"):
        with telemetry.span("memory.recall"):
            raise ValueError("broken")
    assert [str(exc) for exc in span.exceptions] == ["broken"]


def test_the_opentelemetry_api_without_a_tracer_records_nothing():
    pytest.importorskip("opentelemetry.trace")
    with telemetry.span("memory.recall") as active:
        assert active is None
