"""T24：txt / docx 切段；任意引句在原文同一偏移处逐字切片命中。"""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from qc_metric_parity.common.errors import QcMetricParityError
from qc_metric_parity.ingest.sectioner import (
    read_sections,
    split_sentences,
    verify_quote,
)

ROOT = Path(__file__).resolve().parents[1]
NOTE_PATH = ROOT / "tests" / "samples" / "caliber_note.txt"
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def paragraph(text: str, *, deleted: bool = False) -> str:
    tag = "w:delText" if deleted else "w:t"
    return f"<w:p><w:r><{tag}>{text}</{tag}></w:r></w:p>"


def build_docx(path: Path, body: str) -> None:
    """在测试内构造最小 docx：只放 word/document.xml，含正文、表格与修订痕迹。"""
    xml = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{W}"><w:body>{body}'
        f"<w:sectPr/></w:body></w:document>"
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", xml)
        archive.writestr("word/comments.xml", "<w:comments/>")


def test_txt_sections_and_sentences_slice_verbatim() -> None:
    text = NOTE_PATH.read_text(encoding="utf-8")
    sections = read_sections(NOTE_PATH)
    assert len(sections) >= 7

    for section in sections:
        assert text[section.body_start : section.body_end] == section.body
        assert verify_quote(text, section.body, section.body_start)
        for sentence, offset in split_sentences(text, section.body_start, section.body_end):
            assert text[offset : offset + len(sentence)] == sentence

    numerator = next(section for section in sections if section.title == "分子事件定义")
    first_sentence, offset = split_sentences(
        text, numerator.body_start, numerator.body_end
    )[0]
    assert text[offset : offset + len(first_sentence)] == first_sentence
    assert first_sentence.startswith("主诊断按住院诊疗过程选择")


def test_docx_reads_paragraphs_and_table_text_with_continuous_offsets(tmp_path: Path) -> None:
    heading = "一、统计主体"
    para1 = "本期统计范围为全部出院病例，按出院日期归属统计期间。"
    para2 = "门诊转住院病例同样计入本期统计范围。"
    table_text = "表格单元格中的分母窗口口径"
    deleted_text = "已删除的旧口径不应出现"
    body = (
        paragraph(heading)
        + paragraph(para1)
        + paragraph(para2)
        + "<w:tbl><w:tr><w:tc>" + paragraph(table_text) + "</w:tc></w:tr></w:tbl>"
        + paragraph(deleted_text, deleted=True)
    )
    docx_path = tmp_path / "口径说明.docx"
    build_docx(docx_path, body)

    sections = read_sections(docx_path)
    assert len(sections) == 1
    section = sections[0]
    assert section.title == "统计主体"
    assert para1 in section.body
    assert para2 in section.body
    assert table_text in section.body
    assert deleted_text not in section.body

    joined = section.body
    offset = joined.find(para2)
    assert offset > joined.find(para1)
    assert joined[offset : offset + len(para2)] == para2
    assert verify_quote(joined, para2, offset)


def test_gb18030_and_unsupported_format(tmp_path: Path) -> None:
    gb_path = tmp_path / "gb.txt"
    gb_path.write_bytes("一、统计主体\n本期按出院日期归属统计期间。\n".encode("gb18030"))
    sections = read_sections(gb_path)
    assert sections[0].title == "统计主体"
    assert "出院日期" in sections[0].body

    bad = tmp_path / "note.md"
    bad.write_text("一、统计主体\n", encoding="utf-8")
    with pytest.raises(QcMetricParityError) as excinfo:
        read_sections(bad)
    assert excinfo.value.code == "E_INPUT_ENCODING"
    assert excinfo.value.hint

    empty = tmp_path / "empty.txt"
    empty.write_text("", encoding="utf-8")
    with pytest.raises(QcMetricParityError) as empty_exc:
        read_sections(empty)
    assert empty_exc.value.code == "E_INPUT_EMPTY"
