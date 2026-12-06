# PyInstaller 설정: Windows 설치형 폴더(onedir)로 만든다.
# 한 파일 exe는 켤 때마다 수백 MB를 임시 폴더에 풀어 느리므로 쓰지 않는다.
#   pyinstaller masker.spec
# 결과: dist/offline-masker/offline-masker.exe
# 실행 전 같은 폴더에 models/Qwen3-4B-Q4_K_M.gguf, (선택) tesseract/ 를 둔다.
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

datas = [("masker/static", "masker/static")] + collect_data_files("llama_cpp")
binaries = collect_dynamic_libs("llama_cpp")

a = Analysis(["app.py"], pathex=["."], binaries=binaries, datas=datas,
             hiddenimports=["pymupdf", "pytesseract", "PIL"], excludes=["tkinter", "matplotlib", "numpy.tests"])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="offline-masker", console=True)
coll = COLLECT(exe, a.binaries, a.datas, name="offline-masker")
