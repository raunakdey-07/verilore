"""`verilore hook`: a coding agent is told what is in force without asking, and is told
again when a line it was given stops holding.

Run as a client runs it: one command per event, the event on stdin, JSON on stdout.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid

import pytest

from verilore import Verilore
from verilore.catch_up import WITHDRAWN, catch_up

POLICY = """---
status: approved
---
# Refunds
- Refunds are accepted within 30 days of delivery.
- Every refund needs the order number.
- Always write amounts in rupees.
"""


class Agent:
    """One session of a client that runs hooks."""

    def __init__(self, corpus, folder, state, **env):
        self.corpus, self.folder, self.session = corpus, folder, uuid.uuid4().hex
        self.env = {
            **os.environ,
            "VERILORE_LEXICAL": "1",
            "VERILORE_RUNTIME": "0",
            "XDG_STATE_HOME": str(state),
            "XDG_RUNTIME_DIR": str(state),
            "HOME": str(state),
            **env,
        }

    def event(self, name, *options, **fields):
        event = {"session_id": self.session, "cwd": "/", "hook_event_name": name, **fields}
        ran = subprocess.run(
            [sys.executable, "-m", "verilore.cli.main", "hook", "--corpus", self.corpus, *options],
            input=json.dumps(event),
            capture_output=True,
            text=True,
            env=self.env,
            timeout=60,
        )
        assert ran.returncode == 0, ran.stderr
        if not ran.stdout:
            return ""
        said = json.loads(ran.stdout)
        if "systemMessage" in said:
            return said["systemMessage"]
        assert said["hookSpecificOutput"]["hookEventName"] == name
        return said["hookSpecificOutput"]["additionalContext"]

    def write(self, name, text):
        (self.folder / name).write_text(text)
        client = Verilore(self.corpus, runtime=False)
        assert client.sync(str(self.folder), delete_removed=True).failed == 0


@pytest.fixture
def agent(tmp_path, monkeypatch):
    monkeypatch.setenv("VERILORE_LEXICAL", "1")
    folder, state = tmp_path / "handbook", tmp_path / "state"
    folder.mkdir(), state.mkdir()
    made = Agent(f"hook-{uuid.uuid4().hex[:12]}", folder, state)
    made.write("refunds.md", POLICY)
    return made


def test_a_session_is_told_once_and_told_again_when_it_changes(agent):
    start = agent.event("SessionStart", source="startup")
    assert "- Refunds are accepted within 30 days of delivery." in start
    prompt = {"prompt": "Write the refund FAQ"}
    assert agent.event("UserPromptSubmit", **prompt) == ""

    agent.write("refunds.md", POLICY.replace("30 days", "14 days"))
    told = agent.event("UserPromptSubmit", **prompt)
    assert "no longer in force:\n- Refunds are accepted within 30 days of delivery." in told
    assert "Now: Refunds are accepted within 14 days of delivery. [refunds.md]" in told
    assert "order number" not in told
    assert agent.event("UserPromptSubmit", **prompt) == ""


def test_a_line_that_was_taken_back_is_named_without_a_replacement(agent):
    agent.event("SessionStart", source="startup")
    agent.write("refunds.md", POLICY.replace("- Every refund needs the order number.\n", ""))
    told = agent.event("UserPromptSubmit", prompt="hello")
    assert told.endswith("- Every refund needs the order number.") and "Now:" not in told


def test_a_prompt_brings_new_lines_about_it_and_no_others(agent):
    agent.event("SessionStart", source="startup")
    agent.write("ship.md", "---\nstatus: approved\n---\n- Parcels ship from Pune.\n- Tea is hot.\n")
    told = agent.event("UserPromptSubmit", prompt="Where do parcels ship from?")
    assert "Parcels ship from Pune." in told and "Tea" not in told and "Refunds" not in told


@pytest.mark.parametrize("source, all_again", [("resume", False), ("compact", True)])
def test_a_resumed_session_gets_what_changed_and_a_compacted_one_everything(
    agent, source, all_again
):
    agent.event("SessionStart", source="startup")
    agent.write("refunds.md", POLICY.replace("30 days", "14 days"))
    told = agent.event("SessionStart", source=source)
    assert "within 14 days" in told
    assert ("rupees" in told) is all_again and ("30 days" in told) is not all_again


def test_two_sessions_do_not_share_what_they_were_told(agent):
    agent.event("SessionStart", source="startup")
    agent.session = "another"
    assert "30 days" in agent.event("UserPromptSubmit", prompt="What is the refund window?")


def test_a_draft_that_differs_is_reported_and_the_policy_itself_is_not(agent):
    wrong = "Refunds are accepted within 45 days of delivery."
    told = agent.event("PostToolUse", tool_input={"file_path": "/w/faq.md", "content": wrong})
    assert told.startswith("faq.md differs from approved memory.") and "30 days" in told
    edit = {"file_path": "/w/faq.md", "old_string": "x", "new_string": wrong}
    assert "30 days" in agent.event("PostToolUse", tool_input=edit)
    for path in ("/w/handbook/refunds.md", "/w/faq.py"):
        given = {"file_path": path, "content": wrong}
        assert agent.event("PostToolUse", tool_input=given) == "", path
    right = {"file_path": "/w/faq.md", "content": wrong.replace("45", "30")}
    assert agent.event("PostToolUse", tool_input=right) == ""


def test_a_value_it_cannot_place_is_given_with_the_line_to_read_it_against(agent):
    """The agent knows whether its 60 days are about refunds. It needs the line to see it."""
    text = "Our refund window is 60 days."
    told = agent.event("PostToolUse", tool_input={"file_path": "/x/faq.md", "content": text})
    assert "differs from approved memory" not in told
    assert "60 days" in told and "Approved: Refunds are accepted within 30 days" in told
    assert "leave it if they are not" in told
    same = agent.event(
        "PostToolUse", tool_input={"file_path": "/x/faq.md", "content": text.replace("60", "30")}
    )
    assert same == ""


def test_a_patch_as_codex_sends_it(agent):
    patch = (
        "*** Begin Patch\n"
        "*** Update File: site/faq.md\n@@\n-Refunds: see below.\n"
        "+Refunds are accepted within 45 days of delivery.\n Thank you.\n"
        "*** Add File: src/refund.py\n+DAYS = 60  # Refunds are accepted within 60 days\n"
        "*** Add File: notes.md\n+Refunds are accepted within 30 days of delivery.\n"
        "*** Delete File: old.md\n"
        "*** End Patch"
    )
    told = agent.event("PostToolUse", tool_name="apply_patch", tool_input={"command": patch})
    assert "faq.md differs from approved memory." in told and "Replace 45 days with 30" in told
    assert "refund.py" not in told and "notes.md" not in told
    # A shell command is not a file.
    assert agent.event("PostToolUse", tool_input={"command": "echo '+45 days' > faq.md"}) == ""


def test_sync_reads_the_folder_first_and_leaves_an_empty_one_alone(agent, tmp_path):
    sync = ("--sync", str(agent.folder))
    (agent.folder / "refunds.md").write_text(POLICY.replace("30 days", "7 days"))
    assert "within 7 days" in agent.event("SessionStart", *sync, source="startup")
    (agent.folder / "refunds.md").unlink()
    assert "within 7 days" in agent.event("SessionStart", *sync, source="startup")


def test_nothing_that_goes_wrong_stops_the_agent(agent):
    agent.env["DATABASE_URL"] = "postgresql://nobody:x@127.0.0.1:1/none"
    said = agent.event("SessionStart", source="startup")
    assert "The agent works without it." in said
    assert agent.event("UserPromptSubmit", prompt="refunds") == ""
    assert agent.event("SomethingNew") == ""


def test_the_settings_are_the_three_events_with_the_same_command():
    from verilore.cli.hook import settings

    made = json.loads(settings("team docs", ["policies/"], "docs"))["hooks"]
    assert set(made) == {"SessionStart", "UserPromptSubmit", "PostToolUse"}
    commands = {hook["command"] for one in made.values() for hook in one[0]["hooks"]}
    assert commands == {"verilore hook --corpus 'team docs' --path-prefix policies/ --sync docs"}


def _current(*lines):
    return {
        "corpus": "c",
        "current_memories": [
            {"id": f"{at:064d}", "claim": line, "path": "a.md"} for at, line in enumerate(lines)
        ],
    }


def test_a_rewritten_handbook_is_withdrawn_in_parts_and_nothing_is_lost():
    known = [f"Room {at} is on floor {at}." for at in range(50)]
    seen, rounds = [], 0
    while known:
        found = catch_up(_current("Parking is free."), known=known, task="Which floor is room 41?")
        assert len(found.gone) <= WITHDRAWN
        if not rounds:
            assert (
                "Room 41 is on floor 41." in found.gone and "30 more no longer hold" in found.text
            )
        seen += found.gone
        known = [line for line in known if line not in found.gone]
        rounds += 1
    assert rounds == 3 and len(set(seen)) == 50


def test_what_the_archive_recorded_as_the_replacement_is_named():
    was, now = "Refunds are paid by card.", "Money goes back by bank transfer."
    current = {**_current(now), "replaced": [{"was": was, "now_id": f"{0:064d}"}]}
    found = catch_up(current, known=[was], task="hello")
    assert found.text.endswith(f"- {was}\n  Now: {now} [a.md]") and found.lines == (now,)


def test_more_than_fits_gives_a_start_the_general_rules_and_says_so():
    facts = [f"Shelf {at} holds {at} boxes of tea from the garden." for at in range(400)]
    found = catch_up(_current("Never promise a delivery date.", *facts), max_tokens=500)
    assert "Never promise a delivery date." in found.text and "Shelf" not in found.text
    assert "400 more approved lines are not shown." in found.text
