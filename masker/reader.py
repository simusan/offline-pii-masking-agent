"""PDF·그림 파일을 읽어 줄 단위 글자와 글자별 상자로 바꾼다.

- 글자층이 있는 쪽: PDF 글자를 그대로 읽는다.
- 글자층이 없는 쪽(스캔·사진): Tesseract로 글자 인식(OCR)을 한다. 없으면 'needs_ocr'로 표시한다.
"""
from __future__ import annotations

import io
import os
import shutil
import sys
from pathlib import Path

import pymupdf

from .model import Box, Line, PageInfo, normalize

PDF_EXT = {".pdf"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp"}
OCR_DPI = 300
MIN_TEXT_CHARS = 15


def supported(path: Path) -> bool:
    return path.suffix.lower() in PDF_EXT | IMAGE_EXT


def collect_files(paths: list[str]) -> list[Path]:
    out: list[Path] = []
    for p in paths:
        p = Path(p)
        if p.is_dir():
            out += sorted(f for f in p.rglob("*") if f.is_file() and supported(f))
        elif p.is_file():
            out.append(p)
    return out


def open_document(path: Path) -> pymupdf.Document:
    """PDF는 그대로, 그림 파일은 한 쪽짜리 PDF로 바꿔 연다."""
    if path.suffix.lower() in IMAGE_EXT:
        img = pymupdf.open(path)
        pdf_bytes = img.convert_to_pdf()
        img.close()
        return pymupdf.open("pdf", pdf_bytes)
    doc = pymupdf.open(path)
    if doc.needs_pass:
        raise ValueError("암호가 걸린 PDF")
    return doc


# ---------------------------------------------------------------------------
# OCR (Tesseract)
# ---------------------------------------------------------------------------

def find_tesseract() -> str | None:
    """앱 폴더의 tesseract/ → 환경 변수 → PATH 순서로 찾는다."""
    candidates = []
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    exe_dir = Path(sys.executable).resolve().parent
    for root in (exe_dir, base):
        candidates += [root / "tesseract" / "tesseract.exe", root / "tesseract" / "tesseract"]
    if os.environ.get("TESSERACT_CMD"):
        candidates.insert(0, Path(os.environ["TESSERACT_CMD"]))
    for c in candidates:
        if c.is_file():
            return str(c)
    w = shutil.which("tesseract")
    if w:
        return w
    win = Path("C:/Program Files/Tesseract-OCR/tesseract.exe")
    return str(win) if win.is_file() else None


def _otsu(hist: list[int]) -> int:
    total = sum(hist)
    sum_all = sum(i * h for i, h in enumerate(hist))
    w_b = sum_b = 0
    best, thr = -1.0, 128
    for t in range(256):
        w_b += hist[t]
        if w_b == 0:
            continue
        w_f = total - w_b
        if w_f == 0:
            break
        sum_b += t * hist[t]
        m_b, m_f = sum_b / w_b, (sum_all - sum_b) / w_f
        between = w_b * w_f * (m_b - m_f) ** 2
        if between > best:
            best, thr = between, t
    return thr


def preprocess(img):
    """점 잡음을 지우고 흑백으로 (스캔·팩스 품질 보정)."""
    from PIL import ImageFilter

    g = img.convert("L").filter(ImageFilter.MedianFilter(3))
    thr = _otsu(g.histogram())
    return g.point(lambda v: 255 if v > thr else 0)


class Ocr:
    def __init__(self, lang: str = "kor", cmd: str | None = None):
        import pytesseract

        self.pt = pytesseract
        self.cmd = cmd or find_tesseract()
        if self.cmd:
            pytesseract.pytesseract.tesseract_cmd = self.cmd
        self.lang = lang

    @property
    def available(self) -> bool:
        if not self.cmd:
            return False
        try:
            return self.lang.split("+")[0] in self.pt.get_languages(config="")
        except Exception:
            return False

    def page_image(self, page: pymupdf.Page):
        from PIL import Image

        pix = page.get_pixmap(dpi=OCR_DPI)
        return Image.open(io.BytesIO(pix.tobytes("png")))

    def read(self, page: pymupdf.Page) -> list[tuple[str, list[Box]]]:
        """쪽을 읽어 (줄 글자, 글자별 상자) 목록을 돌려준다. 상자는 PDF 좌표."""
        img = preprocess(self.page_image(page))
        scale = page.rect.width / img.width
        data = self.pt.image_to_data(img, lang=self.lang, config="--psm 4", output_type=self.pt.Output.DICT)
        lines: dict[tuple, list[tuple[str, Box]]] = {}
        for i, word in enumerate(data["text"]):
            word = (word or "").strip()
            if not word or float(data["conf"][i]) < 0:
                continue
            key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
            x, y, w, h = data["left"][i], data["top"][i], data["width"][i], data["height"][i]
            box = (x * scale, y * scale, (x + w) * scale, (y + h) * scale)
            lines.setdefault(key, []).append((word, box))
        out = []
        for key in sorted(lines, key=lambda k: (lines[k][0][1][1], k)):
            text, boxes = "", []
            prev_x1 = None
            hs = sorted(b[3] - b[1] for _, b in lines[key])
            h = max(hs[len(hs) // 2], 1.0)  # 줄의 가운데 글자 높이
            for word, (x0, y0, x1, y1) in sorted(lines[key], key=lambda wb: wb[1][0]):
                # 한글은 글자마다 낱말로 쪼개져 나오므로, 틈이 글자 높이의 0.8배보다 좁으면 붙인다
                if text and (prev_x1 is None or x0 - prev_x1 > 0.8 * h):
                    text += " "
                    boxes.append((boxes[-1][2], y0, x0, y1) if boxes else (x0, y0, x0, y1))
                prev_x1 = x1
                step = (x1 - x0) / max(len(word), 1)  # 낱말 상자를 글자 수로 나눔 (근사)
                for j, _ in enumerate(word):
                    boxes.append((x0 + j * step, y0, x0 + (j + 1) * step, y1))
                text += word
            out.append((normalize(text), boxes))
        return out

    def page_text(self, page: pymupdf.Page) -> str:
        img = preprocess(self.page_image(page))
        return normalize(self.pt.image_to_string(img, lang=self.lang, config="--psm 4"))


# ---------------------------------------------------------------------------
# 글자층 읽기
# ---------------------------------------------------------------------------

def text_lines(page: pymupdf.Page) -> list[tuple[str, list[Box]]]:
    """PDF 글자층을 줄 단위로. 글자 사이가 벌어져 있으면 빈칸을 넣는다."""
    out = []
    raw = page.get_text("rawdict", flags=pymupdf.TEXT_PRESERVE_WHITESPACE)
    for block in raw.get("blocks", []):
        for line in block.get("lines", []):
            chars = [(c["c"], tuple(c["bbox"])) for sp in line["spans"] for c in sp["chars"]]
            if not chars:
                continue
            text, boxes = "", []
            prev = None
            for ch, box in chars:
                if prev is not None and not ch.isspace() and not text.endswith(" "):
                    h = max(box[3] - box[1], 1.0)
                    if box[0] - prev[2] > 0.35 * h:
                        text += " "
                        boxes.append((prev[2], box[1], box[0], box[3]))
                text += ch
                boxes.append(box)
                prev = box
            text = normalize(text)
            if text.strip():
                out.append((text, boxes))
    return out


def read_document(path: Path, ocr: Ocr | None, key: str | None = None) -> tuple[list[Line], list[PageInfo]]:
    """key: 결과에 쓸 파일 이름 (같은 이름의 파일이 여러 폴더에 있을 때 구분용)."""
    name = key or path.name
    lines: list[Line] = []
    pages: list[PageInfo] = []
    doc = open_document(path)
    try:
        for pno, page in enumerate(doc):
            tl = text_lines(page)
            n_chars = sum(len(t.replace(" ", "")) for t, _ in tl)
            if n_chars >= MIN_TEXT_CHARS or not page.get_images():
                src = "text" if n_chars else "empty"
                got = tl
            elif ocr is not None and ocr.available:
                src, got = "ocr", ocr.read(page)
            else:
                src, got = "needs_ocr", tl
            pages.append(PageInfo(name, pno, src))
            for i, (t, b) in enumerate(got):
                lines.append(Line(name, pno, i, t, b, "ocr" if src == "ocr" else "text"))
    finally:
        doc.close()
    return lines, pages
