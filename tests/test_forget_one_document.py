"""Erasing one document: every version of it goes, and nothing else does.

The archive keeps what a file used to say, so a password synced by mistake was still in
`history` after the file was corrected. Removing it meant erasing the whole corpus.
"""

from __future__ import annotations

import hashlib
import uuid

import pytest
import sqlalchemy as sa
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from typer.testing import CliRunner

from tenant_harness import (
    _restore_secret_and_disable,
    _rotate_and_enable,
    apply_as_runtime,
    requires_tenant_db,
    runtime_url,
    sync_url,
)
from verilore import Verilore
from verilore.cli.main import app

pytestmark = requires_tenant_db

SECRET = "hunter2-" + "9f3c"
APPROVED = "---\nstatus: approved\n---\n"


def _every_place(needle: str) -> dict[str, int]:
    """How many rows of each table have `needle` anywhere in them."""
    engine = sa.create_engine(sync_url())
    try:
        with engine.connect() as conn:
            tables = [
                row[0]
                for row in conn.execute(
                    text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
                )
            ]
            counts = {
                table: conn.execute(
                    text(f'SELECT count(*) FROM "{table}" t WHERE t::text LIKE :n'),
                    {"n": f"%{needle}%"},
                ).scalar_one()
                for table in tables
            }
    finally:
        engine.dispose()
    return {table: count for table, count in counts.items() if count}


def _rows(corpus: str) -> dict[str, int]:
    engine = sa.create_engine(sync_url())
    try:
        with engine.connect() as conn:
            return {
                table: conn.execute(
                    text(
                        f"SELECT count(*) FROM {table} WHERE corpus_id = "
                        "(SELECT id FROM corpora WHERE name = :n)"
                    ),
                    {"n": corpus},
                ).scalar_one()
                for table in ("memory_documents", "memory_versions", "memory_claims", "documents")
            }
    finally:
        engine.dispose()


def _cli(*args: str):
    return CliRunner().invoke(app, list(args))


@pytest.fixture
def corpus(tmp_path, monkeypatch):
    """A corpus with a secret in one file's first version, corrected in the second."""
    monkeypatch.setenv("VERILORE_LEXICAL", "1")
    monkeypatch.setenv("VERILORE_RUNTIME", "0")
    folder = tmp_path / "docs"
    (folder / "ops").mkdir(parents=True)
    (folder / "ops/deploy.md").write_text(
        APPROVED + f"# Deploy\n- The admin password is {SECRET}.\n- Deploys run at 09:00.\n"
    )
    (folder / "refunds.md").write_text(APPROVED + "# Refunds\n- Refunds are paid within 14 days.\n")
    name = f"forget-{uuid.uuid4().hex[:12]}"
    client = Verilore(name)
    assert client.sync(str(folder)).failed == 0
    (folder / "ops/deploy.md").write_text(APPROVED + "# Deploy\n- Deploys run at 09:00.\n")
    assert client.sync(str(folder)).failed == 0
    yield name, folder, client
    _cli("corpus", "delete", name, "--yes")


def test_a_corrected_secret_is_still_in_the_archive_until_it_is_forgotten(corpus):
    name, folder, client = corpus
    assert SECRET not in client.memory.recall("What is the admin password?").model_dump_json()
    assert "memory_versions" in _every_place(SECRET)
    before = _rows(name)

    result = _cli("corpus", "forget", name, "ops/deploy.md", "--yes")
    assert result.exit_code == 0, result.output
    assert f"erased 'ops/deploy.md' from corpus '{name}': 2 versions, 3 lines" in result.output
    assert "backups" in result.output and SECRET not in result.output

    assert _every_place(SECRET) == {}
    after = _rows(name)
    assert after == {
        "memory_documents": before["memory_documents"] - 1,
        "memory_versions": before["memory_versions"] - 2,
        "memory_claims": before["memory_claims"] - 3,
        "documents": before["documents"] - 1,
    }
    lines = [claim.claim for claim in client.memory.current().current_memories]
    assert lines == ["Refunds are paid within 14 days."]

    # The corrected file is read afresh; the one that did not change is left alone.
    again = client.sync(str(folder))
    assert (again.added, again.unchanged, again.failed) == (1, 1, 0)
    assert _every_place(SECRET) == {}


def test_a_line_that_replaced_one_of_its_lines_stays(corpus):
    name, _folder, client = corpus
    old = next(c for c in client.memory.current().current_memories if "Deploys" in c.claim)
    client.memory.remember("Deploys run at 11:00.", supersedes_claim_id=old.id)
    result = _cli("corpus", "forget", name, "ops/deploy.md", "--yes")
    assert result.exit_code == 0, result.output
    held = {c.claim: c for c in client.memory.current().current_memories}
    assert set(held) == {"Deploys run at 11:00.", "Refunds are paid within 14 days."}
    assert held["Deploys run at 11:00."].supersedes_id is None


def test_a_process_that_keeps_the_archive_in_memory_notices(corpus, monkeypatch):
    from verilore.api.services import read_cache

    name, _folder, client = corpus
    monkeypatch.setenv("VERILORE_READ_CACHE", "1")
    read_cache.clear()
    try:
        assert len(client.memory.current().current_memories) == 2
        assert _cli("corpus", "forget", name, "ops/deploy.md", "--yes").exit_code == 0
        assert len(client.memory.current().current_memories) == 1
    finally:
        read_cache.clear()


def test_it_asks_first_and_names_the_nearest_path(corpus):
    name, _folder, _client = corpus
    before = _rows(name)
    asked = _cli("corpus", "forget", name, "ops/deploy.md")
    assert asked.exit_code == 1 and "--yes" in asked.output
    wrong = _cli("corpus", "forget", name, "deploy.md", "--yes")
    assert wrong.exit_code == 1 and "did you mean ops/deploy.md" in wrong.output
    assert _cli("corpus", "forget", "no-such-corpus", "a.md", "--yes").exit_code == 1
    assert _rows(name) == before


def test_nothing_else_may_edit_a_line(corpus):
    """The link is cleared inside the function; what a line says is never rewritten."""
    engine = sa.create_engine(sync_url())
    try:
        for value in ("", "on"):
            with pytest.raises(IntegrityError, match="append-only"), engine.begin() as conn:
                conn.execute(
                    text("SELECT set_config('mindpalace.erasure', :v, true)"), {"v": value}
                )
                conn.execute(text("UPDATE memory_claims SET supersedes_id = NULL"))
        with pytest.raises(IntegrityError, match="append-only"), engine.begin() as conn:
            conn.execute(text("SELECT set_config('mindpalace.erasure', 'detach', true)"))
            conn.execute(text("UPDATE memory_versions SET content = content"))
    finally:
        engine.dispose()


async def _as_runtime(statements: list[tuple[str, dict]]):
    engine = apply_as_runtime(runtime_url())
    try:
        async with engine.begin() as conn:
            out = None
            for statement, values in statements:
                out = await conn.execute(text(statement), values)
            return out.scalar()
    finally:
        await engine.dispose()


SCOPE = "SELECT set_config('mindpalace.tenant_scope', :v, true)"


@pytest.mark.parametrize(
    "erase",
    ["SELECT mindpalace_erase_corpus(:c)", "SELECT mindpalace_erase_document(:c, 'refunds.md')"],
)
@pytest.mark.asyncio
async def test_a_scope_without_a_token_erases_nothing_where_tokens_are_enforced(corpus, erase):
    """Reads refused such a scope and erasure did not: an application role that could see
    nothing of another tenant's could delete all of it."""
    name, _folder, _client = corpus
    target = hashlib.sha256(f"corpus:{name}".encode()).hexdigest()
    before = _rows(name)
    _secret, original = _rotate_and_enable(sync_url())
    try:
        for scope in (target, "{*}"):
            with pytest.raises(DBAPIError, match="corpus not found"):
                await _as_runtime([(SCOPE, {"v": scope}), (erase, {"c": target})])
    finally:
        _restore_secret_and_disable(sync_url(), original)
    assert _rows(name) == before


@pytest.mark.asyncio
async def test_the_application_role_cannot_clear_a_link(corpus):
    name, _folder, _client = corpus
    target = hashlib.sha256(f"corpus:{name}".encode()).hexdigest()
    with pytest.raises(DBAPIError, match="append-only"):
        await _as_runtime(
            [
                (SCOPE, {"v": target}),
                ("SELECT set_config('mindpalace.erasure', 'detach', true)", {}),
                ("UPDATE memory_claims SET claim = 'forged'", {}),
            ]
        )
