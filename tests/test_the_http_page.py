"""`docs/integration/http.md` shows what the server answers, and every memory route it has."""

from __future__ import annotations

import json
import re
import uuid
from pathlib import Path

from verilore import Verilore
from verilore.check import render_feedback

ROOT = Path(__file__).resolve().parents[1]
PAGE = (ROOT / "docs" / "integration" / "http.md").read_text(encoding="utf-8")


def _routes() -> set[str]:
    from verilore.api.main import app

    return set(app.openapi()["paths"])


def test_every_memory_route_is_on_the_page_and_every_one_on_it_exists():
    there = _routes()
    table = PAGE.split("## Every route")[1].split("## Errors")[0]
    named = set()
    for cell in re.findall(r"^\| (`.*?) \|", table, re.M):
        for route in re.findall(r"`(?:GET |POST )?(/[^`]*)`", cell):
            full = route if route.startswith(("/api/", "/health/")) else f"/api/memory{route}"
            named.add(full)
    assert named <= there, sorted(named - there)
    memory = {route for route in there if route.startswith("/api/memory/")}
    assert memory <= named, sorted(memory - named)
    for route in re.findall(r"localhost:8000(/api/\S+)", PAGE):
        assert route in there, route


def test_the_check_it_shows_is_the_servers_answer():
    corpus = f"http-{uuid.uuid4().hex[:8]}"
    client = Verilore(corpus)
    client.sync(str(ROOT / "examples" / "handbook"))
    asked = json.loads(re.search(r"/check .*?-d '(\{.*?\})'", PAGE, re.S).group(1))
    shown = json.loads(re.search(r"```json\n(\{\n  \"ok\".*?)```", PAGE, re.S).group(1))
    got = client.memory.check(asked["draft"], corpus=corpus)
    assert got.ok is shown["ok"] and render_feedback(got) == shown["feedback"]
    (finding,), (mine,) = got.findings, shown["findings"]
    for field, value in mine.items():
        assert getattr(finding, field) == value, field
