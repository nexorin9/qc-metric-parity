"""口径说明切段 + 原文起始偏移。

口径说明是自由文本（txt / docx），本模块把它切成若干「小节」，并记住每节
在**解码后字符位置**上的起止偏移。偏移语义是后面逐字切片比对的地基：
落库的偏移与切片比对的偏移必须用同一套语义，否则引句回指会整体错位。

机制来源：参考实现把几十种写法变体归一到固定标签集、并为每段保留原文起始偏移；
本模块把「小节标题写法」换成中文公文常见的「一、二、三、」序号写法，
偏移语义保持一致（解码后字符位置，跨小节不重置）。
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from pathlib import Path

from ..common.errors import InputError

# 标题行：以中文数字或阿拉伯数字 + 顿号 / 点开头，整行即为小节标题
HEADING_RE = re.compile(
    r"^[ \t]*(?:[一二三四五六七八九十百]+|\d+)\s*[、.．]\s*(?P<title>\S.*?)[ \t]*$",
    re.MULTILINE,
)


@dataclass(frozen=True)
class Section:
    """口径说明的一个小节。"""

    title: str
    body: str
    body_start: int
    body_end: int
    heading_start: int

    @property
    def is_preamble(self) -> bool:
        return not self.title


def split_sections(text: str) -> list[Section]:
    """把口径说明切成小节，保留每节正文在原文中的起止偏移。"""
    matches = list(HEADING_RE.finditer(text))
    if not matches:
        return [Section(title="", body=text, body_start=0, body_end=len(text), heading_start=0)]

    sections: list[Section] = []
    if matches[0].start() > 0:
        preamble = text[: matches[0].start()]
        if preamble.strip():
            sections.append(
                Section(
                    title="",
                    body=preamble,
                    body_start=0,
                    body_end=matches[0].start(),
                    heading_start=0,
                )
            )
    for index, match in enumerate(matches):
        body_start = match.end()
        body_end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        sections.append(
            Section(
                title=match.group("title").strip(),
                body=text[body_start:body_end],
                body_start=body_start,
                body_end=body_end,
                heading_start=match.start(),
            )
        )
    return sections


def split_sentences(text: str, start: int, end: int) -> list[tuple[str, int]]:
    """把 ``text[start:end]`` 切成句子，返回 ``(句子原文, 在 text 中的起始偏移)``。

    句子保留句末标点；偏移指向该句第一个非空白字符，
    因此 ``text[offset:offset + len(sentence)] == sentence`` 恒成立。
    """
    sentences: list[tuple[str, int]] = []
    cursor = start
    while cursor < end:
        stop = text.find("。", cursor, end)
        cursor_next = end if stop == -1 else stop + 1
        chunk = text[cursor:cursor_next]
        if chunk.strip():
            lead = len(chunk) - len(chunk.lstrip())
            sentences.append((chunk.strip(), cursor + lead))
        cursor = cursor_next
    return sentences


def first_sentence(text: str, section: Section) -> tuple[str, int] | None:
    """取小节的第一句（非空时），返回 ``(句子原文, 偏移)``。"""
    sentences = split_sentences(text, section.body_start, section.body_end)
    return sentences[0] if sentences else None


def verify_quote(text: str, quote: str, offset: int) -> bool:
    """逐字校验：``text`` 在 ``offset`` 处是否确实是这句引文。

    引句与偏移对不上即丢弃该条归因 —— 模型编造的引句大多过不了这一关。
    """
    if offset < 0 or offset + len(quote) > len(text):
        return False
    return text[offset : offset + len(quote)] == quote


# ---------------------------------------------------------------- 文件读取（T24）

_W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _decode_text(raw: bytes, path: Path) -> str:
    """按 UTF-8（含 BOM）→ GB18030 的顺序解码，不猜测第三种编码。"""
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise InputError(
        f"口径说明 {path.name} 无法按 UTF-8 / GB18030 解码",
        code="E_INPUT_ENCODING",
        hint="请另存为 UTF-8 或 GB18030 编码的 txt/docx 后重试",
    )


def _docx_text(path: Path) -> str:
    """从 docx 读取正文段落与表格文本，忽略批注与修订删除痕迹。

    ``word/document.xml`` 的段落按文档顺序展开（``w:p`` 的迭代天然包含表格单元格），
    段落之间用单个换行拼接，形成一条连续字符串 —— 偏移不随段落重置。
    """
    try:
        with zipfile.ZipFile(path) as archive:
            root = ET.fromstring(archive.read("word/document.xml"))
    except (KeyError, zipfile.BadZipFile, ET.ParseError) as exc:
        raise InputError(
            f"口径说明 {path.name} 不是可解析的 docx",
            code="E_INPUT_ENCODING",
            hint="请确认文件为完整 docx（含 word/document.xml），或另存为 txt",
        ) from exc

    parent = {child: node for node in root.iter() for child in node}

    def in_deleted(node: ET.Element) -> bool:
        current = node
        while current in parent:
            current = parent[current]
            if current.tag == _W_NS + "del":
                return True
        return False

    paragraphs: list[str] = []
    for paragraph in root.iter(_W_NS + "p"):
        if in_deleted(paragraph):
            continue
        parts: list[str] = []
        for node in paragraph.iter():
            if in_deleted(node):
                continue
            if node.tag == _W_NS + "t":
                parts.append(node.text or "")
            elif node.tag == _W_NS + "tab":
                parts.append("\t")
            elif node.tag in (_W_NS + "br", _W_NS + "cr"):
                parts.append("\n")
        paragraphs.append("".join(parts))
    return "\n".join(paragraphs)


def read_sections(path: str | Path) -> list[Section]:
    """读取口径说明（txt / docx）并切成小节，偏移为解码后字符位置且跨段落不重置。"""
    source = Path(path)
    suffix = source.suffix.lower()
    if suffix == ".txt":
        if not source.is_file():
            raise InputError(
                f"口径说明不存在：{source}",
                code="E_INPUT_EMPTY",
                hint="请检查文件路径，或先在投递目录放入口径说明",
            )
        text = _decode_text(source.read_bytes(), source)
    elif suffix == ".docx":
        if not source.is_file():
            raise InputError(
                f"口径说明不存在：{source}",
                code="E_INPUT_EMPTY",
                hint="请检查文件路径，或先在投递目录放入口径说明",
            )
        text = _docx_text(source)
    else:
        raise InputError(
            f"不支持的口径说明格式：{suffix or '(无扩展名)'}",
            code="E_INPUT_ENCODING",
            hint="仅支持 .txt 与 .docx；请转换格式后重试",
        )
    if not text:
        raise InputError(
            f"口径说明 {source.name} 内容为空",
            code="E_INPUT_EMPTY",
            hint="文件为空，请重新导出口径说明",
        )
    return split_sections(text)
