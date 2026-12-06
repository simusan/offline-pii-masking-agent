"""공용 자료 구조."""
from __future__ import annotations

from dataclasses import dataclass, field

Box = tuple[float, float, float, float]  # x0, y0, x1, y1 (PDF 좌표)

# 한 글자를 같은 길이 한 글자로만 바꾼다 (글자 위치 = 상자 위치가 어긋나지 않게)
_CHAR_MAP = {
    " ": " ", "　": " ", " ": " ", " ": " ", " ": " ", " ": " ",
    "‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", "−": "-", "―": "-",
    "－": "-", "：": ":", "（": "(", "）": ")", "，": ",", "．": ".",
}
_CHAR_MAP.update({chr(0xFF10 + i): str(i) for i in range(10)})
_TABLE = str.maketrans(_CHAR_MAP)


def normalize(text: str) -> str:
    """글자 수를 그대로 둔 채 공백·하이픈·전각 숫자를 보통 꼴로."""
    return text.translate(_TABLE)


@dataclass
class Line:
    file: str
    page: int
    idx: int
    text: str
    boxes: list[Box]
    source: str  # 'text' | 'ocr'

    def rect(self, start: int, end: int) -> Box:
        bs = [b for b in self.boxes[start:end] if b[2] > b[0]]
        if not bs:
            bs = self.boxes[start:end]
        return (min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs))


@dataclass
class PageInfo:
    file: str
    page: int
    source: str  # 'text' | 'ocr' | 'needs_ocr' | 'empty'
    note: str = ""


@dataclass
class Occurrence:
    file: str
    page: int
    line: int
    start: int
    end: int
    rect: tuple = ()      # 가릴 상자 (PDF 좌표)
    source: str = "text"  # text | ocr

    def key(self) -> tuple:
        return (self.file, self.page, self.line, self.start, self.end)


@dataclass
class Item:
    """확인 목록의 한 줄: 같은 종류·같은 글자는 한 항목으로 묶는다."""
    id: str
    kind: str          # name / rrn / phone / account / card / email / car / birth / address
    text: str
    display: str = ""
    group: str = "mask"  # mask(가릴 것) / review(확인할 후보) / low(가능성 낮음)
    checked: bool = True
    reasons: list[str] = field(default_factory=list)
    role: str = ""       # 사건 인물 명단의 역할 (원고·피고 …)
    occurrences: list[Occurrence] = field(default_factory=list)
    contexts: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "id": self.id, "kind": self.kind, "text": self.text, "display": self.display,
            "group": self.group, "checked": self.checked, "reasons": self.reasons, "role": self.role,
            "count": len(self.occurrences), "contexts": self.contexts[:3],
            "occurrences": [o.__dict__ for o in self.occurrences],
        }

    @staticmethod
    def from_dict(d: dict) -> "Item":
        it = Item(id=d["id"], kind=d["kind"], text=d["text"], display=d.get("display", ""),
                  group=d.get("group", "mask"), checked=bool(d.get("checked", True)),
                  reasons=list(d.get("reasons", [])), role=d.get("role", ""),
                  contexts=list(d.get("contexts", [])))
        it.occurrences = [Occurrence(**o) for o in d.get("occurrences", [])]
        return it
