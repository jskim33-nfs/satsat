"""시험판 문서 사양: 2024 누리도 동해안 산불 + 2024 직원 소통 차담회 (+ 정답이 있는 질문).

숫자는 world.py의 사실과 맞춘다 (최종보·집계표·보도자료가 서로 같은 숫자).
"""

from __future__ import annotations

import random

from .scenes import prompt
from .world import DISASTERS, EVENTS

FIRE = next(d for d in DISASTERS if d.key == "2024-fire")
CAFE = next(e for e in EVENTS if e.key == "2024-cafe")
F = FIRE.facts

FIRE_DIR = "재난대응/2024/2024-03 누리도 동해안 산불"
CAFE_DIR = "행사·조직/2024/2024-05 직원 소통 차담회"


def _sms_rows(rng: random.Random) -> list[list[str]]:
    """재난문자 발송 내역 64건 (정답 문구 1건 포함)."""
    villages = ["새벽리", "솔밭리", "가온읍", "온누리동", "바닷가마을", "산들리", "하늘리"]
    tmpl = [
        "[{d}] {v} 일대 산불 발생. 인근 주민은 입산을 자제하고 안전에 유의 바랍니다.",
        "[{d}] {v} 산불 확산 중. 주민께서는 마을회관으로 대피 준비 바랍니다.",
        "[{d}] 산불 연기로 {v} 일대 국도 통행이 통제됩니다. 우회 바랍니다.",
        "[{d}] {v} 주민은 즉시 가온초등학교 체육관으로 대피 바랍니다.",
        "[{d}] 강풍으로 산불 재발화 우려. {v} 주민은 외출을 삼가 주시기 바랍니다.",
    ]
    rows = []
    for i in range(64):
        day = 11 + i * 3 // 64
        hh, mm = 9 + (i * 7) % 12, (i * 13) % 60
        dist = "온누리시" if i % 3 else "가온군"
        rows.append([f"2024-03-{day:02d} {hh:02d}:{mm:02d}", f"누리도 {dist}", f"누리도 {dist}청",
                     rng.choice(tmpl).format(d=dist, v=rng.choice(villages))])  # fmt: skip
    rows[20][3] = (  # 정답 문구 (질문 q-sms)
        "[온누리시] 오늘 14:10 새벽리 일대 산불이 확산되고 있습니다. "
        "새벽리 주민은 즉시 새벽초등학교로 대피하시기 바랍니다."
    )
    rows[20][0] = "2024-03-11 14:10"
    rows[20][1], rows[20][2] = "누리도 온누리시", "누리도 온누리시청"
    return rows


def specs() -> list[dict]:
    rng = random.Random(2024)
    out: list[dict] = []

    # 상황보고 1보·3보·최종보 (같은 사건의 연속 판)
    reports = [
        ("1보", "2024-03-11", "hwp", {"발생": "2024-03-11 11:20", "장소": "누리도 온누리시 새벽리 야산",
                                    "원인": "조사 중", "진화_헬기": 12, "대피_주민": 380,
                                    "산림피해": "확인 중"}),
        ("3보", "2024-03-12", "hwp", {"진화율": "62%", "진화_헬기": 28, "대피_주민": 1120,
                                    "산림피해_ha_추정": 1300, "주택_전소": 21}),
        ("최종보", "2024-03-13", "hwpx", {"주불_진화": F["주불_진화"], "산림피해_ha": F["산림피해_ha"],
                                       "주택_전소": F["주택_전소"], "대피_주민": F["대피_주민"],
                                       "진화_헬기": F["진화_헬기"], "진화_인력": F["진화_인력"]}),
    ]  # fmt: skip
    for n, date, fmt, facts in reports:
        out.append({
            "id": f"fire-report-{n}", "fmt": fmt, "date": date,
            "path": f"{FIRE_DIR}/상황보고/누리도 동해안 산불 상황보고({n}).{fmt}",
            "title": f"누리도 동해안 산불 상황보고({n})",
            "byline": f"{date} · 재난상황관리과 상황팀",
            "sections": [("개요", facts, 4), ("피해 상황", facts, 4), ("조치 사항", facts, 5),
                         ("향후 계획", facts, 3)],
            "images": ([{"scene_id": "fire-wildfire", "after": "피해 상황",
                         "caption": "<사진 1> 온누리시 새벽리 산불 현장(3. 12. 촬영)"}]
                       if n == "최종보" else []),
        })  # fmt: skip

    # 피해 현황 집계 (여러 줄 머리글·병합·합계 행)
    out.append({
        "id": "fire-damage-xlsx", "fmt": "xlsx", "date": "2024-03-14",
        "path": f"{FIRE_DIR}/누리도 산불 피해현황 집계(3.14. 기준).xlsx",
        "sheets": [
            {"name": "피해총괄", "title": "누리도 동해안 산불 피해 총괄 (2024. 3. 14. 18:00 기준)",
             "header_rows": [["시군", "인명피해", "", "주택피해", "", "산림피해", "대피 주민"],
                             ["", "사망", "부상", "전소", "반소", "(ha)", "(명)"]],
             "merges": ["A2:A3", "B2:C2", "D2:E2"],
             "rows": [["온누리시", 0, 2, 25, 9, 1480, 1010], ["가온군", 0, 1, 13, 4, 660, 510]],
             "total_row": ["합계", 0, 3, F["주택_전소"], 13, F["산림피해_ha"], F["대피_주민"]]},
            {"name": "대피현황", "title": "대피소별 대피 인원",
             "header_rows": [["시군", "대피소", "대피 인원(명)", "비고"]],
             "rows": [["온누리시", "새벽초등학교 체육관", 420, ""], ["온누리시", "온누리동 주민센터", 310, ""],
                      ["온누리시", "솔밭리 마을회관", 280, ""], ["가온군", "가온초등학교 체육관", 260, ""],
                      ["가온군", "가온읍 행정복지센터", 150, ""], ["가온군", "산들리 경로당", 100, "고령자"]],
             "total_row": ["합계", "", F["대피_주민"], ""]},
            {"name": "동원현황", "title": "진화 자원 동원 현황",
             "header_rows": [["기관", "헬기(대)", "인력(명)", "차량(대)"]],
             "rows": [["산림청(가상)", 19, 1420, 85], ["소방", 9, 1610, 210], ["군", 4, 560, 30],
                      ["지자체", 2, 270, 41]],
             "total_row": ["합계", F["진화_헬기"], F["진화_인력"], 366]},
        ],
    })  # fmt: skip

    out.append({
        "id": "fire-sms-xlsx", "fmt": "xlsx", "date": "2024-03-13",
        "path": f"{FIRE_DIR}/재난문자 발송내역(누리도 산불).xlsx",
        "sheets": [{"name": "발송내역", "title": "누리도 산불 재난문자 발송 내역",
                    "header_rows": [["발송 일시", "대상 지역", "발송 기관", "문구"]],
                    "rows": _sms_rows(rng)}],
    })  # fmt: skip

    out.append({
        "id": "fire-hq-pptx", "fmt": "pptx", "date": "2024-03-12",
        "path": f"{FIRE_DIR}/중대본 회의자료(3.12.)_누리도 산불.pptx",
        "slides": [
            {"title": "누리도 동해안 산불 대처 상황", "bullets": [
                "발생: 3. 11.(월) 11:20 온누리시 새벽리 야산", "진화율 62% (3. 12. 18:00)",
                "강풍(순간 20m/s)으로 가온군 방향 확산"], "image": "fire-wildfire"},
            {"title": "진화 자원 투입", "bullets": ["헬기 28대, 인력 2,900명 투입", "야간 진화대 운영"],
             "table": {"header": ["구분", "헬기", "인력"], "rows": [["산림", 16, 1200], ["소방", 8, 1300],
                                                                  ["군", 4, 400]]}},
            {"title": "주민 대피 현황", "bullets": ["대피 주민 1,120명 (대피소 6곳)",
                                                  "고령자·장애인 이동 지원"], "image": "fire-shelter"},
            {"title": "향후 조치", "bullets": ["재발화 감시 강화", "이재민 임시주거 지원 준비",
                                             "피해 조사 착수 (3. 14.부터)"]},
        ],
    })  # fmt: skip

    out.append({
        "id": "fire-press", "fmt": "pdf", "date": "2024-03-13",
        "path": f"{FIRE_DIR}/보도자료_누리도 산불 주불 진화(3.13.).pdf",
        "title": "누리도 동해안 산불, 사흘 만에 주불 진화", "byline": "보도자료 · 2024. 3. 13. · 재난상황관리과",
        "sections": [("주요 내용", {"주불_진화": F["주불_진화"], "산림피해_ha": F["산림피해_ha"],
                                  "대피_주민": F["대피_주민"]}, 5),
                     ("향후 계획", {"내용": "잔불 정리, 피해 조사, 이재민 지원"}, 3)],
        "must": {"주요 내용": ["밤낮없이 진화에 힘써 주신 산림·소방 대원과 불편을 감내해 주신 "
                              "주민 여러분께 깊이 감사드립니다"]},
    })  # fmt: skip

    out.append({
        "id": "fire-recovery", "fmt": "hwp", "date": "2024-04-02",
        "path": f"{FIRE_DIR}/누리도 산불 피해 복구계획(안).hwp",
        "title": "누리도 동해안 산불 피해 복구계획(안)", "byline": "2024. 4. 2. · 복구지원팀",
        "sections": [("추진 배경", {"산림피해_ha": F["산림피해_ha"], "주택_전소": F["주택_전소"]}, 3),
                     ("복구 사업", {"총사업비_억원": 612}, 4), ("추진 일정", {"완료_목표": "2026년 말"}, 3)],
        "tables": [{"after": "복구 사업", "header": ["사업", "사업비(억원)", "주관"],
                    "rows": [["산림 복원", 388, "산림 당국"], ["주택 복구 지원", 146, "온누리시·가온군"],
                             ["공공시설 복구", 78, "누리도"], ["합계", 612, ""]]}],
    })  # fmt: skip

    out.append({
        "id": "fire-letter-scan", "fmt": "scan", "date": "2024-03-15",
        "path": f"{FIRE_DIR}/스캔_피해지원 협조 요청 공문.pdf", "doc_no": "재난상황관리과-1287 (2024. 3. 15.)",
        "title": "누리도 산불 피해 주민 지원 협조 요청", "byline": "수신: 누리도지사 · 발신: 국가안전관리부장관",
        "sections": [("관련", {"근거": "재난 및 안전관리 기본법(가상 인용)"}, 2),
                     ("요청 사항", {"대피_주민": F["대피_주민"], "주택_전소": F["주택_전소"],
                                "내용": "임시주거시설 운영, 구호물품 지원, 심리 상담"}, 4)],
    })  # fmt: skip

    photo_names = {"fire-wildfire": "IMG_20240312_101533", "fire-after": "IMG_20240314_093012",
                   "fire-shelter": "대피소_새벽초_0312"}  # fmt: skip
    for sid, name in photo_names.items():
        out.append(
            {
                "id": f"photo-{sid}",
                "fmt": "jpg",
                "date": "2024-03-12",
                "scene_id": sid,
                "path": f"{FIRE_DIR}/사진/{name}.jpg",
            }
        )
    out.append(
        {
            "id": "fire-phone",
            "fmt": "phone",
            "date": "2024-03-13",
            "of": "fire-report-최종보",
            "path": "카톡 받은 파일/KakaoTalk_20240313_201544.jpg",
        }
    )

    # ── 차담회 ──
    c = CAFE
    out.append({
        "id": "cafe-plan", "fmt": "hwp", "date": "2024-05-08",
        "path": f"{CAFE_DIR}/직원 소통 차담회 추진 계획(안).hwp",
        "title": "재난상황관리과 직원 소통 차담회 추진 계획(안)", "byline": "2024. 5. 8. · 상황팀 한지우",
        "sections": [("추진 목적", {"주제": c.facts["주제"]}, 3),
                     ("행사 개요", {"일시": f"{c.date} {c.facts['시간']}", "장소": c.place,
                                "참석": f"{c.people}명(과장 포함)"}, 4),
                     ("소요 예산", {"1인": "15,000원", "인원": c.people, "합계": "180,000원",
                                "재원": "부서 운영비"}, 3)],
        "tables": [{"after": "행사 개요", "header": ["시간", "프로그램", "비고"],
                    "rows": [["15:00~15:20", "인사 및 근황 나누기", "과장"],
                             ["15:20~16:00", "일하는 방식 개선 아이디어 나누기", "팀별"],
                             ["16:00~16:30", "자유 대화 및 단체 사진", ""]]}],
    })  # fmt: skip
    out.append({
        "id": "cafe-result", "fmt": "hwp", "date": "2024-05-20",
        "path": f"{CAFE_DIR}/직원 소통 차담회 결과 보고.hwp",
        "title": "재난상황관리과 직원 소통 차담회 결과 보고", "byline": "2024. 5. 20. · 상황팀 한지우",
        "sections": [("행사 개요", {"일시": f"{c.date} {c.facts['시간']}", "장소": c.place,
                                "참석": f"{c.people}명"}, 3),
                     ("주요 내용", {"나온_의견": ["상황 근무 교대 인수인계 양식 간소화",
                                              "재난문자 문구 사전 검토 체계"]}, 5),
                     ("현장 사진", {}, 1), ("향후 계획", {"내용": "분기별 차담회 정례화"}, 2)],
        "must": {"주요 내용": [c.facts["좋은_문구"]]},
        "images": [{"scene_id": "cafe-group", "after": "현장 사진",
                    "caption": "<사진 1> 직원 소통 차담회 단체 사진('숲속정원' 카페, 5. 17.)"}],
        "tables": [{"after": "행사 개요", "header": ["팀", "참석자"],
                    "rows": [["과장", "윤서진"], ["상황팀", "강도윤, 한지우, 배수아, 신우진"],
                             ["복구지원팀", "임하린, 조은채, 문태오"],
                             ["대비훈련팀", "오태경, 류가은, 남궁현, 표서윤"]]}],
    })  # fmt: skip
    out.append(
        {
            "id": "photo-cafe",
            "fmt": "jpg",
            "date": "2024-05-17",
            "scene_id": "cafe-group",
            "path": f"{CAFE_DIR}/사진/20240517_차담회_단체.jpg",
        }
    )
    out.append(
        {
            "id": "photo-cafe2",
            "fmt": "jpg",
            "date": "2024-05-17",
            "scene_id": "cafe-group2",
            "path": f"{CAFE_DIR}/사진/IMG_2041.jpg",
        }
    )
    return out


def scene_requests() -> list[dict]:
    base = {"width": 1216, "height": 832}
    return [
        {"id": "fire-wildfire", "seed": 101, "prompt": prompt("wildfire"), **base},
        {"id": "fire-after", "seed": 102, "prompt": prompt("wildfire_after"), **base},
        {"id": "fire-shelter", "seed": 103, "prompt": prompt("evac_shelter"), **base},
        {"id": "cafe-group", "seed": 104, "prompt": prompt("cafe_group", n=12), **base},
        {"id": "cafe-group2", "seed": 105, "prompt": prompt("cafe_group", n=12), **base},
    ]


def questions(root: str) -> list[dict]:
    """정답을 아는 평가 질문. doc는 원본 폴더 기준 전체 경로."""
    p = {s["id"]: f"{root}\\{s['path'].replace('/', chr(92))}" for s in specs()}
    q = [
        (
            "a001",
            "예전에 소통 차담회 하면서 카페에서 단체사진 찍은 거 언제였지? 어디였지?",
            [p["cafe-result"], p["photo-cafe"], p["photo-cafe2"]],
        ),
        (
            "a002",
            "차담회 결과보고에 서로 믿는 힘이 작은 대화에서 시작된다는 문구가 있었는데 정확히 뭐였지?",
            [p["cafe-result"]],
        ),
        ("a003", "차담회 예산 얼마 들었지?", [p["cafe-plan"]]),
        (
            "a004",
            "누리도 산불 최종 산림 피해 면적이 얼마였어?",
            [p["fire-report-최종보"], p["fire-damage-xlsx"], p["fire-press"]],
        ),
        (
            "a005",
            "산불 때 새벽리 주민한테 초등학교로 대피하라고 보낸 재난문자 문구",
            [p["fire-sms-xlsx"]],
        ),
        (
            "a006",
            "산불 주불 진화하고 낸 보도자료에 감사 인사 문구 좋았는데 뭐였지?",
            [p["fire-press"]],
        ),
        ("a007", "2024년 3월 산불 때 대피소별로 몇 명씩 대피했는지", [p["fire-damage-xlsx"]]),
        ("a008", "산불 피해 주민 지원 협조 요청 공문 번호가 뭐였지?", [p["fire-letter-scan"]]),
        ("a009", "동해안 산불 중대본 회의 때 쓴 발표자료", [p["fire-hq-pptx"]]),
        ("a010", "누리도 산불 상황보고 최종보", [p["fire-report-최종보"]]),
        (
            "a011",
            "산불 진화에 헬기 몇 대 동원됐지?",
            [p["fire-report-최종보"], p["fire-damage-xlsx"]],
        ),
        ("a012", "산불 끝나고 불탄 산이랑 집 찍은 현장 사진", [p["photo-fire-after"]]),
        # ── 숫자·판(版)·사람·형식·사진 (a013~a028) ──
        ("a013", "산불 3보 기준 진화율 몇 퍼센트였지?", [p["fire-report-3보"], p["fire-hq-pptx"]]),
        ("a014", "산불 처음 난 게 몇 시였고 어디서였어? 1보 보고", [p["fire-report-1보"]]),
        ("a015", "누리도 산불 복구 총사업비 얼마로 잡았었지", [p["fire-recovery"]]),
        ("a016", "산불 복구계획에서 산림 복원 사업비", [p["fire-recovery"]]),
        ("a017", "산불로 주택 전소된 게 시군별로 몇 채였는지 엑셀", [p["fire-damage-xlsx"]]),
        ("a018", "산불 진화 인력 기관별로 몇 명 투입됐는지 표", [p["fire-damage-xlsx"]]),
        ("a019", "가온군 쪽 대피소 어디어디였지?", [p["fire-damage-xlsx"]]),
        ("a020", "산불 재난문자 몇 건 보냈는지 발송 내역", [p["fire-sms-xlsx"]]),
        (
            "a021",
            "새벽초등학교 체육관 대피소 사진",
            [p["photo-fire-shelter"], p["fire-hq-pptx"]],
        ),
        (
            "a022",
            "헬기가 물 뿌리는 산불 사진 있던 문서",
            [p["photo-fire-wildfire"], p["fire-report-최종보"], p["fire-hq-pptx"]],
        ),
        (
            "a023",
            "카톡으로 받은 산불 보고서 사진",
            [p["fire-phone"]],
        ),
        ("a024", "차담회 준비 담당자 누구였지?", [p["cafe-plan"], p["cafe-result"]]),
        ("a025", "차담회 때 나온 의견 중에 인수인계 양식 얘기", [p["cafe-result"]]),
        ("a026", "차담회 참석자 명단 팀별로", [p["cafe-result"]]),
        ("a027", "차담회 시간표 프로그램 순서", [p["cafe-plan"]]),
        ("a028", "중대본 회의자료에서 향후 조치로 뭐 하기로 했지?", [p["fire-hq-pptx"]]),
        # ── 자료에 없는 질문 (a029~a030) ──
        ("a029", "누리도 산불 원인 감식 결과 보고서", []),
        ("a030", "2024년 하반기 체육대회 결과 보고", []),
    ]
    return [{"id": i, "question": t, "type": "unspecified" if docs else "no_answer",
             "answers": [{"doc": d, "pages": []} for d in docs]} for i, t, docs in q]  # fmt: skip
