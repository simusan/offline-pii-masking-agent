"""마스킹 에이전트의 흐름.

scan   : 읽기 → 규칙(번호·주소·이름 후보) → Qwen 판단 → 모든 파일에 이름 퍼뜨리기 → 확인 목록
export : 사람이 체크한 것만 가림 → 글자층 원문 삭제 → 다시 읽어 새는 곳 점검 → 내보내기 → 사용 기록
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__, exceptions, names, rules
from .lexicon import NAME_SYMBOLS
from .llm import Judge, NullJudge
from .model import Item, Line, Occurrence, PageInfo
from .reader import Ocr, collect_files, read_document

LEVEL_ORDER = {"high": 0, "mid": 1, "low": 2}
KIND_LABEL = {
    "name": "이름", "rrn": "주민등록번호", "phone": "전화번호", "account": "계좌번호", "card": "카드번호",
    "email": "이메일", "car": "차량번호", "birth": "생년월일", "address": "주소",
}
PARTY_ROLES = {"원고", "피고", "원고들", "피고들", "피고인", "피의자", "신청인", "피신청인", "청구인", "피청구인",
               "채권자", "채무자", "임대인", "임차인", "매도인", "매수인", "증인", "참고인", "진술인", "고소인",
               "피고소인", "고발인", "피해자", "항소인", "피항소인", "대표", "대표이사", "대표자", "예금주",
               "상속인", "피상속인", "보증인", "연대보증인", "위임인", "수임인", "탄원인", "진정인", "운전자"}
LLM_BUDGET = 40  # 한 번에 Qwen에 묻는 후보 수 상한 (CPU에서 시간이 걸리므로)


def compact(s: str) -> str:
    return re.sub(r"\s+", "", s)


@dataclass
class Session:
    files: dict[str, str] = field(default_factory=dict)   # 키 → 경로
    pages: list[PageInfo] = field(default_factory=list)
    items: list[Item] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    judge: str = "none"
    seconds: dict[str, float] = field(default_factory=dict)

    @property
    def roster(self) -> list[Item]:
        return [it for it in self.items if it.kind == "name" and it.role in PARTY_ROLES and it.group == "mask"]

    def to_dict(self) -> dict:
        return {
            "version": __version__, "files": self.files, "judge": self.judge, "seconds": self.seconds,
            "warnings": self.warnings, "pages": [p.__dict__ for p in self.pages],
            "roster": [it.id for it in self.roster], "items": [it.to_dict() for it in self.items],
        }

    @staticmethod
    def from_dict(d: dict) -> "Session":
        s = Session(files=d["files"], judge=d.get("judge", "none"), warnings=d.get("warnings", []),
                    seconds=d.get("seconds", {}))
        s.pages = [PageInfo(**p) for p in d.get("pages", [])]
        s.items = [Item.from_dict(x) for x in d["items"]]
        return s

    def save(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=1), encoding="utf-8")

    @staticmethod
    def load(path: str | Path) -> "Session":
        return Session.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


def _file_keys(files: list[Path]) -> dict[str, Path]:
    keys: dict[str, Path] = {}
    for f in files:
        k = f.name
        n = 2
        while k in keys:
            k = f"{f.stem}({n}){f.suffix}"
            n += 1
        keys[k] = f
    return keys


def _context(line: Line, s: int, e: int, width: int = 28) -> str:
    a, b = max(0, s - width), min(len(line.text), e + width)
    # 찾은 글자를 ⟦ ⟧로 표시 (문서 안의 대괄호와 헷갈리지 않게)
    return (("…" if a else "") + line.text[a:s] + "⟦" + line.text[s:e] + "⟧" + line.text[e:b] + ("…" if b < len(line.text) else "")).strip()


def _occ(line: Line, s: int, e: int) -> Occurrence:
    return Occurrence(line.file, line.page, line.idx, s, e, line.rect(s, e), line.source)


def _overlaps(a: Occurrence, b: Occurrence) -> bool:
    return (a.file, a.page, a.line) == (b.file, b.page, b.line) and not (a.end <= b.start or a.start >= b.end)


def scan(paths: list[str], judge: Judge | None = None, ocr: Ocr | None = None, progress=print) -> Session:
    judge = judge or NullJudge()
    t0 = time.time()
    sess = Session(judge=judge.name if judge.available else "none")
    files = _file_keys(collect_files(paths))
    sess.files = {k: str(v.resolve()) for k, v in files.items()}
    if not files:
        sess.warnings.append("읽을 PDF·그림 파일이 없습니다")
        return sess
    if ocr is None:
        ocr = Ocr()

    # 1) 읽기
    lines: list[Line] = []
    for k, path in files.items():
        try:
            got, pages = read_document(path, ocr, key=k)
        except Exception as e:
            sess.warnings.append(f"{k}: 열 수 없음 ({e})")
            continue
        lines += got
        sess.pages += pages
        n_ocr = sum(p.source == "ocr" for p in pages)
        progress(f"읽음: {k} ({len(pages)}쪽{', 글자 인식 ' + str(n_ocr) + '쪽' if n_ocr else ''})")
    for p in sess.pages:
        if p.source == "needs_ocr":
            sess.warnings.append(f"{p.file} {p.page + 1}쪽: 글자층이 없는데 글자 인식(Tesseract)을 쓸 수 없음 — 내보내기 막힘")
    sess.seconds["read"] = round(time.time() - t0, 1)

    # 2) 규칙으로 찾기
    t1 = time.time()
    by_key: dict[tuple, Item] = {}
    levels: dict[tuple, str] = {}

    def add(kind: str, line: Line, h: rules.Hit):
        text = line.text[h.start:h.end].strip()
        if kind == "name":
            text = compact(text)
        key = (kind, compact(text))
        it = by_key.get(key)
        if it is None:
            it = by_key[key] = Item(id="", kind=kind, text=text)
            levels[key] = h.level
        elif LEVEL_ORDER[h.level] < LEVEL_ORDER[levels[key]]:
            levels[key] = h.level
        if h.cue and h.cue not in it.reasons:
            it.reasons.append(h.cue)
        if h.role and not it.role:
            it.role = h.role
        o = _occ(line, h.start, h.end)
        if not any(_overlaps(o, x) for x in it.occurrences):
            it.occurrences.append(o)
            if len(it.contexts) < 3:
                it.contexts.append(_context(line, h.start, h.end))

    for line in lines:
        num_hits = rules.find(line.text)
        for h in num_hits:
            add(h.kind, line, h)
        for h in names.find(line.text):
            if any(not (h.end <= n.start or h.start >= n.end) for n in num_hits):
                continue
            add("name", line, h)
    sess.seconds["rules"] = round(time.time() - t1, 1)

    # 3) Qwen 판단 (애매한 이름 후보만)
    t2 = time.time()
    excluded = exceptions.load()
    mids = [(k, it) for k, it in by_key.items() if k[0] == "name" and levels[k] == "mid" and it.text not in excluded]
    mids.sort(key=lambda kv: -len(kv[1].occurrences))
    verdicts = {}
    if judge.available and mids:
        reqs = [{"id": i, "cand": it.text, "ctx": it.contexts[0].replace("⟦", "").replace("⟧", "")}
                for i, (_, it) in enumerate(mids[:LLM_BUDGET])]
        progress(f"Qwen 판단: 후보 {len(reqs)}개")
        try:
            verdicts = judge.judge(reqs)
        except Exception as e:
            sess.warnings.append(f"Qwen 판단 실패: {e}")
    sess.seconds["llm"] = round(time.time() - t2, 1)

    for i, (k, it) in enumerate(mids):
        v = verdicts.get(i)
        if v is None:
            it.group, it.checked = "review", False
            it.reasons.append("Qwen 판단 없음" if not judge.available else "Qwen 판단 생략 (후보 수 상한)")
        elif v.label == "이름":
            it.group, it.checked = "mask", True
            it.reasons.append("Qwen: 사람 이름")
        elif v.label == "아님":
            it.group, it.checked = "low", False
            it.reasons.append("Qwen: 이름 아님")
        else:
            it.group, it.checked = "review", False
            it.reasons.append("Qwen: 모름")
    for k, it in by_key.items():
        if k[0] != "name" or levels[k] == "high":
            it.group, it.checked = "mask", True
        elif levels[k] == "low":
            it.group, it.checked = "low", False
    for it in by_key.values():
        if it.text in excluded:
            it.group, it.checked = "low", False
            it.reasons.append("'늘 제외' 목록")

    # 4) 이름 퍼뜨리기: 세 글자 이상 이름은 모든 파일에서 붙어 쓴 꼴까지 찾는다
    for (kind, _), it in by_key.items():
        if kind != "name" or len(it.text) < 2:
            continue
        if len(it.text) >= 3:
            rx = re.compile(r"\s?".join(map(re.escape, it.text)))
        else:
            rx = re.compile(r"(?<![가-힣])" + re.escape(it.text) + r"(?![가-힣])")
        for line in lines:
            for m in rx.finditer(line.text):
                o = _occ(line, m.start(), m.end())
                if any(_overlaps(o, x) for x in it.occurrences):
                    continue
                if any(_overlaps(o, x) for other in by_key.values() if other is not it and other.kind != "name"
                       for x in other.occurrences):
                    continue
                it.occurrences.append(o)
                if len(it.contexts) < 3:
                    it.contexts.append(_context(line, m.start(), m.end()))

    # 5) 표시 방식과 순서
    items = list(by_key.values())
    first = {id(it): (it.occurrences[0].file, it.occurrences[0].page, it.occurrences[0].line, it.occurrences[0].start)
             for it in items}
    items.sort(key=lambda it: (["mask", "review", "low"].index(it.group), it.kind != "name", first[id(it)]))
    sym = 0
    for n, it in enumerate(items, 1):
        it.id = f"i{n}"
        if it.kind == "name":
            ch = NAME_SYMBOLS[sym % len(NAME_SYMBOLS)]
            sym += 1
            t = it.text
            it.display = ch if len(t) == 1 else t[0] + ch if len(t) == 2 else t[0] + ch * (len(t) - 2) + t[-1]
        elif it.kind == "address":
            it.display = rules.address_display(it.text)
        else:
            it.display = rules.mask_chars(compact(it.text))
    sess.items = items
    sess.seconds["total"] = round(time.time() - t0, 1)
    return sess


def summary(sess: Session) -> str:
    g = {k: [it for it in sess.items if it.group == k] for k in ("mask", "review", "low")}
    out = [f"파일 {len(sess.files)}개 · {len(sess.pages)}쪽 (글자 인식 {sum(p.source == 'ocr' for p in sess.pages)}쪽) · "
           f"판단: {sess.judge} · {sess.seconds.get('total', 0)}초"]
    if sess.roster:
        out.append("사건 인물 명단: " + ", ".join(f"{it.text}({it.role})" for it in sess.roster))
    for k, title in (("mask", "가릴 것(미리 체크)"), ("review", "확인할 후보"), ("low", "가능성 낮음")):
        out.append(f"{title} {len(g[k])}개")
        for it in g[k]:
            out.append(f"  [{'x' if it.checked else ' '}] {it.id:>4} {KIND_LABEL[it.kind]:<6} {it.text} → {it.display}"
                       f"  ({len(it.occurrences)}곳; {', '.join(it.reasons[:2])})")
    out += [f"주의: {w}" for w in sess.warnings]
    return "\n".join(out)
