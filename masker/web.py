"""확인 화면: 이 PC(127.0.0.1)에서만 열리는 작은 웹 화면.

파일을 끌어다 놓기 → 찾기 → 사건 인물 명단·확인 목록 체크 → 내보내기 → 결과 받기.
다른 프로그램이 화면을 몰래 부르지 못하게, 실행할 때마다 만든 열쇠(token)가 있어야 응답한다.
"""
from __future__ import annotations

import json
import os
import secrets
import shutil
import sys
import tempfile
import threading
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import __version__, exceptions
from .agent import KIND_LABEL, Session, scan
from .llm import Judge, make_judge
from .reader import Ocr, supported
from .redact import export

STATIC = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent)) / "masker" / "static"
if not STATIC.is_dir():
    STATIC = Path(__file__).resolve().parent / "static"


class State:
    def __init__(self, llm: str):
        self.token = secrets.token_urlsafe(16)
        self.work = Path(tempfile.mkdtemp(prefix="masker_"))
        self.llm_spec = llm
        self.judge: Judge | None = None
        self.session: Session | None = None
        self.status = {"busy": False, "log": [], "error": None}
        self.report = None
        self.changes = {"checked": 0, "unchecked": 0}
        self.lock = threading.Lock()

    def get_judge(self) -> Judge:
        if self.judge is None:
            self.judge = make_judge(self.llm_spec)
        return self.judge

    def cleanup(self):
        shutil.rmtree(self.work, ignore_errors=True)


def make_handler(st: State):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):  # 문서 이름이 화면 밖 로그에 남지 않게
            pass

        def _send(self, code: int, body: bytes, ctype: str = "application/json; charset=utf-8", extra=None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, code=200):
            self._send(code, json.dumps(obj, ensure_ascii=False).encode())

        def _host_ok(self) -> bool:
            # 다른 사이트가 주소 이름을 바꿔 이 화면을 부르는 공격(DNS rebinding) 막기
            host = (self.headers.get("Host") or "").split(":")[0]
            if host not in ("127.0.0.1", "localhost"):
                self._json({"error": "이 PC에서만 열 수 있습니다"}, 403)
                return False
            return True

        def _authed(self) -> bool:
            if not self._host_ok():
                return False
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            tok = self.headers.get("X-Token") or (q.get("t") or [""])[0]
            if not secrets.compare_digest(tok, st.token):
                self._json({"error": "열쇠가 맞지 않습니다"}, 403)
                return False
            return True

        def _body(self) -> bytes:
            n = int(self.headers.get("Content-Length") or 0)
            return self.rfile.read(n) if n else b""

        def do_GET(self):
            url = urllib.parse.urlparse(self.path)
            if url.path == "/":
                if not self._host_ok():
                    return
                html = (STATIC / "index.html").read_text(encoding="utf-8")
                html = html.replace("__TOKEN__", st.token).replace("__VERSION__", __version__)
                return self._send(200, html.encode(), "text/html; charset=utf-8")
            if not self._authed():
                return
            if url.path == "/api/status":
                return self._json({**st.status, "has_session": st.session is not None})
            if url.path == "/api/session":
                if not st.session:
                    return self._json({"error": "아직 찾은 결과가 없습니다"}, 404)
                d = st.session.to_dict()
                d["kind_label"] = KIND_LABEL
                for it in d["items"]:
                    it.pop("occurrences", None)
                return self._json(d)
            if url.path == "/api/download":
                name = urllib.parse.parse_qs(url.query).get("name", [""])[0]
                f = (st.work / "out" / Path(name).name)
                if not f.is_file():
                    return self._json({"error": "파일 없음"}, 404)
                disp = "attachment; filename*=UTF-8''" + urllib.parse.quote(f.name)
                return self._send(200, f.read_bytes(), "application/pdf", {"Content-Disposition": disp})
            self._json({"error": "없는 주소"}, 404)

        def do_POST(self):
            if not self._authed():
                return
            url = urllib.parse.urlparse(self.path)
            if url.path == "/api/upload":
                name = Path(urllib.parse.unquote(self.headers.get("X-Filename", "file"))).name
                if not supported(Path(name)):
                    return self._json({"error": f"지원하지 않는 형식: {name}"}, 400)
                d = st.work / "in"
                d.mkdir(exist_ok=True)
                (d / name).write_bytes(self._body())
                return self._json({"ok": True, "name": name})
            if url.path == "/api/reset":
                shutil.rmtree(st.work / "in", ignore_errors=True)
                shutil.rmtree(st.work / "out", ignore_errors=True)
                st.session, st.report = None, None
                st.changes = {"checked": 0, "unchecked": 0}
                return self._json({"ok": True})
            if url.path == "/api/scan":
                body = json.loads(self._body() or b"{}")
                paths = body.get("paths") or [str(st.work / "in")]
                if st.status["busy"]:
                    return self._json({"error": "이미 찾는 중입니다"}, 409)
                st.status = {"busy": True, "log": [], "error": None}

                def run():
                    try:
                        log = st.status["log"]
                        log.append("Qwen 모델 준비 중…")
                        judge = st.get_judge()
                        log.append("Qwen 사용" if judge.available else "Qwen 없음 — 규칙만 사용")
                        st.session = scan(paths, judge=judge, ocr=Ocr(), progress=log.append)
                        st.changes = {"checked": 0, "unchecked": 0}
                        log.append("완료")
                    except Exception as e:
                        st.status["error"] = str(e)
                    finally:
                        st.status["busy"] = False

                threading.Thread(target=run, daemon=True).start()
                return self._json({"ok": True})
            if url.path == "/api/toggle":
                body = json.loads(self._body())
                for it in st.session.items if st.session else []:
                    if it.id == body["id"]:
                        new = bool(body["checked"])
                        if new != it.checked:
                            st.changes["checked" if new else "unchecked"] += 1
                        it.checked = new
                return self._json({"ok": True})
            if url.path == "/api/exclude":
                body = json.loads(self._body())
                for it in st.session.items if st.session else []:
                    if it.id == body["id"]:
                        exceptions.add(it.text)
                        if it.checked:
                            st.changes["unchecked"] += 1
                        it.checked, it.group = False, "low"
                        it.reasons.append("'늘 제외' 목록")
                return self._json({"ok": True})
            if url.path == "/api/export":
                if not st.session:
                    return self._json({"error": "먼저 찾기를 하세요"}, 400)
                body = json.loads(self._body() or b"{}")
                out = st.work / "out"
                shutil.rmtree(out, ignore_errors=True)
                rep = export(st.session, out, force=bool(body.get("force")), changes=st.changes)
                if body.get("copy_to"):
                    dst = Path(body["copy_to"]).expanduser()
                    dst.mkdir(parents=True, exist_ok=True)
                    for f in rep["files"]:
                        if f["out"]:
                            shutil.copy2(f["out"], dst / Path(f["out"]).name)
                    rep["copied_to"] = str(dst)
                for f in rep["files"]:
                    f["name"] = Path(f["out"]).name if f["out"] else None
                    f.pop("out", None)
                st.report = rep
                return self._json(rep)
            self._json({"error": "없는 주소"}, 404)

    return H


def serve(port: int = 8765, llm: str = "auto", open_browser: bool = True) -> None:
    st = State(llm)
    httpd = ThreadingHTTPServer(("127.0.0.1", port), make_handler(st))
    url = f"http://127.0.0.1:{port}/"
    print(f"확인 화면: {url}  (이 PC에서만 열립니다. 끝내려면 Ctrl+C)")
    if open_browser and not os.environ.get("MASKER_NO_BROWSER"):
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        st.cleanup()
