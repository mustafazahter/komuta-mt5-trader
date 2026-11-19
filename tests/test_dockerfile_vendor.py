"""Dockerfile'lar vendor edilmiş paketleri imaja kopyalamalı (yerel test PYTHONPATH ile bunu gizler)."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DOCKERFILES = [ROOT / "Dockerfile", ROOT / "deploy" / "combined" / "Dockerfile"]


def _copied(path: Path) -> set[str]:
    out: set[str] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"\s*COPY\s+(?:--\S+\s+)*(.+)", line)
        if m:
            parts = m.group(1).split()
            out.update(p.rstrip("/").lstrip("./") for p in parts[:-1])
    return out


@pytest.mark.parametrize("dockerfile", DOCKERFILES, ids=lambda p: str(p.relative_to(ROOT)))
def test_vendored_packages_are_copied(dockerfile: Path):
    copied = _copied(dockerfile)
    for pkg in ("stack_kit", "stack_ui", "src"):
        assert pkg in copied, f"{dockerfile.name}: `COPY {pkg}` eksik, imaj ModuleNotFoundError ile açılmaz"


def test_pyproject_packages_the_ui_assets():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "stack_ui*" in text and "stack_kit*" in text
    assert re.search(r"stack_ui\s*=\s*\[[^\]]*assets", text), "stack_ui varlıkları pakete dahil değil"
