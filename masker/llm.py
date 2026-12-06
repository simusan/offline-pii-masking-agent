"""Qwen 로컬 LLM으로 애매한 이름 후보를 판단한다. 인터넷을 쓰지 않는다.

백엔드
- llama  : llama-cpp-python으로 GGUF 파일을 직접 읽는다 (exe에 넣기 좋음)
- ollama : 같은 PC의 Ollama(127.0.0.1)에 묻는다 (개발·시험용)
- none   : 판단하지 않는다 → 후보는 '확인할 후보'로 남는다
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path

SYSTEM = """너는 한국어 법률 문서에서 사람 이름을 찾아내는 판정기다.
각 후보가 그 문장에서 실제 사람(성+이름, 이름만, 또는 호칭 앞의 성)을 가리키면 '이름', 아니면 '아님', 판단이 어려우면 '모름'.
'아님'인 경우: 가게·회사 이름의 일부, 역할을 뜻하는 말(임차인·원고·전차인 등), 법률·건축 용어, 보통 낱말, 더 긴 낱말의 조각.
예시:
- 후보 '김민수', 문장 '김민수 변호사가 출석하였다' → 이름
- 후보 '박', 문장 '박 과장님께 서류를 전달했다' → 이름
- 후보 '대성', 문장 '대성기계상사 대표에게 연락했다' → 아님 (상호의 일부)
- 후보 '임차인', 문장 '임차인은 보증금을 돌려받지 못했다' → 아님 (역할을 뜻하는 말)
- 후보 '정기결', 문장 '정기결제를 해지했다' → 아님 (낱말 조각)"""

SCHEMA = {
    "type": "object",
    "properties": {
        "results": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"id": {"type": "integer"}, "label": {"type": "string", "enum": ["이름", "아님", "모름"]}},
                "required": ["id", "label"],
            },
        }
    },
    "required": ["results"],
}

DEFAULT_MODEL_NAME = "Qwen3-4B-Q4_K_M.gguf"


@dataclass
class Verdict:
    label: str  # 이름 / 아님 / 모름
    by: str


def _prompt(items: list[dict]) -> list[dict]:
    body = "\n".join(json.dumps({"id": i["id"], "후보": i["cand"], "문장": i["ctx"]}, ensure_ascii=False) for i in items)
    return [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": f"후보 목록:\n{body}\nJSON으로만 답하라. /no_think"},
    ]


def _parse(content: str, ids: list[int]) -> dict[int, str]:
    try:
        data = json.loads(content)
        res = {int(r["id"]): r["label"] for r in data.get("results", []) if r.get("label") in ("이름", "아님", "모름")}
    except Exception:
        res = {}
    return {i: res.get(i, "모름") for i in ids}


class Judge:
    name = "none"
    available = False

    def judge(self, items: list[dict]) -> dict[int, Verdict]:
        return {}


class NullJudge(Judge):
    pass


class LlamaJudge(Judge):
    name = "llama"

    def __init__(self, model_path: str, threads: int | None = None):
        from llama_cpp import Llama, LlamaRAMCache

        self.path = model_path
        self.llm = Llama(model_path=model_path, n_ctx=4096, n_threads=threads or max(1, (os.cpu_count() or 2)),
                         verbose=False, seed=0)
        self.llm.set_cache(LlamaRAMCache(capacity_bytes=512 << 20))  # 같은 지시문 앞부분은 다시 계산하지 않음
        self.available = True

    def _ask(self, items: list[dict]) -> dict[int, str]:
        r = self.llm.create_chat_completion(
            messages=_prompt(items), temperature=0, max_tokens=40 + 16 * len(items),
            response_format={"type": "json_object", "schema": SCHEMA},
        )
        return _parse(r["choices"][0]["message"]["content"], [i["id"] for i in items])

    def judge(self, items: list[dict]) -> dict[int, Verdict]:
        out = {}
        for k in range(0, len(items), 8):
            batch = items[k:k + 8]
            for i, lab in self._ask(batch).items():
                out[i] = Verdict(lab, "Qwen")
        return out


class OllamaJudge(Judge):
    name = "ollama"

    def __init__(self, model: str = "qwen3:4b", host: str = "http://127.0.0.1:11434"):
        if not host.startswith(("http://127.0.0.1", "http://localhost")):
            raise ValueError("오프라인 원칙: Ollama는 이 PC(127.0.0.1)만 쓸 수 있습니다")
        self.model, self.host = model, host
        try:
            urllib.request.urlopen(f"{host}/api/tags", timeout=2).read()
            self.available = True
        except Exception:
            self.available = False

    def judge(self, items: list[dict]) -> dict[int, Verdict]:
        out = {}
        for k in range(0, len(items), 8):
            batch = items[k:k + 8]
            req = {"model": self.model, "messages": _prompt(batch), "stream": False, "format": SCHEMA,
                   "options": {"temperature": 0, "seed": 0}, "think": False}
            r = urllib.request.Request(f"{self.host}/api/chat", data=json.dumps(req).encode(),
                                       headers={"Content-Type": "application/json"})
            content = json.loads(urllib.request.urlopen(r, timeout=300).read())["message"]["content"]
            for i, lab in _parse(content, [x["id"] for x in batch]).items():
                out[i] = Verdict(lab, "Qwen")
        return out


def find_model() -> str | None:
    """MASKER_MODEL 환경 변수 → 실행 파일 옆 models/ → 저장소 models/ 순서로 GGUF를 찾는다."""
    env = os.environ.get("MASKER_MODEL")
    if env and Path(env).is_file():
        return env
    roots = [Path(sys.executable).resolve().parent, Path(__file__).resolve().parent.parent, Path.cwd()]
    for r in roots:
        d = r / "models"
        if (d / DEFAULT_MODEL_NAME).is_file():
            return str(d / DEFAULT_MODEL_NAME)
        ggufs = sorted(d.glob("*.gguf")) if d.is_dir() else []
        if ggufs:
            return str(ggufs[0])
    return None


def make_judge(spec: str = "auto") -> Judge:
    """spec: auto | none | llama:경로.gguf | ollama:모델이름"""
    if spec == "none":
        return NullJudge()
    if spec.startswith("ollama"):
        _, _, model = spec.partition(":")
        return OllamaJudge(model or "qwen3:4b")
    path = spec.partition(":")[2] if spec.startswith("llama:") else find_model()
    if not path:
        return NullJudge()
    try:
        t = time.time()
        j = LlamaJudge(path)
        print(f"Qwen 모델 읽음: {Path(path).name} ({time.time() - t:.1f}초)", file=sys.stderr)
        return j
    except Exception as e:  # llama-cpp-python 없음 등
        print(f"Qwen 모델을 쓸 수 없음: {e}", file=sys.stderr)
        return NullJudge()
