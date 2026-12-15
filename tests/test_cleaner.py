"""Tests for voice_suite.tts.cleaner."""

from __future__ import annotations

from voice_suite.tts.cleaner import clean_and_split, contains_secret


def test_structure_preserving_sentence_splitting() -> None:
    text = "请升级到 v1.2.3 并检查 audio.py 里的 foo.bar() 调用。然后运行测试！Done. Next line."
    sents = clean_and_split(text)
    assert sents[0] == "请升级到 v1.2.3 并检查 audio.py 里的 foo.bar() 调用。"
    assert sents[1] == "然后运行测试！"
    assert sents[2] == "Done."
    assert sents[3] == "Next line."


def test_soft_split_priority_at_120_chars() -> None:
    # 1) Split on punctuation within 120 chars
    seg_a = "这" * 80 + "，"
    seg_b = "那" * 70
    sents = clean_and_split(seg_a + seg_b, max_chars=120)
    assert len(sents) == 2
    assert sents[0] == seg_a
    assert sents[1] == seg_b

    # 2) Split on whitespace when no punctuation
    words = " ".join(["word"] * 35)  # 174 chars
    sents_ws = clean_and_split(words, max_chars=120)
    assert len(sents_ws) == 2
    assert all(len(s) <= 120 for s in sents_ws)

    # 3) Hard cut at 120 chars when no punctuation or whitespace
    solid = "a" * 250
    sents_hard = clean_and_split(solid, max_chars=120)
    assert [len(s) for s in sents_hard] == [120, 120, 10]


def test_code_block_modes_closed_and_unclosed() -> None:
    md_closed = "前文。\n```python\nprint('hi')\n```\n后文。"
    assert clean_and_split(md_closed, code_block_mode="summarize") == ["前文。", "代码片段。", "后文。"]
    assert clean_and_split(md_closed, code_block_mode="read") == ["前文。", "print('hi') 后文。"] or "print('hi')" in " ".join(clean_and_split(md_closed, code_block_mode="read"))

    md_unclosed = "前文。\n```bash\necho secret"
    assert clean_and_split(md_unclosed, code_block_mode="summarize") == ["前文。", "代码片段。"]


def test_preserves_csharp_issue_numbers_power_and_url_punctuation() -> None:
    text = "## 标题\n使用 C# 修复 #123，计算 2**3，详见 [官方文档](https://example.com/docs) 和 (https://foo.bar/baz)."
    sents = clean_and_split(text)
    joined = " ".join(sents)
    assert "标题" in joined
    assert "##" not in joined
    assert "C#" in joined
    assert "#123" in joined
    assert "2**3" in joined
    assert "官方文档" in joined
    assert "https://" not in joined
    assert "(链接)." in joined


def test_merges_ocr_single_newlines_preserves_paragraphs() -> None:
    ocr_text = "第一行被硬折\n到第二行。\n\n第二段开始。"
    sents = clean_and_split(ocr_text)
    assert sents == ["第一行被硬折 到第二行。", "第二段开始。"]


def test_contains_secret_matches_keys_and_avoids_false_positives() -> None:
    assert contains_secret("key=sk-1234567890abcdef1234") is True
    assert contains_secret("AIzaSyD-1234567890abcdefghijklmno12345") is True
    assert contains_secret("gsk_1234567890abcdefghij1234") is True
    assert contains_secret("ghp_1234567890abcdefghijklmnopqrstuvwxyz") is True
    assert contains_secret("-----BEGIN RSA PRIVATE KEY-----\nMIIE...") is True
    assert contains_secret("postgres://user:pass@localhost:5432/db") is True

    # No false positives on ordinary developer identifiers
    assert contains_secret("check disk-space and task-1 and flask-login") is False
    assert contains_secret("https://github.com/user/repo") is False


def test_skips_non_speakable_symbol_only_fragments() -> None:
    text = "前文。\n\n──────────\n\n（）\n\n---\n\n🚀✅\n\n你好（测试）世界。标题 ──── 内容。"
    sents = clean_and_split(text)
    assert sents == ["前文。", "你好（测试）世界。", "标题 ──── 内容。"]
