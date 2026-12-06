"""규칙으로 이름 후보를 찾는다.

high: 칸 이름(원고·성명·예금주 …) 뒤, 대화 보낸 사람, 이름 + 직함 → 미리 체크
mid : 성 + 호칭('염 기사님'), 문장 속 성+이름 꼴 → Qwen이 판단
low : 이름 꼴이지만 낱말일 가능성이 큰 것 → 목록에만 올림 (놓침 후보)
"""
from __future__ import annotations

import re

from .lexicon import (
    BUSINESS_SUFFIXES, NEXT_FIELD, NOT_NAMES, PARTICLES, ROLE_LABELS, SURNAMES_1, SURNAMES_2, TITLES,
)
from .rules import Hit

HANGUL_RUN = re.compile(r"[가-힣]+")
_LABELS = sorted(ROLE_LABELS, key=len, reverse=True)
_LABEL_RX = [(lab, re.compile(r"\s*".join(map(re.escape, lab)))) for lab in _LABELS]
_TITLES = sorted(TITLES, key=len, reverse=True)
_PARTICLES = sorted(PARTICLES, key=len, reverse=True)
_PARTICLE_SET = set(PARTICLES)
# '전 대표', '위 과장'처럼 성이 아니라 꾸밈말인 한 글자
NOT_SURNAME_WORD = set("전현위동각본당귀그저해새옛前")
# 이름보다 낱말일 가능성이 큰 끝 글자
WORDY_END = set("인금권료비법부실과팀회청처국물품제적률율액항측점식력감등내외간표건류차증약서시한된할될")
KAKAO_PC = re.compile(r"^\s*\[([^\]]{1,20})\]\s*\[(?:오전|오후)\s*\d{1,2}:\d{2}\]")
KAKAO_MOBILE = re.compile(r"^\s*\d{4}년\s*\d{1,2}월\s*\d{1,2}일\s*(?:오전|오후)\s*\d{1,2}:\d{2},\s*([^:]{1,20}?)\s*:")


def has_surname(name: str) -> bool:
    return name[:2] in SURNAMES_2 or name[:1] in SURNAMES_1


def looks_like_name(name: str) -> bool:
    if not (2 <= len(name) <= 4) or not has_surname(name):
        return False
    if name in NOT_NAMES:
        return False
    if len(name) == 4 and name[:2] not in SURNAMES_2:
        return False
    if name[-1] in _PARTICLE_SET and len(name) == 2:
        return False
    return True


def is_business(run: str, after: str = "") -> bool:
    """'승철인테리어', '승철 인테리어'처럼 상호 끝말이 붙어 있으면 상호로 본다."""
    sufs = [s for s in BUSINESS_SUFFIXES if s != "점"]
    if any(suf in run[2:] for suf in sufs):
        return True
    nxt = re.match(r"\s?([가-힣]+)", after)
    return bool(nxt and any(nxt.group(1).startswith(suf) for suf in sufs))


def strip_particle(run: str) -> tuple[str, str]:
    for p in _PARTICLES:
        if run.endswith(p) and len(run) - len(p) >= 2:
            return run[: -len(p)], p
    return run, ""


def _name_from_run(run: str) -> str | None:
    """칸 이름 바로 뒤의 한글 덩어리에서 이름만 떼어 낸다."""
    if not run:
        return None
    for f in NEXT_FIELD:  # '임하늘상호푸른꽃집' → '임하늘'
        pos = run.find(f, 2)
        if 2 <= pos <= 4:
            return run[:pos]
    if any(suf in run for suf in BUSINESS_SUFFIXES if len(suf) >= 2) or run.startswith(("주식회사", "유한회사")):
        return None
    for t in _TITLES:  # '도지안팀장은' → '도지안' (직함 뒤가 끝이거나 조사일 때만: '소송대리인'은 아님)
        if len(t) >= 2:
            pos = run.find(t, 2)
            tail = run[pos + len(t):] if pos >= 0 else ""
            if 2 <= pos <= 4 and (not tail or tail in _PARTICLE_SET):
                return run[:pos]
    if len(run) <= 4:
        name, p = strip_particle(run)
        return name if (p or len(run) <= 3 or run[:2] in SURNAMES_2) else run[:3]
    name, p = strip_particle(run)
    if p and len(name) <= 4:
        return name
    return None


def _prefix_ok(text: str, s: int) -> bool:
    """칸 이름 앞이 낱말 경계이거나, 다른 칸 이름('임차인'+'성명')일 때만."""
    if s == 0 or not ("가" <= text[s - 1] <= "힣"):
        return True
    m = re.search(r"[가-힣]+$", text[:s])
    prev = m.group(0) if m else ""
    return any(prev.endswith(lab) for lab in ROLE_LABELS)


def label_hits(text: str) -> list[Hit]:
    hits: list[Hit] = []
    taken: list[tuple[int, int]] = []
    for lab, rx in _LABEL_RX:
        for m in rx.finditer(text):
            if any(not (m.end() <= a or m.start() >= b) for a, b in taken):
                continue
            if not _prefix_ok(text, m.start()):
                continue
            taken.append((m.start(), m.end()))
            rest = text[m.end():]
            gap = re.match(r"\s*[:：]?\s*", rest).end()
            if any(rest[gap:].startswith(lab2) for lab2 in ROLE_LABELS):
                continue  # '임대인' 바로 뒤에 '성명' 같은 다른 칸 이름이 오면 그쪽이 맡는다
            run_m = HANGUL_RUN.match(rest, gap)
            if not run_m:
                continue
            run = run_m.group(0)
            name = _name_from_run(run)
            s = m.end() + gap
            # 글자 인식이 '마현 주연락처'처럼 이름 가운데를 띄운 경우: 다음 덩어리 첫 글자를 붙인다
            nxt = re.match(r" ([가-힣])([가-힣]*)", rest[run_m.end():])
            if name == run and len(run) == 2 and nxt and (not nxt.group(2) or any(nxt.group(2).startswith(f) for f in NEXT_FIELD)):
                joined = run + nxt.group(1)
                if looks_like_name(joined):
                    hits.append(Hit("name", s, s + len(run) + 2, f"'{lab}' 칸 뒤", "high", lab))
                    continue
            if not name or not looks_like_name(name):
                continue
            level = "high" if len(name) >= 3 else "mid"  # 두 글자는 '소속'처럼 낱말일 수 있음
            role = lab
            if lab in ("성명", "이름", "예금주"):
                pm = re.search(r"([가-힣]+?)\s*$", text[: m.start()])
                prev = pm.group(1) if pm else ""
                role = next((r for r in ROLE_LABELS if prev.endswith(r)), lab)
            hits.append(Hit("name", s, s + len(name), f"'{lab}' 칸 뒤", level, role))
    return hits


def title_hits(text: str) -> list[Hit]:
    hits = []
    for m in HANGUL_RUN.finditer(text):
        run, s = m.group(0), m.start()
        after = text[m.end():]
        # 이름 + 빈칸 + 직함
        tm = re.match(r"\s(" + "|".join(map(re.escape, _TITLES)) + r")", after)
        if tm and looks_like_name(run) and not is_business(run, after) and len(run) >= 2:
            if len(run) == 1:
                continue
            hits.append(Hit("name", s, s + len(run), f"이름 + '{tm.group(1)}'", "high"))
            continue
        # 붙어 쓴 이름+직함 ('도지안팀장은')
        for t in _TITLES:
            if len(t) < 2 or run in NOT_NAMES or strip_particle(run)[0] in NOT_NAMES:
                continue
            pos = run.find(t, 2)
            tail = run[pos + len(t):] if pos >= 0 else ""
            if 2 <= pos <= 4 and (not tail or tail in _PARTICLE_SET) and looks_like_name(run[:pos]) \
                    and (s == 0 or not ("가" <= text[s - 1] <= "힣")):
                hits.append(Hit("name", s, s + pos, f"이름 + '{t}'", "high"))
                break
        # 성 한 글자 + 빈칸 + 호칭 ('염 기사님', '편 대리라고')
        if len(run) == 1 and tm and tm.group(1) not in ("씨", "님", "군", "양"):
            if run in NOT_SURNAME_WORD:
                hits.append(Hit("name", s, s + 1, f"한 글자 + '{tm.group(1)}' (꾸밈말일 수 있음)", "low"))
            elif run in SURNAMES_1:
                hits.append(Hit("name", s, s + 1, f"성 + '{tm.group(1)}'", "mid"))
    return hits


def chat_hits(text: str) -> list[Hit]:
    hits = []
    for rx in (KAKAO_PC, KAKAO_MOBILE):
        m = rx.match(text)
        if m:
            name = m.group(1).strip()
            s = m.start(1) + (len(m.group(1)) - len(m.group(1).lstrip()))
            level = "high" if looks_like_name(name) else "mid"
            hits.append(Hit("name", s, s + len(name), "대화 보낸 사람", level))
    return hits


def generic_hits(text: str) -> list[Hit]:
    """문장 속 '성+이름(+님·씨)(+조사)' 꼴. 뜻은 Qwen이 판단한다."""
    hits = []
    for m in HANGUL_RUN.finditer(text):
        run, s = m.group(0), m.start()
        name, p = strip_particle(run)
        for hon in ("님", "씨"):
            if name.endswith(hon) and len(name) in (4, 5):
                name = name[:-1]
                break
        if len(name) == 4 and name[:2] not in SURNAMES_2:
            continue
        if len(name) != 3 and not (len(name) == 4 and name[:2] in SURNAMES_2):
            continue
        if not looks_like_name(name):
            continue
        if is_business(run, text[m.end():]):
            hits.append(Hit("name", s, s + len(name), "상호의 일부일 수 있음", "low"))
            continue
        level = "low" if name[-1] in WORDY_END else "mid"
        hits.append(Hit("name", s, s + len(name), "성+이름 꼴" + (" (낱말일 수 있음)" if level == "low" else ""), level))
    return hits


def find(text: str) -> list[Hit]:
    order = {"high": 0, "mid": 1, "low": 2}
    all_hits = label_hits(text) + chat_hits(text) + title_hits(text) + generic_hits(text)
    all_hits.sort(key=lambda h: (order[h.level], h.start))
    out: list[Hit] = []
    for h in all_hits:
        if any(not (h.end <= o.start or h.start >= o.end) for o in out):
            continue
        out.append(h)
    return sorted(out, key=lambda h: h.start)
