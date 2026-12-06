"""시험용 가상 법률 문서와 정답(gold.json)을 만든다.

모든 인물·회사·주소·번호는 지어낸 것이다.
- 주소는 없는 구·도로 이름(가람구, 누리로 …)을 쓴다.
- 주민등록번호는 검증 숫자가 일부러 틀리게 만든다.
- 전화번호는 010-0000-xxxx 꼴만 쓴다.

samples/dev     : 규칙을 만들며 본 문서 (손본 세트)
samples/holdout : 규칙을 만들기 전에 써 둔 문서 (개발 중 일부 줄을 디버깅에 봤음 — 완전한 검증용은 아님)
samples/holdout2: 규칙을 거의 다 만든 뒤 써 두고, 끝날 때 한 번만 재는 문서 (검증용)

실행: python scripts/make_samples.py
"""
from __future__ import annotations

import io
import json
import random
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parent.parent
FONT = "korea"  # PyMuPDF 내장 한글 글꼴


def bad_rrn(front: str, sex: str) -> str:
    """검증 숫자가 틀린 주민등록번호 (실제로 있을 수 없는 번호)."""
    body = front + sex + "00000"
    w = [2, 3, 4, 5, 6, 7, 8, 9, 2, 3, 4, 5]
    s = sum(int(d) * w[i] for i, d in enumerate(body))
    ok = (11 - s % 11) % 10
    return f"{front}-{sex}00000{(ok + 1) % 10}"


def text_pdf(lines: list[str]) -> pymupdf.Document:
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    y = 70
    for ln in lines:
        if y > 790:
            page = doc.new_page(width=595, height=842)
            y = 70
        if ln:
            page.insert_text((60, y), ln, fontname=FONT, fontsize=11)
        y += 19
    return doc


def scan_pdf(lines: list[str], seed: int = 0, tilt: float = 0.6) -> pymupdf.Document:
    """글자 PDF를 그림으로 바꿔 글자층이 없는 '스캔' PDF를 만든다."""
    from PIL import Image, ImageFilter

    src = text_pdf(lines)
    out = pymupdf.open()
    rnd = random.Random(seed)
    for page in src:
        pix = page.get_pixmap(dpi=200)
        img = Image.open(io.BytesIO(pix.tobytes("png"))).convert("L")
        img = img.rotate(tilt, expand=False, fillcolor=255, resample=Image.BICUBIC)
        img = img.filter(ImageFilter.GaussianBlur(0.4))
        px = img.load()
        for _ in range(img.width * img.height // 400):  # 점 잡음
            x, y = rnd.randrange(img.width), rnd.randrange(img.height)
            px[x, y] = rnd.choice((0, 255))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        p = out.new_page(width=page.rect.width, height=page.rect.height)
        p.insert_image(p.rect, stream=buf.getvalue())
    return out


# ---------------------------------------------------------------------------
# 문서 정의: (파일 이름, 종류, 줄, 가려야 할 것, 가리면 안 되는 것)
# 가려야 할 것: (종류, 글자) — 종류는 name / rrn / phone / account / address / email / car / birth / card
# ---------------------------------------------------------------------------

def dev_docs() -> list[dict]:
    r1 = bad_rrn("750812", "1")
    r2 = bad_rrn("820303", "2")
    return [
        dict(
            file="01_소장.pdf", kind="text",
            lines=[
                "소          장",
                "",
                f"원   고   이영길 ({r1})",
                "          서울특별시 가람구 누리로 77, 101동 1203호",
                "          연락처 010-0000-3579",
                "피   고   승철인테리어 대표 마현주",
                "          경기도 한빛시 솔내길 12-3",
                "",
                "손해배상(기) 청구의 소",
                "",
                "청 구 원 인",
                "1. 원고 이영길은 2025. 2. 20. 피고와 주택 신축 공사 도급계약을 체결하였습니다.",
                "2. 피고는 방수제를 충분히 바르지 않아 천장누수가 발생하였고,",
                "   권리분석 결과 임대주택 전차인의 손해도 함께 발생하였습니다.",
                "3. 증인 고은별은 당일 현장에서 누수를 확인하였습니다.",
                "4. 피고 대표 마현주는 2025. 9. 2. 재시공을 약속하였으나 이행하지 않았습니다.",
                "",
                "입 증 방 법",
                "1. 갑 제1호증 도급계약서",
                "2. 갑 제2호증 카카오톡 대화",
                "",
                "원고 소송대리인 변호사 한도윤",
            ],
            mask=[("name", "이영길"), ("name", "마현주"), ("name", "고은별"), ("name", "한도윤"),
                  ("rrn", r1), ("address", "서울특별시 가람구 누리로 77, 101동 1203호"),
                  ("address", "경기도 한빛시 솔내길 12-3"), ("phone", "010-0000-3579")],
            keep=["승철인테리어", "방수제", "천장누수", "권리분석", "임대주택", "전차인", "도급계약서"],
        ),
        dict(
            file="02_임대차계약서_스캔.pdf", kind="scan",
            lines=[
                "부동산 임대차 계약서",
                "",
                "임대인성명마현주연락처010-0000-2468",
                "임차인성명임하늘상호푸른꽃집",
                f"주민등록번호 {r2}",
                "주소 서울특별시 가람구 누리로 15",
                "",
                "보증금 일금 오천만원정 (50,000,000원)",
                "입금계좌 국민은행 000-00-0000-123 예금주 임하늘",
                "",
                "특약사항: 전대차는 임대인의 동의를 받아야 한다.",
            ],
            mask=[("name", "마현주"), ("name", "임하늘"), ("phone", "010-0000-2468"), ("rrn", r2),
                  ("address", "서울특별시 가람구 누리로 15"), ("account", "000-00-0000-123")],
            keep=["푸른꽃집", "전대차", "임대인"],
        ),
        dict(
            file="03_카톡대화.pdf", kind="text",
            lines=[
                "카카오톡 대화 (갑 제2호증)",
                "",
                "[이영길] [오후 9:14] 염 기사님 내일 10시에 오신대요",
                "[마현주] [오후 9:20] 네 승철인테리어 쪽엔 제가 말할게요",
                "[이영길] [오후 9:21] 천장누수 사진 보냅니다",
                "[마현주] [오후 9:40] 방수층 재시공 일정 잡겠습니다",
            ],
            mask=[("name", "이영길"), ("name", "마현주"), ("name", "염")],
            keep=["승철인테리어", "천장누수", "방수층"],
        ),
        dict(
            file="04_이름없는_법률문장.pdf", kind="text",
            lines=[
                "검 토 메 모",
                "",
                "1. 전유부분과 공용부분의 구분, 점유보조자의 지위를 검토한다.",
                "2. 토지지분 산정기준과 신청기한을 확인한다.",
                "3. 전세임대차 유지보수 비용의 부담 주체를 정리한다.",
                "4. 대성기계상사 및 승철인테리어의 견적서를 비교한다.",
                "5. 송달물 수령 여부와 인정근거를 확인한다.",
            ],
            mask=[],
            keep=["전유부분", "점유보조자", "토지지분", "산정기준", "신청기한", "전세임대차",
                  "유지보수", "대성기계상사", "승철인테리어", "송달물", "인정근거"],
        ),
    ]


def holdout_docs() -> list[dict]:
    r1 = bad_rrn("680417", "1")
    return [
        dict(
            file="11_답변서.pdf", kind="text",
            lines=[
                "답    변    서",
                "",
                "사    건   2026가단0000 대여금",
                "원    고   윤서진",
                "피    고   권태오",
                "          부산광역시 바다구 물결로 301",
                "",
                "1. 피고 권태오는 원고 윤서진으로부터 금원을 차용한 사실이 없습니다.",
                "2. 원고가 제출한 송금내역은 신한은행 000-000-000000 계좌로 보낸 것으로,",
                "   이는 피고의 처 남궁하린의 사업자금 정산입니다.",
                "3. 참고인 도지안 팀장은 이 사실을 알고 있습니다.",
                "",
                "피고 소송대리인 법무법인 S 담당변호사 석민재",
            ],
            mask=[("name", "윤서진"), ("name", "권태오"), ("name", "남궁하린"), ("name", "도지안"),
                  ("name", "석민재"), ("address", "부산광역시 바다구 물결로 301"),
                  ("account", "000-000-000000")],
            keep=["송금내역", "사업자금", "대여금"],
        ),
        dict(
            file="12_진술서_스캔.pdf", kind="scan",
            lines=[
                "진  술  서",
                "",
                f"성명 방유나   주민등록번호 {r1}",
                "주소 대전광역시 들녘구 산들로 8",
                "전화 010-0000-7711",
                "",
                "본인은 2025. 6. 3. 오후 3시경 사고 현장에서",
                "흰색 승용차(12가3456)가 신호를 위반하는 것을 보았습니다.",
                "운전자는 편 대리라고 불리던 사람이었습니다.",
                "",
                "진술인 방유나 (인)",
            ],
            mask=[("name", "방유나"), ("rrn", r1), ("address", "대전광역시 들녘구 산들로 8"),
                  ("phone", "010-0000-7711"), ("car", "12가3456"), ("name", "편")],
            keep=["승용차", "진술인"],
        ),
    ]


def holdout2_docs() -> list[dict]:
    """2차 검증용: 규칙을 손보는 동안 열어 보지 않는다."""
    r1 = bad_rrn("910225", "2")
    return [
        dict(
            file="21_내용증명.pdf", kind="text",
            lines=[
                "내 용 증 명",
                "",
                "발신인  주식회사 하람물산 대표이사 진우람",
                "        인천광역시 갯벌구 노을로 45",
                "수신인  구슬아",
                "        광주광역시 빛고을구 무등로 9-1, 3층",
                "",
                "1. 귀하는 2025. 4. 1. 당사와 물품공급계약을 체결하고",
                "   대금 12,000,000원을 2025. 5. 31.까지 지급하기로 하였습니다.",
                "2. 위 대금을 하나은행 000-000000-00000 (예금주 주식회사 하람물산)으로",
                "   지급하여 주시기 바랍니다.",
                "3. 문의: 담당 육성재 과장 010-0000-5150, sales@example.com",
            ],
            mask=[("name", "진우람"), ("name", "구슬아"), ("name", "육성재"),
                  ("address", "인천광역시 갯벌구 노을로 45"), ("address", "광주광역시 빛고을구 무등로 9-1, 3층"),
                  ("phone", "010-0000-5150"), ("email", "sales@example.com")],
            keep=["하람물산", "물품공급계약", "당사"],
        ),
        dict(
            file="22_문자메시지_사진.png", kind="image",
            lines=[
                "문자메시지 2025. 7. 14.",
                "",
                "보낸 사람: 엽지유 (010-0000-9020)",
                "지유씨 어제 말씀드린 보증금 반환 건이요",
                "어머니 성함이 엽순자님 맞으시죠?",
                "계좌는 우리은행 0000-000-000000 으로 보내주세요",
            ],
            mask=[("name", "엽지유"), ("phone", "010-0000-9020"), ("name", "엽순자"), ("account", "0000-000-000000")],
            keep=["보증금", "반환"],
        ),
        dict(
            file="23_판결문.pdf", kind="text",
            lines=[
                "서 울 가 상 지 방 법 원",
                "판          결",
                "",
                "사      건   2026가합0000 손해배상(기)",
                "원      고   표하윤",
                f"             ({r1})",
                "피      고   주식회사 한결건설",
                "             대표이사 탁민준",
                "",
                "주          문",
                "1. 피고는 원고에게 30,000,000원을 지급하라.",
                "",
                "이          유",
                "원고 표하윤은 피고가 시공한 건물의 임차인으로서, 피고 소속 현장소장 맹도겸이",
                "누수 하자를 인정한 사실은 갑 제3호증의 기재에 의하여 인정된다.",
                "판사 위승현",
            ],
            mask=[("name", "표하윤"), ("rrn", r1), ("name", "탁민준"), ("name", "맹도겸"), ("name", "위승현")],
            keep=["한결건설", "현장소장", "임차인", "누수"],
        ),
    ]


def build(docs: list[dict], out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    gold = {}
    for i, d in enumerate(docs):
        if d["kind"] == "image":
            page = scan_pdf(d["lines"], seed=i, tilt=-0.4)[0]
            page.get_pixmap(dpi=150, clip=pymupdf.Rect(0, 0, 595, 320)).save(out_dir / d["file"])
        else:
            doc = text_pdf(d["lines"]) if d["kind"] == "text" else scan_pdf(d["lines"], seed=i)
            doc.save(out_dir / d["file"], garbage=3, deflate=True)
        gold[d["file"]] = {
            "kind": d["kind"],
            "mask": [{"type": t, "text": s} for t, s in d["mask"]],
            "keep": d["keep"],
        }
    (out_dir / "gold.json").write_text(json.dumps(gold, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{out_dir}: {len(docs)}개")


if __name__ == "__main__":
    build(dev_docs(), ROOT / "samples" / "dev")
    build(holdout_docs(), ROOT / "samples" / "holdout")
    build(holdout2_docs(), ROOT / "samples" / "holdout2")
