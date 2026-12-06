"""Qwen3-4B (GGUF, Q4_K_M, 약 2.5GB)를 models/ 폴더에 받는다. 인터넷은 이때 한 번만 쓴다.

실행: python scripts/download_model.py
모델: https://huggingface.co/Qwen/Qwen3-4B-GGUF (Apache-2.0)
"""
from pathlib import Path

from huggingface_hub import hf_hub_download

ROOT = Path(__file__).resolve().parent.parent
p = hf_hub_download("Qwen/Qwen3-4B-GGUF", "Qwen3-4B-Q4_K_M.gguf", local_dir=ROOT / "models")
print("받음:", p)
