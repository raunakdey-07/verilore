"""Word and PowerPoint text is read as a person sees it, not as the file stores it.

Both formats cut a line into runs wherever its formatting changes. A run is a
piece of a line, so "We never say **cheap**" is one line in three runs.
"""

from __future__ import annotations

import zipfile

import pytest

from verilore.api.services.parser import table_cells
from verilore.api.services.source_formats import parse_file

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
P = "http://schemas.openxmlformats.org/presentationml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def _word(tmp_path, body: str) -> list[str]:
    path = tmp_path / "a.docx"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(
            "word/document.xml", f'<w:document xmlns:w="{W}"><w:body>{body}</w:body></w:document>'
        )
    return [line for line in parse_file(path)[1].splitlines()[1:] if line.strip()]


def _deck(tmp_path, slides: dict[int, str], shown: list[int] | None = None) -> list[str]:
    path = tmp_path / "a.pptx"
    with zipfile.ZipFile(path, "w") as z:
        for n, slide in slides.items():
            z.writestr(f"ppt/slides/slide{n}.xml", slide)
        if shown:
            ids = "".join(f'<p:sldId id="{n}" r:id="r{n}"/>' for n in shown)
            rels = "".join(f'<Relationship Id="r{n}" Target="slides/slide{n}.xml"/>' for n in shown)
            z.writestr(
                "ppt/presentation.xml",
                f'<p:presentation xmlns:p="{P}" xmlns:r="{R}"><p:sldIdLst>{ids}</p:sldIdLst>'
                "</p:presentation>",
            )
            z.writestr("ppt/_rels/presentation.xml.rels", f"<Relationships>{rels}</Relationships>")
    return [line for line in parse_file(path)[1].splitlines()[1:] if line.strip()]


def _slide(*shapes: str, show: str = "") -> str:
    return (
        f'<p:sld xmlns:p="{P}" xmlns:a="{A}"{show}><p:cSld><p:spTree>{"".join(shapes)}'
        "</p:spTree></p:cSld></p:sld>"
    )


def _shape(*paragraphs: str, kind: str = "") -> str:
    place = f'<p:nvSpPr><p:nvPr><p:ph type="{kind}"/></p:nvPr></p:nvSpPr>' if kind else ""
    text = "".join(f"<a:p>{p}</a:p>" for p in paragraphs)
    return f"<p:sp>{place}<p:txBody>{text}</p:txBody></p:sp>"


def _run(text: str, properties: str = "") -> str:
    return f"<a:r><a:rPr {properties}/><a:t>{text}</a:t></a:r>"


def _wrun(text: str, properties: str = "") -> str:
    return f'<w:r><w:rPr>{properties}</w:rPr><w:t xml:space="preserve">{text}</w:t></w:r>'


def test_a_slide_line_with_formatting_in_it_is_one_line(tmp_path):
    lines = _deck(
        tmp_path,
        {
            1: _slide(
                _shape(_run("Tone ") + _run("of voice", 'b="1"'), kind="title"),
                _shape(
                    _run("We never say ") + _run("cheap", 'b="1"') + _run(" in any headline"),
                    _run("Refunds are possible within ") + _run("30 days", 'i="1"'),
                ),
            )
        },
    )
    assert lines == [
        "## Slide 1: Tone of voice",
        "- We never say cheap in any headline",
        "- Refunds are possible within 30 days",
    ]


def test_what_a_deck_does_not_show_is_not_read(tmp_path):
    lines = _deck(
        tmp_path,
        {
            1: _slide(
                _shape(_run("Prices"), kind="title"),
                _shape(_run("Team is $20 a month"), _run("Team was $15", 'strike="sngStrike"')),
                _shape(_run("4"), kind="sldNum"),
                _shape(_run("Confidential footer"), kind="ftr"),
            ),
            2: _slide(_shape(_run("Old"), _run("An old hidden rule")), show=' show="0"'),
        },
    )
    assert lines == ["## Slide 1: Prices", "- Team is $20 a month"]


def test_slides_come_in_the_order_the_deck_shows_them(tmp_path):
    slides = {n: _slide(_shape(_run(f"Title {n}"))) for n in (1, 2, 10)}
    assert _deck(tmp_path, slides) == [
        "## Slide 1: Title 1",
        "## Slide 2: Title 2",
        "## Slide 3: Title 10",
    ]
    assert _deck(tmp_path, slides, shown=[10, 1, 2])[0] == "## Slide 1: Title 10"


def test_a_tab_and_a_line_break_in_word_are_spaces(tmp_path):
    assert _word(
        tmp_path,
        "<w:p>" + _wrun("Team plan") + "<w:r><w:tab/></w:r>" + _wrun("$20 a month") + "</w:p>"
        "<w:p>" + _wrun("First part") + "<w:r><w:br/></w:r>" + _wrun("second part") + "</w:p>",
    ) == ["Team plan $20 a month", "First part second part"]


@pytest.mark.parametrize("mark", ["<w:strike/>", "<w:dstrike/>", '<w:vanish w:val="true"/>'])
def test_struck_out_and_hidden_word_text_is_not_read(tmp_path, mark):
    body = "<w:p>" + _wrun("Price is ") + _wrun("$50 ", mark) + _wrun("$40") + "</w:p>"
    assert _word(tmp_path, body) == ["Price is $40"]


def test_a_mark_that_is_switched_off_hides_nothing(tmp_path):
    body = "<w:p>" + _wrun("Price is $40", '<w:strike w:val="0"/>') + "</w:p>"
    assert _word(tmp_path, body) == ["Price is $40"]


def test_moved_text_is_read_once_and_in_its_new_place(tmp_path):
    body = (
        f"<w:p><w:moveFrom>{_wrun('Moved rule')}</w:moveFrom>{_wrun('Stays')}</w:p>"
        f"<w:p><w:moveTo>{_wrun('Moved rule')}</w:moveTo></w:p>"
    )
    assert _word(tmp_path, body) == ["Stays", "Moved rule"]


def test_a_content_control_is_opened(tmp_path):
    body = f"<w:sdt><w:sdtContent><w:p>{_wrun('Priya approves it')}</w:p></w:sdtContent></w:sdt>"
    assert _word(tmp_path, body) == ["Priya approves it"]


def test_a_pipe_inside_a_cell_stays_in_its_cell(tmp_path):
    assert table_cells(r"| Pro \| Max | $30 |") == ["Pro | Max", "$30"]
    assert table_cells(r"Pro | Max \|") == ["Pro", "Max |"]
    cell = "<w:tc><w:p>{}</w:p></w:tc>"
    rows = "".join(
        "<w:tr>" + "".join(cell.format(_wrun(text)) for text in row) + "</w:tr>"
        for row in (("Plan", "Price"), ("Pro | Max", "$30"))
    )
    row = _word(tmp_path, f"<w:tbl>{rows}</w:tbl>")[-1]
    assert table_cells(row) == ["Pro | Max", "$30"]
