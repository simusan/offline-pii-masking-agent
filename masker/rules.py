"""규칙으로 찾는 개인정보: 주민등록번호·전화번호·계좌번호·카드번호·이메일·차량번호·생년월일·주소."""
from __future__ import annotations

import re
from dataclasses import dataclass

from .lexicon import BANKS, CAR_HANGUL, SIDO


@dataclass
class Hit:
    kind: str
    start: int
    end: int
    cue: str
    level: str = "high"  # high: 미리 체크 / mid: 확인할 후보 / low: 가능성 낮음
    role: str = ""


def squeeze(text: str) -> tuple[str, list[int]]:
    """숫자·하이픈 사이 빈칸을 뺀 글자와, 새 글자 위치 → 원래 위치 표.

    스캔 글자 인식이 '0 1 0- 0000-2468'처럼 숫자 사이에 빈칸을 넣는 경우를 위해."""
    keep, idx = [], []
    n = len(text)
    for i, ch in enumerate(text):
        if ch in " ~_|":
            j = i - 1
            while j >= 0 and text[j] == " ":
                j -= 1
            k = i + 1
            while k < n and text[k] == " ":
                k += 1
            if 0 <= j and k < n and (text[j].isdigit() or text[j] == "-") and (text[k].isdigit() or text[k] == "-"):
                continue
        keep.append(ch)
        idx.append(i)
    return "".join(keep), idx


def _back(idx: list[int], s: int, e: int) -> tuple[int, int]:
    return idx[s], idx[e - 1] + 1


RRN = re.compile(r"(?<!\d)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])-?[1-8](?:\d{6}|\*{6})(?!\d)")
MOBILE = re.compile(r"(?<!\d)01[016789]-?\d{3,4}-?\d{4}(?!\d)")
LANDLINE = re.compile(r"(?<![\d-])\(?0(?:2|[3-6][1-5]|70)\)?-\d{3,4}-\d{4}(?![\d-])")
CARD = re.compile(r"(?<!\d)\d{4}-\d{4}-\d{4}-\d{4}(?!\d)")
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
ACCOUNT = re.compile(r"(?<![\d-])\d{2,6}(?:-\d{2,7}){2,3}(?![\d-])")
ACCOUNT_PLAIN = re.compile(r"(?:계좌번호|계좌|예금계좌)\s*:?\s*(\d{10,14})(?!\d)")
CAR = re.compile(r"(?<!\d)(\d{2,3})\s?([가-힣])\s?(\d{4})(?!\d)")
BIRTH = [
    re.compile(r"생년월일\s*:?\s*(\d{4}\s?[.년-]\s?\d{1,2}\s?[.월-]\s?\d{1,2}\s?[.일]?)"),
    re.compile(r"(\d{4}\s?\.\s?\d{1,2}\s?\.\s?\d{1,2}\s?\.?)\s?생(?![가-힣])"),
    re.compile(r"(\d{2,4}년\s?\d{1,2}월\s?\d{1,2}일)\s?생(?![가-힣])"),
]
_SIDO = "|".join(sorted(SIDO, key=len, reverse=True))
ADDRESS = re.compile(
    rf"(?P<sido>{_SIDO})\s*"
    r"[가-힣]{1,6}(?:시|군|구)(?:\s*[가-힣]{1,6}(?:구|읍|면))?\s*"
    r"(?:[가-힣0-9]{1,12}(?:로|길)(?:\s*\d{1,4}(?:번)?길)?\s*\d{1,4}(?:-\d{1,4})?"
    r"|[가-힣0-9]{1,8}(?:동|리|가)\s*\d{1,5}(?:-\d{1,5})?)"
    r"(?:\s*,?\s*(?:[가-힣A-Za-z0-9]{1,12}\s*)?\d{1,4}동\s*\d{1,5}호|\s*,?\s*\d{1,5}호)?"
)


def _bank_near(text: str, s: int, e: int, width: int = 25) -> bool:
    around = text[max(0, s - width): e + width]
    return any(b in around for b in BANKS)


def find(text: str) -> list[Hit]:
    """한 줄에서 번호·주소를 찾는다. 위치는 원래 글자 기준."""
    sq, idx = squeeze(text)
    hits: list[Hit] = []
    taken: list[tuple[int, int]] = []

    def add(kind: str, s: int, e: int, cue: str, squeezed: bool = True, level: str = "high"):
        if squeezed:
            s, e = _back(idx, s, e)
        if any(not (e <= a or s >= b) for a, b in taken):
            return
        taken.append((s, e))
        hits.append(Hit(kind, s, e, cue, level))

    for m in RRN.finditer(sq):
        add("rrn", m.start(), m.end(), "주민등록번호 꼴")
    for m in CARD.finditer(sq):
        add("card", m.start(), m.end(), "카드번호 꼴")
    for m in MOBILE.finditer(sq):
        add("phone", m.start(), m.end(), "휴대전화 번호 꼴")
    for m in LANDLINE.finditer(sq):
        add("phone", m.start(), m.end(), "전화번호 꼴")
    for m in EMAIL.finditer(text):
        add("email", m.start(), m.end(), "이메일 꼴", squeezed=False)
    for m in ACCOUNT.finditer(sq):
        if _bank_near(sq, m.start(), m.end()):
            add("account", m.start(), m.end(), "은행·계좌 말 근처 번호")
    for m in ACCOUNT_PLAIN.finditer(sq):
        add("account", m.start(1), m.end(1), "계좌번호 칸")
    for m in CAR.finditer(sq):
        if m.group(2) in CAR_HANGUL:
            add("car", m.start(), m.end(), "차량번호 꼴")
    for rx in BIRTH:
        for m in rx.finditer(text):
            add("birth", m.start(1), m.end(1), "생년월일", squeezed=False)
    for m in ADDRESS.finditer(text):
        add("address", m.start(), m.end(), "주소 꼴", squeezed=False)
    return hits


def address_display(text: str) -> str:
    """주소는 시·도만 남기고 나머지를 가린다."""
    m = re.match(rf"({_SIDO})", text)
    head = m.group(1) if m else ""
    return (head + " " if head else "") + "***"


def mask_chars(text: str) -> str:
    """숫자·글자는 *, 구분 기호는 그대로 (예: 010-0000-1234 → ***-****-****)."""
    return "".join(ch if ch in "-.,() :" else "*" for ch in text)
