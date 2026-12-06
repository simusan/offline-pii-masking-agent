"""'늘 제외' 낱말 목록. 법인 안에서 파일로 나눠 쓸 수 있다 (한 줄에 한 낱말, '#'은 설명)."""
from __future__ import annotations

import os
from pathlib import Path


def path() -> Path:
    base = Path(os.environ.get("MASKER_HOME", Path.home() / ".offline_masker"))
    base.mkdir(parents=True, exist_ok=True)
    return base / "exceptions.txt"


def load() -> set[str]:
    p = path()
    if not p.is_file():
        return set()
    out = set()
    for enc in ("utf-8", "cp949"):
        try:
            for ln in p.read_text(encoding=enc).splitlines():
                ln = ln.split("#", 1)[0].strip()
                if ln:
                    out.add(ln)
            return out
        except UnicodeDecodeError:
            continue
    return out


def add(word: str) -> None:
    words = load()
    if word not in words:
        with path().open("a", encoding="utf-8") as f:
            f.write(word + "\n")
