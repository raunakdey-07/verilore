"""The landing page claims nothing the tool does not do (SITE-1).

`site/index.html` drifted behind the product: its code exhibit called
`pack()` beside a step that said "Ask for a brief", its demo answered "What is
the spring headline?" with an abstention `recall` does not print, and it
promised "about a tenth of a second" measured for `pack` in v0.10. A page is
read as a promise, so it is held to the same standard as the docs:

* every terminal output it shows is recorded from the command it names, by
  `scripts/site_record.py`, and re-run here;
* every command and flag it names exists;
* each bar of the results is as long as its number, and each number is in the
  benchmark it comes from;
* the version is the package's, and the tags a search engine and a share card
  read are still there;
* the terminal shows its first run without a click or a script, its tabs work
  from the keyboard, and the faint text is readable (WCAG AA, 4.5:1).
"""

from __future__ import annotations

import html
import json
import re
import shlex
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "site" / "index.html"


def _page() -> str:
    return PAGE.read_text(encoding="utf-8")


def _recorded() -> dict:
    match = re.search(
        r'<script type="application/json" id="recorded">(.*?)</script>', _page(), re.DOTALL
    )
    assert match, 'site/index.html has no <script type="application/json" id="recorded">'
    return json.loads(match.group(1))


def _cli():
    from typer.main import get_command

    from verilore.cli.main import app

    return get_command(app)


def test_the_version_is_the_packages():
    version = re.search(r'^version = "([^"]+)"', (ROOT / "pyproject.toml").read_text(), re.M)
    assert f"Verilore v{version.group(1)} · Apache-2.0" in _page()


@pytest.mark.parametrize(
    "tag",
    [
        '<meta name="google-site-verification"',
        '<link rel="canonical" href="https://verilore.vercel.app/">',
        '<meta property="og:type" content="website">',
        '<meta property="og:url" content="https://verilore.vercel.app/">',
        '<meta property="og:site_name" content="Verilore">',
        '<meta property="og:image" content="https://verilore.vercel.app/og.png">',
        '<meta name="twitter:card" content="summary_large_image">',
        '<link rel="icon" href="/favicon.svg" type="image/svg+xml">',
    ],
)
def test_the_tags_search_engines_and_share_cards_read_are_kept(tag):
    assert tag in _page()


def test_the_share_image_is_the_size_the_page_says():
    data = (ROOT / "site" / "og.png").read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    width, height = (int.from_bytes(data[at : at + 4], "big") for at in (16, 20))
    assert f'<meta property="og:image:width" content="{width}">' in _page()
    assert f'<meta property="og:image:height" content="{height}">' in _page()


def test_the_description_says_what_the_hero_says():
    page = _page()
    lead = re.search(r'<p class="hero-lead">(.*?)</p>', page).group(1)
    assert f'<meta name="description" content="{lead} Open source, on PyPI.">' in page
    assert f'<meta property="og:description" content="{lead}">' in page


def test_the_underlined_words_are_what_check_found():
    """The page underlines words in the check run's draft; each must be one of its findings."""
    found = re.search(r"var MARKS = \{ check: \[(.*?)\] \};", _page())
    assert found, "the page names no MARKS for the check run"
    marks = json.loads("[" + found.group(1).replace("'", '"') + "]")
    run = _recorded()["check"]
    draft = re.search(r"echo '(.*?)' \|", run["cmd"]).group(1)
    findings = [line for line in run["out"].splitlines() if line.startswith("- The draft ")]
    assert len(marks) == len(findings), (marks, findings)
    places = [draft.find(mark) for mark in marks]
    assert -1 not in places and places == sorted(places), (marks, draft)
    for mark, finding in zip(marks, findings):
        assert mark in finding, (mark, finding)


def test_no_api_the_page_names_is_gone():
    page = _page()
    for gone in ("memory.pack(", "pack.current_memories", "about a tenth of a second"):
        assert gone not in page, gone


def _commands(page: str) -> list[list[str]]:
    """Every `verilore ...` command line the page shows, split as a shell would."""
    text = html.unescape(re.sub(r"<[^>]+>", "", page))
    found = []
    for line in re.findall(r"verilore [a-z][^\n'\"]*(?:\"[^\"\n]*\"[^\n'\"]*)*", text):
        line = line.split(" | ")[0].strip().rstrip("',;)")
        try:
            found.append(shlex.split(line))
        except ValueError:
            continue
    commands = [c for c in found if len(c) > 1 and c[0] == "verilore"]
    for run in _recorded().values():
        commands.append(shlex.split(run["cmd"].split(" | ")[-1]))
    return commands


def test_every_command_and_flag_the_page_names_exists():
    cli = _cli()
    commands = _commands(_page())
    assert len(commands) >= 8, commands
    for argv in commands:
        name = argv[1]
        if name.startswith("-") or name in {"command"}:
            continue
        assert name in cli.commands, f"verilore {name} does not exist"
        options = {o for p in cli.commands[name].params for o in getattr(p, "opts", [])}
        for word in argv[2:]:
            if word.startswith("--"):
                assert word in options, f"verilore {name} has no {word}"


def _results(page: str) -> dict[str, dict[str, int]]:
    """The results section as {title: {row: number}}."""
    section = page.split('<section id="results"')[1].split("</section>")[0]
    shown = {}
    for title, rows in re.findall(r"<h3>(.*?)</h3>.*?<ul>(.*?)</ul>", section, re.DOTALL):
        found = re.findall(
            r"<span>(.*?)</span><i[^>]*--v: ([\d.]+)\"></i><b>(\d+)</b>", rows, re.DOTALL
        )
        shown[re.sub(r"<[^>]+>", "", title)] = {name: int(n) for name, _bar, n in found}
        # Each bar is as long as its number says, against one total.
        totals = {round(int(n) / float(bar)) for _name, bar, n in found}
        assert max(totals) - min(totals) <= 2, (title, totals)
    return shown


def test_the_figures_quoted_are_the_measured_ones():
    """`benchmarks/everyday_words/results.json` is what `measure --write` found, and
    `tests/test_everyday_words.py` holds the code to it."""
    found = json.loads((ROOT / "benchmarks" / "everyday_words" / "results.json").read_text())
    status, asked = (
        _results(_page())[title]
        for title in (
            "Outdated or unapproved documents, served as current",
            "Questions that led to the current decision",
        )
    )
    page = re.sub(r"<[^>]+>", "", _page())
    assert (
        f"Of {found['wrong drafts']} drafts with a wrong fact, check calls "
        f"{found['called wrong']} wrong and points {found['listed']} more to the right line."
    ) in page
    # The first scores on the projects nobody had looked at, in both pages.
    latest = list(json.loads((ROOT / "benchmarks/stated_status/results.json").read_text()).values())
    assert list(status.values())[:2] == [
        latest[-1][f"{way}: served wrongly"] for way in ("frontmatter filter", "longer word search")
    ]
    told = " ".join((ROOT / "benchmarks/stated_status/README.md").read_text().split())
    assert f"**{status['Verilore']} of {latest[-1]['not in force']}**" in told
    told = " ".join((ROOT / "benchmarks/replaced_decisions/README.md").read_text().split())
    assert "a plain search does as well. A language model also answered as well from" in page
    assert "`script` and Verilore have 38 of 43 each, and `files` 39" in told
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    readme = re.sub(r"\s+", " ", readme)
    for row, total in ((status, 303), (asked, 172)):
        one, two, three = row.values()
        assert f"| {one} of {total} | {two} | **{three}** |" in readme
    for said in (
        f"Both show the right line for {found['line shown']} of {found['questions']}",
        f"Of {found['wrong drafts']} drafts with one fact wrong, it calls "
        f"{found['called wrong']} wrong, shows {found['listed']} beside the line to compare, "
        f"and passes {found['silent']} in silence. It calls "
        f"{found['right drafts called wrong']} of {found['wrong drafts']} correct ones wrong.",
    ):
        assert said in readme, said


def test_the_agents_session_is_what_the_hook_says():
    """The page and the README show what the hook printed."""
    runs = _recorded()
    assert "no longer hold" in runs["hook-prompt"]["out"]
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for line in runs["hook-prompt"]["out"].splitlines():
        assert line in readme, line


def test_the_search_comparison_is_the_kits_own_lines():
    """`grep "ask for a refund"` finds these four lines; only the approved one is served."""
    kit = ROOT / "examples" / "handbook"
    found = {}
    for path in kit.rglob("*.md"):
        for line in path.read_text().splitlines():
            if "ask for a refund" in line:
                found[line[2:]] = path.relative_to(kit).as_posix()
    search, own = re.search(r'<dl class="found">(.*?)</dl>', _page(), re.S)[1].split('"own"')
    assert len(found) == 4
    for line, path in found.items():
        days = re.search(r"\d+ days", line)[0]
        held = ' class="held"' if path != "policies/refunds.md" else ""
        assert f"<dd{held}><b>{days}</b><span>{path}</span>" in search, (line, path)
        assert (f"<b>{days}</b>" in own) == (not held)


def test_the_terminal_is_open_and_its_tabs_are_tabs():
    """The run is in the page before any script, and every tab has a run and a line on it."""
    page = _page()
    first = html.unescape(re.search(r'<pre class="run" id="run-out">(.*?)</pre>', page, re.S)[1])
    assert first.startswith("$ ") and "The draft says $25" in first
    tabs = re.findall(r'role="tab" id="tab-([a-z-]+)" data-run="([a-z-]+)" aria-sel', page)
    shown = set(re.findall(r'data-run="([a-z-]+)">', page))
    assert [a for a, _b in tabs] == [b for _a, b in tabs]
    assert {key for _id, key in tabs} | shown == set(_recorded())
    does = re.search(r"var DOES = \{(.*?)\};", page, re.DOTALL).group(1)
    assert all(re.search(rf"'?{key}'?: ", does) for _id, key in tabs)
    for key in ("ArrowRight", "ArrowLeft", "Home", "End"):
        assert key in page


def test_copy_works_where_the_clipboard_api_is_refused():
    assert "document.execCommand('copy')" in _page()


def _luminance(colour: str) -> float:
    def channel(value: int) -> float:
        c = value / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (int(colour[i : i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def test_faint_text_is_readable():
    tokens = dict(re.findall(r"--([a-z]+): (#[0-9A-Fa-f]{6});", _page()))
    for text in ("dim", "faint", "muted"):
        for ground in ("bg", "panel"):
            high, low = sorted((_luminance(tokens[text]), _luminance(tokens[ground])), reverse=True)
            ratio = (high + 0.05) / (low + 0.05)
            assert ratio >= 4.5, f"--{text} on --{ground} is {ratio:.2f}:1"


def _site_record():
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import site_record
    finally:
        sys.path.remove(str(ROOT / "scripts"))
    return site_record


def _with_the_model(runs: dict) -> dict:
    """The live runs, or a skip where the model is missing and the run said so offline."""
    import offline_model

    from verilore.api.services.embedder import MODEL_UNAVAILABLE, RUNTIME_MISSING

    without = [
        k for k, r in runs.items() if MODEL_UNAVAILABLE in r["out"] or RUNTIME_MISSING in r["out"]
    ]
    if without and offline_model.enabled():
        pytest.skip(offline_model.REASON)
    assert not without, f"the page is recorded with the model, and {without} ran without it"
    return runs


def test_every_terminal_output_is_what_the_command_prints():
    """Re-runs every command the page shows, on a new corpus, with the model."""
    site_record = _site_record()
    margins: dict = {}
    live = _with_the_model(site_record.record(margins))
    problems = site_record.differences(site_record.shown(), live)
    assert not problems, "\n\n".join(problems)
    # A recall the page shows answering won clearly, so a model update cannot
    # swap it for the runner-up. The abstention it shows is an abstention.
    # The margin itself is missing on some databases (#38), and that is not
    # a near-tie: a near-tie is `ambiguous`, which fails here.
    for key, (status, margin) in margins.items():
        assert status in ("confident", "abstained"), (key, status, margin)
        if status == "confident" and margin is not None:
            assert margin > site_record.CLEAR_MARGIN, (key, margin)


def test_a_difference_says_how_to_record_the_page_again():
    site_record = _site_record()
    shown = site_record.shown()
    changed = {key: dict(run) for key, run in shown.items()}
    changed["brief"]["out"] += "\nsomething new"
    problems = site_record.differences(shown, changed)
    assert problems[-1].endswith(site_record.RERECORD)
    assert "python scripts/site_record.py" in problems[-1]


def test_a_hosts_runtime_notes_are_not_the_commands_output():
    """ONNX Runtime prints a device warning on Hyper-V hosts (GitHub's runners, WSL)."""
    site_record = _site_record()
    note = (
        "\x1b[0;93m2026-11-21 09:56:38.424775748 [W:onnxruntime:Default, device_discovery.cc:95 "
        'GetPciBusId] Skipping pci_bus_id for PCI path at "/sys/devices/x" because filename "x" '
        "did not match expected pattern\x1b[m"
    )
    error = "2026-11-21 09:56:38.4 [E:onnxruntime:Default, inference_session.cc:1 Load] failed"
    out = f"[OK] sync: +7\n{note}\n  1 file(s) declare no status\n{error}"
    assert site_record.clean(out) == f"[OK] sync: +7\n  1 file(s) declare no status\n{error}"
