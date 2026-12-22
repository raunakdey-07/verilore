"""A folder sync retires files that left the folder, and nothing else."""

from __future__ import annotations

import uuid

import pytest

from verilore import Verilore
from verilore.api.services.remember import is_remembered, memory_path


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("VERILORE_LEXICAL", "1")
    monkeypatch.setenv("VERILORE_RUNTIME", "0")
    return Verilore(f"kept-{uuid.uuid4().hex[:8]}")


def _lines(client) -> set[str]:
    return {c.claim for c in client.memory.current().current_memories}


def test_a_sync_keeps_what_was_remembered(client, tmp_path):
    client.memory.remember("The production port is 8443.", key="service.port")
    client.memory.remember("The Diwali code is LIGHT20.")
    (tmp_path / "a.md").write_text("# Brand\n\n- Our voice is warm and plain\n")
    summary = client.sync(str(tmp_path))
    assert summary.deleted == 0
    assert _lines(client) == {
        "The production port is 8443.",
        "The Diwali code is LIGHT20.",
        "Our voice is warm and plain",
    }


def test_a_file_that_left_the_folder_is_still_retired(client, tmp_path):
    (tmp_path / "memory").mkdir()
    (tmp_path / "memory" / "launch-notes.md").write_text("# Launch\n\n- The launch is in Pune\n")
    (tmp_path / "a.md").write_text("# Brand\n\n- Our voice is warm and plain\n")
    client.sync(str(tmp_path))
    (tmp_path / "memory" / "launch-notes.md").unlink()
    assert client.sync(str(tmp_path)).deleted == 1
    assert _lines(client) == {"Our voice is warm and plain"}


def test_a_remembered_path_is_told_from_a_folder_named_memory():
    assert is_remembered(memory_path("service.port"))
    assert is_remembered("campaigns/diwali/" + memory_path("offer"))
    assert not is_remembered("memory/launch-notes.md")
    assert not is_remembered("docs/service-port-0123456789ab.md")
