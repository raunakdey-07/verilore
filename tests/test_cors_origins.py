"""Which browser origins may call the API: configurable, closed by default."""

from __future__ import annotations

import pytest

from verilore.api.main import cors_origins


def test_unset_is_the_local_frontend_it_always_was(monkeypatch):
    monkeypatch.delenv("VERILORE_CORS_ORIGINS", raising=False)
    assert cors_origins() == ["http://localhost:3000"]


def test_a_list_is_read(monkeypatch):
    monkeypatch.setenv("VERILORE_CORS_ORIGINS", "https://app.example.com/, http://localhost:5173")
    assert cors_origins() == ["https://app.example.com", "http://localhost:5173"]


def test_a_wildcard_is_refused(monkeypatch):
    monkeypatch.setenv("VERILORE_CORS_ORIGINS", "*")
    with pytest.raises(RuntimeError, match="must list origins"):
        cors_origins()
