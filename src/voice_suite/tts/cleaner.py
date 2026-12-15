"""Developer-aware text cleaner, secret guard, and structure-preserving sentence splitter."""

from __future__ import annotations

import re
import unicodedata

_SECRET_PATTERNS = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{30,}"),
    re.compile(r"\bgsk_[A-Za-z0-9]{20,}"),
    re.compile(r"\bghp_[A-Za-z0-9]{30,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"://[^/\s:@]+:[^/\s@]+@"),
)

_FENCE_LINE_RE = re.compile(r"^\s*```")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
_URL_RE = re.compile(r"https?://[^\s)\]>]+")
_HEADING_RE = re.compile(r"^#+\s+", re.MULTILINE)
_BOLD_RE = re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*")
_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")

# Split after Chinese/English sentence terminators, protecting v1.2.3 / audio.py / foo.bar()
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？!?]|(?<!\d)\.(?=\s|$))\s*")
_SOFT_PUNCT_CHARS = set("，,;；:：、")


def contains_secret(text: str) -> bool:
    """Return True if raw text matches any known API key, private key, or credential URL pattern."""
    return any(p.search(text) is not None for p in _SECRET_PATTERNS)


def _process_code_blocks(text: str, mode: str) -> str:
    """Handle closed and unclosed Markdown fenced code blocks."""
    lines = text.splitlines()
    out: list[str] = []
    in_fence = False

    for line in lines:
        if _FENCE_LINE_RE.match(line):
            if not in_fence:
                in_fence = True
                if mode == "summarize":
                    out.append("代码片段。")
            else:
                in_fence = False
            continue

        if in_fence:
            if mode == "read":
                out.append(line)
        else:
            out.append(line)

    return "\n".join(out)


def _replace_url_preserving_trailing_punct(match: re.Match[str]) -> str:
    url = match.group(0)
    trailing = ""
    while url and url[-1] in ".,;:!?。，；：！？":
        trailing = url[-1] + trailing
        url = url[:-1]
    return "链接" + trailing


def _merge_single_newlines(text: str) -> str:
    """Merge single hard-wrapped newlines while preserving blank-line paragraph breaks."""
    paragraphs = re.split(r"\n{2,}", text)
    merged = []
    for para in paragraphs:
        joined = re.sub(r"[ \t]*\n[ \t]*", " ", para).strip()
        if joined:
            merged.append(joined)
    return "\n\n".join(merged)


def _is_speakable(text: str) -> bool:
    """Return True if text contains at least one Unicode letter or number."""
    return any(unicodedata.category(ch)[0] in ("L", "N") for ch in text)


def _soft_split_sentence(sentence: str, max_chars: int) -> list[str]:
    """Split a sentence exceeding max_chars by punctuation -> whitespace -> hard cut."""
    text = sentence.strip()
    if not text:
        return []
    if len(text) <= max_chars:
        return [text]

    parts: list[str] = []
    while len(text) > max_chars:
        window = text[:max_chars]

        # Priority 1: punctuation inside window (prefer rightmost)
        cut_idx = -1
        for i in range(len(window) - 1, 0, -1):
            if window[i] in _SOFT_PUNCT_CHARS:
                cut_idx = i + 1
                break

        # Priority 2: whitespace inside window
        if cut_idx == -1:
            ws_idx = window.rfind(" ")
            if ws_idx > 0:
                cut_idx = ws_idx

        # Priority 3: hard cut at max_chars
        if cut_idx == -1:
            cut_idx = max_chars

        chunk = text[:cut_idx].strip()
        if chunk:
            parts.append(chunk)
        text = text[cut_idx:].strip()

    if text:
        parts.append(text)
    return parts


def clean_and_split(
    text: str,
    code_block_mode: str = "summarize",
    max_chars: int = 120,
) -> list[str]:
    """Clean developer text and split into TTS-friendly sentences without breaking identifiers."""
    if not text or not text.strip():
        return []

    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = _process_code_blocks(normalized, code_block_mode)
    cleaned = _HEADING_RE.sub("", cleaned)
    cleaned = _merge_single_newlines(cleaned)
    cleaned = _MD_LINK_RE.sub(r"\1", cleaned)
    cleaned = _URL_RE.sub(_replace_url_preserving_trailing_punct, cleaned)
    cleaned = _BOLD_RE.sub(r"\1", cleaned)
    cleaned = _INLINE_CODE_RE.sub(r"\1", cleaned)

    sentences: list[str] = []
    for para in cleaned.split("\n\n"):
        para = para.strip()
        if not para:
            continue
        for raw_sent in _SENTENCE_SPLIT_RE.split(para):
            sent = re.sub(r"\s+", " ", raw_sent).strip()
            if not sent:
                continue
            for part in _soft_split_sentence(sent, max_chars):
                if _is_speakable(part):
                    sentences.append(part)

    return sentences
