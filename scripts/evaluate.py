"""가상 시험 문서로 정확도를 잰다.

사람이 아무것도 바꾸지 않고 내보낼 때(미리 체크된 것만 가림)를 기준으로:
- 가림     : 정답 개인정보가 미리 체크돼 가려짐
- 목록만   : 확인 목록에는 떴지만 체크 안 됨 (사람이 보면 막을 수 있음)
- 목록 밖  : 목록에도 없음 (놓침 — 가장 위험)
- 잘못 가림: 가리면 안 되는 말이 미리 체크됨
- 새는 곳  : 내보낸 파일을 다시 읽었을 때 정답 개인정보가 남아 있음

실행: python scripts/evaluate.py samples/dev [--llm auto|none|llama:경로|ollama:이름]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pymupdf  # noqa: E402

from masker.agent import scan  # noqa: E402
from masker.llm import make_judge  # noqa: E402
from masker.reader import Ocr  # noqa: E402
from masker.redact import export  # noqa: E402


def key(s: str) -> str:
    return re.sub(r"[^0-9A-Za-z가-힣@.]", "", s)


def same(a: str, b: str) -> bool:
    a, b = key(a), key(b)
    if not a or not b:
        return False
    if a == b:
        return True
    short, long_ = sorted((a, b), key=len)
    return len(short) >= 0.6 * len(long_) and short in long_


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--llm", default="auto")
    args = ap.parse_args()
    folder = Path(args.folder)
    gold = json.loads((folder / "gold.json").read_text(encoding="utf-8"))
    sess = scan([str(folder)], judge=make_judge(args.llm), progress=lambda *a: None)

    rows, tot = [], {"정답": 0, "가림": 0, "목록만": 0, "목록 밖": 0, "잘못 가림": 0, "새는 곳": 0}
    for fname, g in gold.items():
        items = [it for it in sess.items if any(o.file == fname for o in it.occurrences)]
        for m in g["mask"]:
            tot["정답"] += 1
            hit = [it for it in items if it.kind == m["type"] and same(it.text, m["text"])]
            if any(it.checked for it in hit):
                res = "가림"
            elif hit:
                res = "목록만"
            else:
                res = "목록 밖"
            tot[res] += 1
            if res != "가림":
                rows.append(f"  {fname}: {m['type']} '{m['text']}' → {res}")
        for it in items:
            if not it.checked:
                continue
            if not any(it.kind == m["type"] and same(it.text, m["text"]) for m in g["mask"]):
                tot["잘못 가림"] += 1
                rows.append(f"  {fname}: 잘못 가림 {it.kind} '{it.text}' ({', '.join(it.reasons)})")

    with tempfile.TemporaryDirectory() as out:
        rep = export(sess, out, force=True)
        ocr = Ocr()
        for f in rep["files"]:
            if not f["out"]:
                continue
            g = gold.get(f["file"])
            if not g:
                continue
            doc = pymupdf.open(f["out"])
            texts = [key(p.get_text()) for p in doc]
            if g["kind"] != "text" and ocr.available:
                texts += [key(ocr.page_text(p)) for p in doc]
            for m in g["mask"]:
                k = key(m["text"])
                if len(k) >= 2 and any(k in t for t in texts):
                    tot["새는 곳"] += 1
                    rows.append(f"  {f['file']}: 새는 곳 {m['type']} '{m['text']}'")
    print(f"[{folder}] 판단={sess.judge} · {len(sess.pages)}쪽 · 찾기 {sess.seconds.get('total')}초 "
          f"(Qwen {sess.seconds.get('llm')}초)")
    print(" · ".join(f"{k} {v}" for k, v in tot.items()))
    print("\n".join(rows) if rows else "  (틀린 곳 없음)")


if __name__ == "__main__":
    main()
