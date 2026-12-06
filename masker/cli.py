"""명령줄.

  masker                       확인 화면 열기 (exe를 두 번 누르면 이것)
  masker serve [--port 8765]   확인 화면 열기
  masker scan 경로… --review review.json   찾기만 하고 확인 목록을 파일로 저장
  masker export review.json --out 폴더       확인 목록(체크 상태)대로 가리고 내보내기
  masker run 경로… --out 폴더                찾기 → 목록 보여 주기 → y를 눌러야 내보내기
"""
from __future__ import annotations

import argparse
import sys

from . import __version__


def _print_report(rep: dict) -> int:
    if rep.get("reason"):
        print("막힘:", rep["reason"])
    for f in rep["files"]:
        mark = {"ok": "완료", "blocked": "막힘(파일 지움)", "kept_with_leaks": "새는 곳 있음(남김)"}[f["status"]]
        print(f"  {f['file']}: {mark} · 가린 곳 {f['masked']}" + (f" → {f['out']}" if f["out"] else ""))
        for lk in f["leaks"]:
            print(f"     {lk['page']}쪽 {lk['how']}: {lk['kind']} {lk['what']}")
    return 1 if rep["blocked"] else 0


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    argv = sys.argv[1:] if argv is None else argv
    ap = argparse.ArgumentParser(prog="masker", description=f"오프라인 개인정보 마스킹 에이전트 v{__version__}")
    ap.add_argument("--llm", default="auto", help="auto | none | llama:모델.gguf | ollama:모델이름")
    sub = ap.add_subparsers(dest="cmd")
    s = sub.add_parser("serve", help="확인 화면 열기")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--no-browser", action="store_true")
    s = sub.add_parser("scan", help="찾기만 하고 확인 목록 저장")
    s.add_argument("paths", nargs="+")
    s.add_argument("--review", default="review.json")
    s = sub.add_parser("export", help="확인 목록대로 가리고 내보내기")
    s.add_argument("review")
    s.add_argument("--out", required=True)
    s.add_argument("--force", action="store_true", help="새는 곳이 있어도 파일을 남김 (위험)")
    s = sub.add_parser("run", help="찾기 → 확인 → 내보내기")
    s.add_argument("paths", nargs="+")
    s.add_argument("--out", required=True)
    args = ap.parse_args(argv)

    if args.cmd in (None, "serve"):
        from .web import serve

        serve(port=getattr(args, "port", 8765), llm=args.llm, open_browser=not getattr(args, "no_browser", False))
        return 0

    from .agent import Session, scan, summary
    from .llm import make_judge
    from .redact import export

    if args.cmd == "scan":
        sess = scan(args.paths, judge=make_judge(args.llm))
        sess.save(args.review)
        print(summary(sess))
        print(f"\n확인 목록 저장: {args.review}  (사건 글자가 들어 있으니 다 쓰면 지우세요)")
        print("체크를 바꾸려면 파일의 \"checked\" 값을 고친 뒤 export 하세요.")
        return 0
    if args.cmd == "export":
        sess = Session.load(args.review)
        return _print_report(export(sess, args.out, force=args.force))
    if args.cmd == "run":
        sess = scan(args.paths, judge=make_judge(args.llm))
        print(summary(sess))
        ans = input("\n미리 체크된 것만 가려서 내보낼까요? 바꿀 것이 있으면 n 후 'scan' + 'export'나 화면을 쓰세요 [y/N] ")
        if ans.strip().lower() != "y":
            print("내보내지 않았습니다.")
            return 1
        return _print_report(export(sess, args.out))
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
