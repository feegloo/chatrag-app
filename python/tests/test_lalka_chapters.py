"""Regression against the actual 470-page Lalka edition used in production."""

import json
from pathlib import Path
from types import SimpleNamespace

import pymupdf as fitz
import pytest

from shared.chapter_context import extract_chapter_context
from shared.chapters import (
    chapter_page_text,
    chapters_from_serializable,
    chapters_to_serializable,
    detect_chapters,
    enrich_chunk_chapter,
)

PDF = Path(__file__).resolve().parents[2] / "test-files" / "Lalka-prus.pdf"


@pytest.fixture(scope="module")
def chapters():
    assert PDF.exists(), "The real PDF fixture must be checked out"
    return detect_chapters(str(PDF))


def test_complete_numbering_and_volume_reset(chapters):
    assert len(chapters) == 39
    assert [c.start_page for c in chapters] == [
        3,
        5,
        11,
        19,
        25,
        33,
        43,
        48,
        61,
        78,
        104,
        119,
        131,
        145,
        154,
        158,
        164,
        175,
        193,
        210,
        227,
        241,
        260,
        277,
        282,
        296,
        307,
        324,
        334,
        351,
        365,
        374,
        390,
        397,
        406,
        413,
        451,
        453,
        468,
    ]
    assert [c.number for c in chapters] == list(range(1, 40))
    assert [c.number_in_volume for c in chapters[:20]] == list(range(1, 21))
    assert [c.number_in_volume for c in chapters[20:38]] == list(range(1, 19))
    assert chapters[20].volume.lower() == "tom ii"
    assert chapters[38].title == "Uzupełnienie"
    assert chapters[38].number_in_volume is None


def test_polish_heading_and_partial_boundary_pages(chapters):
    chapter = chapters[4]
    assert chapter.title == "V. Demokratyzacja pana i marzenia panny z towarzystwa"
    assert chapter.start_page == 25
    assert chapter.end_page == 33
    assert "Pan Tomasz Łęcki" in chapter.text
    assert "Paweł niosący obiad" not in chapter.text  # Previous chapter, same page.
    assert chapters[5].start_anchor not in chapter.text
    assert chapters[5].start_anchor in chapters[5].text
    assert not any("\uf700" <= c <= "\uf7ff" for c in chapter.title)
    assert chapters_from_serializable(chapters_to_serializable(chapters)) == chapters


@pytest.mark.parametrize("page,left,right", [(25, 4, 5), (33, 5, 6), (468, 38, 39)])
def test_shared_page_vectors_use_text_not_only_page(chapters, page, left, right):
    for number in (left, right):
        text = chapter_page_text(chapters[number - 1], page)
        assert len(text) > 40
        chunk = SimpleNamespace(page=page, text=text[:700], metadata={})
        enrich_chunk_chapter(chunk, chapters)
        assert chunk.metadata["chapter_number"] == number
        assert chunk.metadata["chapter_start_page"] == chapters[number - 1].start_page
        assert chunk.metadata["chapter_volume"] == chapters[number - 1].volume
    image = SimpleNamespace(page=page, text="An unrelated image of a spaceship.", metadata={})
    enrich_chunk_chapter(image, chapters)
    assert "chapter_number" not in image.metadata


def test_real_vector_metadata_expands_to_exact_chapter(chapters, tmp_path):
    name = "Lalka prus_l659dyOmddOriWFF.pdf"
    chunk = SimpleNamespace(page=26, text="Pan Tomasz Łęcki", metadata={})
    enrich_chunk_chapter(chunk, chapters)
    (tmp_path / "_chapters.json").write_text(
        json.dumps({name: chapters_to_serializable(chapters)}, ensure_ascii=False)
    )
    context = extract_chapter_context(tmp_path, [{**chunk.metadata, "file_name": name}])
    assert "Full Chapter 5" in context
    assert chapters[4].text in context
    assert "Paweł niosący obiad" not in context
    assert chapters[5].start_anchor not in context


def test_legacy_bookmark_artifact_still_expands_without_embedded_text(tmp_path):
    (tmp_path / "_chapters.json").write_text(
        json.dumps(
            {"book.pdf": [{"number": 0, "title": "Prologue", "start_page": 1, "end_page": 2}]}
        )
    )
    (tmp_path / "_raw_text.json").write_text(
        json.dumps(
            {"book.pdf": "# Page 1\nOpening\n# Page 2\nStill prologue\n# Page 3\nNext chapter"}
        )
    )
    context = extract_chapter_context(tmp_path, [{"chapter_number": 0, "file_name": "book.pdf"}])
    assert "Opening" in context and "Still prologue" in context
    assert "Next chapter" not in context


def test_chapter_context_retains_budget(chapters, tmp_path):
    (tmp_path / "_chapters.json").write_text(
        json.dumps({"book.pdf": chapters_to_serializable(chapters)})
    )
    context = extract_chapter_context(
        tmp_path, [{"chapter_number": 10, "file_name": "book.pdf"}], 1000
    )
    assert "[... chapter truncated]" in context
    assert len(context) < 1200


def test_reject_roman_list_in_body_font(tmp_path):
    path = tmp_path / "not-a-book.pdf"
    with fitz.open() as doc:
        page = doc.new_page()
        page.insert_text(
            (50, 50), "I. Apples\nII. Pears\nIII. Oranges\nJust ordinary body text", fontsize=11
        )
        doc.save(path)
    assert detect_chapters(str(path)) == []
