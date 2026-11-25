"""docs/SAFETY.md (+ Turkish twin) and the README "Safety rules" sections stay consistent with each other and the code."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EN = ROOT / "docs" / "SAFETY.md"
TR = ROOT / "docs" / "tr" / "SAFETY.md"
README_EN = ROOT / "README.md"
README_TR = ROOT / "README.tr.md"

# where a variable named in the rules table must exist (the doc may not reference a variable that does not exist)
SOURCES = [ROOT / ".env.example"] + [ROOT / "src" / "mt5_trader" / f for f in (
    "config.py", "runtime_config.py", "mode_control.py", "actions_api.py", "mt5_control.py")]

HEADING_RE = re.compile(r"^#{1,6} ", re.M)
LINK_RE = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
ENV_TOKEN_RE = re.compile(r"`([A-Z][A-Z0-9_]{2,})`")


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _headings(text: str) -> list[str]:
    out, fence = [], False
    for line in text.splitlines():
        if line.startswith("```"):
            fence = not fence
        elif not fence and HEADING_RE.match(line):
            out.append(line)
    return out


def _table_rows(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.startswith("|")]


def _section(text: str, heading_prefix: str) -> str:
    """Body of the first ``## `` section whose heading starts with ``heading_prefix`` (up to the next ``## ``)."""
    m = re.search(rf"^## {re.escape(heading_prefix)}.*?$(.*?)(?=^## |\Z)", text, re.M | re.S)
    assert m, f"section not found: {heading_prefix}"
    return m.group(1)


def test_safety_docs_exist_with_switch_lines():
    assert EN.is_file() and TR.is_file()
    assert _text(EN).splitlines()[0] == "English · [Türkçe](tr/SAFETY.md)"
    assert _text(TR).splitlines()[0] == "[English](../SAFETY.md) · Türkçe"


def test_safety_docs_have_the_same_structure():
    en, tr = _text(EN), _text(TR)
    assert [h.split(" ", 1)[0] for h in _headings(en)] == [h.split(" ", 1)[0] for h in _headings(tr)]
    assert len(_table_rows(en)) == len(_table_rows(tr)) > 30


def test_rules_table_env_vars_exist():
    table = "\n".join(_table_rows(_section(_text(EN), "2.")))
    names = set(ENV_TOKEN_RE.findall(table))
    assert {"MODE", "LIVE_ACK", "MODE_OVERRIDE_TTL_HOURS", "BOT_REQUIRE_SL", "BRIDGE_REQUIRE_SL",
            "ACCOUNT_SWITCH_TIMEOUT_MIN", "UI_AUTH"} <= names
    source = "\n".join(_text(p) for p in SOURCES)
    missing = sorted(n for n in names if not re.search(rf"\b{re.escape(n)}\b", source))
    assert not missing, f"rules table names variables that exist nowhere: {missing}"


def _check_links(doc: Path, text: str) -> list[str]:
    bad = []
    for target in LINK_RE.findall(text):
        if re.match(r"^[a-z]+:", target) or target.startswith("#"):
            continue
        path = target.split("#", 1)[0]
        if not (doc.parent / path).exists():
            bad.append(f"{doc.name}: {target}")
    return bad


def test_relative_links_resolve():
    bad = _check_links(EN, _text(EN)) + _check_links(TR, _text(TR))
    bad += _check_links(README_EN, _section(_text(README_EN), "Safety rules"))
    bad += _check_links(README_TR, _section(_text(README_TR), "Güvenlik kuralları"))
    assert not bad, bad


def test_readmes_link_safety_and_keep_heading_parity():
    en, tr = _text(README_EN), _text(README_TR)
    assert "(docs/SAFETY.md)" in en and "(docs/tr/SAFETY.md)" in tr
    assert len(_headings(en)) == len(_headings(tr))
