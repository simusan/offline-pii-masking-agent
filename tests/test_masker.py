"""규칙·이름 찾기·가리기·다시 읽기 점검 시험. Qwen 없이 돈다 (가짜 판정기 사용)."""
from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest

from masker import names, rules
from masker.agent import compact, scan
from masker.llm import Judge, Verdict, _parse
from masker.reader import Ocr
from masker.redact import export

ROOT = Path(__file__).resolve().parent.parent
DEV = ROOT / "samples" / "dev"


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    monkeypatch.setenv("MASKER_HOME", str(tmp_path / "home"))


def found(text, kind=None):
    return [(h.kind, text[h.start:h.end]) for h in rules.find(text) if kind in (None, h.kind)]


# --- 번호·주소 ---------------------------------------------------------------

def test_numbers():
    assert found("연락처 010-0000-1234", "phone") == [("phone", "010-0000-1234")]
    assert found("전화 0 1 0- 0000-2468", "phone") == [("phone", "0 1 0- 0000-2468")]  # 스캔 빈칸
    assert found("(750812-1000003)", "rrn") == [("rrn", "750812-1000003")]
    assert found("국민은행 000-00-0000-123", "account") == [("account", "000-00-0000-123")]
    assert found("사건번호 2026-00-0000-123") == []  # 은행 말이 없으면 계좌로 보지 않음
    assert found("승용차(12가3456)", "car") == [("car", "12가3456")]
    assert found("메일 a.b@example.com", "email") == [("email", "a.b@example.com")]


def test_address_glued_and_spaced():
    assert found("주소 서울특별시 가람구 누리로 77, 101동 1203호", "address")[0][1].endswith("1203호")
    assert found("주소서울특별시가람구누리로15", "address") == [("address", "서울특별시가람구누리로15")]
    assert rules.address_display("서울특별시 가람구 누리로 77") == "서울특별시 ***"


def test_squeeze_maps_back():
    s, idx = rules.squeeze("0 1 0- 0000")
    assert s == "010-0000" and idx[0] == 0 and idx[-1] == 10


# --- 이름 ---------------------------------------------------------------------

def names_in(text):
    return {(text[h.start:h.end].replace(" ", ""), h.level) for h in names.find(text)}


def test_party_lines():
    assert ("이영길", "high") in names_in("원   고   이영길 (750812-1000003)")
    assert ("임하늘", "high") in names_in("임차인성명임하늘상호푸른꽃집")      # 붙어 읽힌 서식 줄
    assert ("마현주", "high") in names_in("임대인성명마현 주연락처010")         # 이름 가운데가 띄어 읽힘
    assert ("한도윤", "high") in names_in("원고 소송대리인 변호사 한도윤")
    assert not any(n == "소송" for n, _ in names_in("원고 소송대리인 변호사 한도윤"))


def test_business_and_terms_are_not_names():
    assert names_in("피   고   승철인테리어 대표 마현주") == {("마현주", "high")}
    assert names_in("권리분석 결과 임대주택 전차인의 손해도 함께 발생하였습니다.") == set()
    assert names_in("4. 대성기계상사 및 승철인테리어의 견적서를 비교한다.") <= {("견적서", "low")}


def test_title_and_chat():
    assert ("염", "mid") in names_in("염 기사님 내일 10시에 오신대요")
    assert ("전", "low") in names_in("전 대표 김민수와 통화")   # '전'은 꾸밈말일 수 있음
    assert ("이영길", "high") in names_in("[이영길] [오후 9:14] 사진 보냅니다")


def test_llm_output_parse():
    assert _parse('{"results":[{"id":1,"label":"이름"}]}', [1, 2]) == {1: "이름", 2: "모름"}
    assert _parse("깨진 답", [3]) == {3: "모름"}


# --- 끝까지: 찾기 → 가리기 → 다시 읽기 -----------------------------------------

class AllNames(Judge):
    name = "fake"
    available = True

    def judge(self, items):
        return {i["id"]: Verdict("이름", "fake") for i in items}


def test_pipeline_masks_and_verifies(tmp_path):
    # Tesseract가 없는 PC(예: Windows 시험 서버)에서는 스캔 문서를 빼고 글자 PDF만 본다
    has_ocr = Ocr().available
    paths = [str(DEV)] if has_ocr else [str(p) for p in sorted(DEV.glob("*.pdf")) if "스캔" not in p.name]
    sess = scan(paths, judge=AllNames(), progress=lambda *a: None)
    texts = {it.text for it in sess.items if it.checked}
    musts = ["이영길", "마현주", "고은별", "한도윤", "염", "010-0000-3579"] + (["임하늘"] if has_ocr else [])
    for must in musts:
        assert must in texts
    assert not any(t in texts for t in ("승철인테리어", "권리분석", "전차인"))
    rep = export(sess, tmp_path / "out")
    assert not rep["blocked"], rep
    out = pymupdf.open(tmp_path / "out" / "01_소장_가림.pdf")
    flat = compact(out[0].get_text())
    assert "이영길" not in flat and "750812" not in flat and "누리로" not in flat
    assert "이★길" in flat and "승철인테리어" in flat  # 표시는 남고, 상호는 그대로
    assert out.metadata.get("author", "") == ""


def test_export_blocks_when_something_leaks(tmp_path):
    sess = scan([str(DEV / "01_소장.pdf")], judge=AllNames(), progress=lambda *a: None)
    victim = next(it for it in sess.items if it.text == "이영길")
    victim.occurrences = victim.occurrences[:1]  # 한 곳만 가리게 만들어 일부러 새게 함
    rep = export(sess, tmp_path / "out")
    assert rep["blocked"]
    f = rep["files"][0]
    assert f["status"] == "blocked" and f["out"] is None
    assert not (tmp_path / "out" / "01_소장_가림.pdf").exists()


@pytest.mark.skipif(not Ocr().available, reason="Tesseract(kor) 없음")
def test_scanned_page_is_read_and_masked(tmp_path):
    sess = scan([str(DEV / "02_임대차계약서_스캔.pdf")], judge=AllNames(), progress=lambda *a: None)
    assert sess.pages[0].source == "ocr"
    texts = {it.text for it in sess.items if it.checked}
    assert {"임하늘", "마현주"} <= texts
    rep = export(sess, tmp_path / "out")
    assert not rep["blocked"], rep


def test_scan_without_ocr_blocks_export(tmp_path, monkeypatch):
    """글자 인식을 못 한 스캔 쪽이 있으면 내보내기를 막는다."""
    import masker.reader as reader
    monkeypatch.setattr(reader.Ocr, "available", property(lambda self: False))
    sess = scan([str(DEV / "02_임대차계약서_스캔.pdf")], judge=AllNames(), progress=lambda *a: None)
    assert sess.pages[0].source == "needs_ocr"
    rep = export(sess, tmp_path / "out")
    assert rep["blocked"] and "글자 인식" in rep["reason"]
