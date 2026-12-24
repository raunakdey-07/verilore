"""A line keeps the name of the plan or product its section is about."""

from __future__ import annotations

from verilore.brief import render_brief


def _brief(sections, task, **options):
    memories, evidence = [], []
    for heading, lines in sections.items():
        for line in lines:
            at = str(len(memories))
            memories.append({"id": at, "claim": line, "path": "plans.md"})
            evidence.append({"claim_id": at, "heading": heading})
    return render_brief(
        {"corpus": "coffee", "current_memories": memories, "evidence": evidence},
        task=task,
        **options,
    ).text


PLANS = {
    "Plans > Perks": [
        "Perks is £10 cheaper than Max.",
        "Includes one 250 g bag of coffee a month.",
    ],
    "Plans > Max": ["Price: £22 a month.", "Includes two 250 g bags of coffee a month."],
}


def test_a_section_beside_a_named_one_is_named_too():
    text = _brief(PLANS, "Compare the plans")
    assert "- Perks: Includes one 250 g bag of coffee a month." in text
    assert "- Max: Includes two 250 g bags of coffee a month." in text


def test_with_little_room_the_plan_asked_for_comes_first():
    # Seven more lines about each plan, so that not all of them fit.
    plans = {
        heading: lines + [f"Includes a {size} tasting at cafe number {n}." for n in range(2, 9)]
        for (heading, lines), size in zip(PLANS.items(), ("small", "large"))
    }
    text = _brief(plans, "Write the page for the Max plan", max_tokens=150)
    assert text.count("- Max: ") > 3
    assert "- Perks: " not in text


def test_a_topic_beside_a_channel_is_not_a_subject():
    text = _brief(
        {
            "Brand > Instagram": ["Captions stay under 150 characters.", "Post at 9 am."],
            "Brand > Voice": ["Our voice is warm and plain.", "Sentences stay short."],
            "Brand > Legal": ["Never tag a competitor on Instagram."],
        },
        "Write an Instagram caption",
    )
    assert "- Our voice is warm and plain." in text
    assert "Voice:" not in text
