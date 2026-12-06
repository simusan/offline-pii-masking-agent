"""체크한 항목만 가리고, 결과를 다시 읽어 새는 곳이 없을 때만 내보낸다."""
from __future__ import annotations

import json
import os
import time
from collections import defaultdict
from pathlib import Path

import pymupdf

from . import __version__, rules
from .agent import Session, compact
from .model import normalize
from .reader import Ocr, open_document

FONT = "korea"  # PyMuPDF 내장 한글 글꼴 (Windows에서도 글꼴 파일이 따로 필요 없음)


def _pad(rect, source: str) -> pymupdf.Rect:
    """글자 인식 상자는 근사값이라 넉넉히 덮는다 (가로 0.3배·세로 0.2배 글자 높이)."""
    x0, y0, x1, y1 = rect
    if source == "ocr":
        h = y1 - y0
        return pymupdf.Rect(x0 - 0.3 * h, y0 - 0.2 * h, x1 + 0.3 * h, y1 + 0.2 * h)
    return pymupdf.Rect(x0 - 0.6, y0 - 0.6, x1 + 0.6, y1 + 0.6)


def _draw_label(page: pymupdf.Page, r: pymupdf.Rect, text: str) -> None:
    page.draw_rect(r, color=None, fill=(0.9, 0.9, 0.9), overlay=True)
    fs = max(4.0, min(r.height * 0.8, 12.0))
    while fs > 4 and pymupdf.get_text_length(text, fontname=FONT, fontsize=fs) > r.width + 2:
        fs -= 0.5
    page.insert_text((r.x0 + 0.5, r.y1 - r.height * 0.2), text, fontname=FONT, fontsize=fs, color=(0.2, 0.2, 0.2))


def redact_file(src: Path, dst: Path, occs: list[tuple]) -> None:
    """occs: (page, rect, source, display) 목록."""
    doc = open_document(src)
    by_page = defaultdict(list)
    for pno, rect, source, display in occs:
        by_page[pno].append((_pad(rect, source), display))
    for pno, marks in by_page.items():
        page = doc[pno]
        for r, _ in marks:
            page.add_redact_annot(r, fill=(1, 1, 1))
        # 글자는 지우고, 그림(스캔)은 그 자리 화소를 지우고, 표 선은 남긴다
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_PIXELS, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                              text=pymupdf.PDF_REDACT_TEXT_REMOVE)
        for r, display in marks:
            _draw_label(page, r, display)
    # 작성자·제목 같은 메타데이터, 첨부 파일, 스크립트, 썸네일 제거 (보이지 않는 글자층은 남겨 검사 대상으로 둔다)
    doc.scrub(hidden_text=False, redactions=False, remove_links=True)
    doc.set_metadata({})
    dst.parent.mkdir(parents=True, exist_ok=True)
    doc.save(dst, garbage=4, deflate=True, clean=True)
    doc.close()


def verify_file(path: Path, selected: list, unselected_texts: set[str], ocr_pages: set[int], ocr: Ocr | None) -> list[dict]:
    """내보낸 파일을 다시 읽어 남은 개인정보를 찾는다."""
    leaks = []
    needles = [(it, compact(it.text)) for it in selected if len(compact(it.text)) >= 2]
    doc = pymupdf.open(path)
    try:
        for pno, page in enumerate(doc):
            texts = [("글자층", normalize(page.get_text()))]
            if pno in ocr_pages and ocr is not None and ocr.available:
                texts.append(("다시 읽기(OCR)", ocr.page_text(page)))
            for how, text in texts:
                flat = compact(text)
                for it, nd in needles:
                    if nd in flat:
                        leaks.append({"page": pno + 1, "how": how, "item": it.id, "kind": it.kind, "what": it.display})
                for ln in text.splitlines():
                    for h in rules.find(ln):
                        got = compact(ln[h.start:h.end])
                        if "*" in got or got in unselected_texts:
                            continue
                        leaks.append({"page": pno + 1, "how": how, "item": None, "kind": h.kind,
                                      "what": rules.mask_chars(got)})
    finally:
        doc.close()
    return leaks


def usage_log_path() -> Path:
    base = Path(os.environ.get("MASKER_HOME", Path.home() / ".offline_masker"))
    base.mkdir(parents=True, exist_ok=True)
    return base / "usage.jsonl"


def export(sess: Session, out_dir: str | Path, force: bool = False, ocr: Ocr | None = None,
           changes: dict | None = None) -> dict:
    """체크된 항목을 가려 out_dir에 저장한다. 새는 곳이 있으면 그 파일은 지우고 막는다(force면 남김)."""
    t0 = time.time()
    out_dir = Path(out_dir)
    ocr = ocr or Ocr()
    selected = [it for it in sess.items if it.checked]
    unselected = {compact(it.text) for it in sess.items if not it.checked}
    report = {"files": [], "blocked": False}
    blocked_pages = [p for p in sess.pages if p.source == "needs_ocr"]
    if blocked_pages and not force:
        report["blocked"] = True
        report["reason"] = "글자 인식을 못 한 쪽이 있음: " + ", ".join(f"{p.file} {p.page + 1}쪽" for p in blocked_pages)
        return report
    for key, path in sess.files.items():
        occs = [(o.page, o.rect, o.source, it.display) for it in selected for o in it.occurrences if o.file == key]
        dst = out_dir / (Path(key).stem + "_가림.pdf")
        redact_file(Path(path), dst, occs)
        ocr_pages = {p.page for p in sess.pages if p.file == key and p.source == "ocr"}
        sel_here = [it for it in selected if any(o.file == key for o in it.occurrences)]
        leaks = verify_file(dst, sel_here, unselected, ocr_pages, ocr)
        status = "ok"
        if leaks:
            status = "kept_with_leaks" if force else "blocked"
            if not force:
                dst.unlink(missing_ok=True)
                report["blocked"] = True
        report["files"].append({"file": key, "out": str(dst) if status != "blocked" else None,
                                "status": status, "masked": len(occs), "leaks": leaks})
    report["seconds"] = round(time.time() - t0, 1)

    # 사용 기록: 숫자만 남긴다 (문서 글자·이름·파일 이름 없음)
    ch = changes or {}
    rec = {
        "t": time.strftime("%Y-%m-%dT%H:%M:%S"), "version": __version__, "judge": sess.judge,
        "files": len(sess.files), "pages": len(sess.pages), "ocr_pages": sum(p.source == "ocr" for p in sess.pages),
        "items": len(sess.items), "checked": len(selected),
        "unchecked_by_user": ch.get("unchecked", 0), "checked_by_user": ch.get("checked", 0),
        "masked_places": sum(f["masked"] for f in report["files"]),
        "leaks": sum(len(f["leaks"]) for f in report["files"]), "blocked": report["blocked"], "forced": force,
        "seconds_scan": sess.seconds.get("total"), "seconds_export": report["seconds"],
    }
    with usage_log_path().open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return report
