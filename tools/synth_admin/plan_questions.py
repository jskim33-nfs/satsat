"""전체판 평가 질문: 틀로 만든 문서의 사실에서 실무자 말투 질문을 만든다 (정답을 안다).

유형(설계서 7절): 숫자 확인, 최신 판, 문구 재활용, 근거 공문 번호, 작년·재작년, 사진,
행사 기억 더듬기, 정기 업무(연도·분기 판), 자료 없음. 오늘 = 2026-11-27 (작년 = 2025).
"""

from __future__ import annotations

from .world import DISASTERS, EVENTS

REL_YEAR = {2025: "작년", 2024: "재작년", 2023: "3년 전"}


def full_questions(root: str, specs: list[dict], facts: dict) -> list[dict]:
    path = {s["id"]: f"{root}\\{s['path'].replace('/', chr(92))}" for s in specs}
    qs: list[tuple[str, list[str]]] = []

    def add(text: str, *ids: str) -> None:
        qs.append((text, [path[i] for i in ids if i in path]))

    for i, dz in enumerate(d for d in DISASTERS if d.key != "2024-fire"):
        f = facts[dz.key]
        name, year = dz.name, int(dz.start[:4])
        num_key = next(k for k, v in dz.facts.items() if isinstance(v, int) and k != "재난문자")
        label = num_key.replace("_", " ")
        d0 = dz.districts[0]
        sms_head = f["must_sms"][len(d0) + 3 :][:18]
        kinds: list[tuple[str, tuple[str, ...]]] = [
            (f"{name} 때 {label} 최종 몇이었지?", (f["report-최종보"], f["damage"], f["press"])),
            (f"{name} 최종 상황보고", (f["report-최종보"],)),
            (f"{name} 때 {d0}에 보낸 재난문자 중 '{sms_head}…' 로 시작하는 문구 전체", (f["sms"],)),
            (f"{name} 피해주민 지원 협조 공문 번호가 뭐였지?", (f["letter"],)),
            (f"{REL_YEAR.get(year, f'{year}년')} {dz.kind} 때 만든 피해 복구계획", (f["recovery"],))
            if "recovery_total" in f else (f"{name} 상황보고 1보", (f["report-1보"],)),
            (f"{name} 현장 사진", (f["photo1"], f["photo2"], f["report-최종보"], f["hq"])),
            (f"{name} 재난지원금 산정 총액", (f["aid"],)) if "aid" in f
            else (f"{name} 중대본 회의 발표자료", (f["hq"],)),
            (f"{name} 대응 결과 보도자료에 감사 인사 문구", (f["press"],)),
        ]  # fmt: skip
        for j in range(3):
            text, ids = kinds[(i * 3 + j) % len(kinds)]
            add(text, *ids)
        if "phone" in f:
            add(f"카톡으로 받은 {name} 최종보 사진", f["phone"])

    # 차담회는 시험판·hard_questions에서 따로 묻는다 (여기 넣으면 뒤 문항 번호가 밀린다)
    for ev in (e for e in EVENTS if "-cafe" not in e.key):
        f = facts[ev.key]
        y = int(ev.date[:4])
        when = REL_YEAR.get(y, f"{y}년")
        if "result" in f:
            add(
                f"{when} {ev.name} 언제 어디서 했지?",
                f.get("plan", ""),
                f["result"],
                f["photo1"],
                f["photo2"],
            )
        else:
            add(f"{ev.name} 보도자료", f["press"])
        if "pptx" in f:
            add(f"{ev.name} 발표자료 PPT", f["pptx"])
        elif ev.key.endswith(("visit", "volunteer")):
            add(f"{ev.name} 단체 사진", f["photo1"], f["photo2"], f.get("result", ""))

    r23, r24, r25, r26 = (facts[f"routine-{y}"] for y in (2023, 2024, 2025, 2026))
    row = r26["shelter_row"]
    add(f"올해 대피소 지정 현황에서 {row[1]} {row[2]} 수용 인원", r26["shelter"])
    add("작년 여름철 자연재난 대책 계획서", r25["summer"])
    add("2023년 겨울철 자연재난 대책", r23["winter"])
    srow = r24["stock_q3_row"]
    add(f"2024년 3분기 비축 현황에서 {srow[1]} {srow[0]} 수량", r24["stock_q3"])
    add("2025년 안전점검에서 D등급 받은 시설 몇 개였지?", r25["inspect"])
    add("작년 국감 요구자료 중 재난 발생 현황 엑셀", r25["audit"])
    add("풍수해 위기관리 매뉴얼 최신판", "manual-제4판")
    add("올해 예산 집행 내역 월별", "routine-2026-budget-xlsx")
    if "drill" in r25:
        add("작년 안전한국훈련 결과 보고 PPT", r25["drill"])

    # 실제 공개 문서 (fetch_public.py로 받은 정책브리핑 보도자료) — 폴더 이름의 낱말로 찾는다
    from pathlib import Path

    pub = Path(root).parent / "공개자료" / "정책브리핑 보도자료"
    if pub.exists():
        for text, words in (("난마돌 태풍 대처상황 점검회의 보도자료", ("난마돌", "점검회의")),
                            ("울진 삼척 산불 중대본을 수습복구지원본부로 전환한 보도자료", ("울진", "수습복구")),
                            ("2021년 폭염 대처 상황 긴급 점검 보도자료", ("폭염", "긴급 점검")),
                            ("대설 한파 관련 총리 사전 대비 지시", ("대설", "총리")),
                            ("안전한국훈련이랑 연계한 통신재난 합동훈련 보도자료", ("통신재난",))):  # fmt: skip
            hits = [
                f for d in pub.iterdir() if all(w in d.name for w in words) for f in d.iterdir()
            ]
            if hits:
                qs.append((text, [str(f) for f in hits]))

    # 자료에 없는 질문 (연표·업무에 없음)
    for t in ("2024년 가뭄 대책 회의자료", "새솔도 지진 피해 복구계획", "2023년 직원 체육대회 결과 보고",
              "해일 특보 대응 실무매뉴얼"):  # fmt: skip
        qs.append((t, []))

    out = []
    for n, (text, docs) in enumerate(qs, start=31):
        docs = [d for d in docs if d]
        out.append({"id": f"a{n:03d}", "question": text, "type": "unspecified" if docs else "no_answer",
                    "answers": [{"doc": d, "pages": []} for d in docs]})  # fmt: skip
    return out


def hard_questions(root: str, specs: list[dict], facts: dict) -> list[dict]:
    """실무 난도 질문 (a101~): 합산·전부 찾기·판 구분·다른 말로 묻기·사람·표 칸 (2026-11-28)."""
    path = {s["id"]: f"{root}\\{s['path'].replace('/', chr(92))}" for s in specs}
    f = facts
    r23, r24 = f["routine-2023"], f["routine-2024"]
    qs: list[tuple[str, str, list[str]]] = []

    def add(qtype: str, text: str, *ids: str) -> None:
        qs.append((qtype, text, [path[i] for i in ids if i in path]))

    def group(key: str) -> list[str]:
        return [s["id"] for s in specs if s.get("group") == key]

    def trio(key: str) -> tuple[str, str, str]:
        return f[key]["report-최종보"], f[key]["damage"], f[key]["press"]

    # 합산·표 값 (엑셀 합계 행·요약 시트·여러 줄 머리글)
    add("aggregate", "작년 한 해 재난문자 전체 몇 건 보냈어?", "routine-2025-smsstat-xlsx")
    add("aggregate", "2023년 태풍 도래솔 때 이재민 전체 몇 명이었지?", *trio("2023-typhoon"))
    add("aggregate", "하늬강 범람 때 재난지원금 산정에서 반파 세대 합계", f["2025-flood"]["aid"])
    add("aggregate", "2024년 안전점검에서 C등급이랑 D등급 합쳐서 몇 개야?", r24["inspect"])
    add("aggregate", "2025년 예산 집행 내역에서 훈련 운영 사업 집행액", "routine-2025-budget-xlsx")

    # 관련 자료 전부 (인수인계·묶어 보기)
    add("find_all", "하늬강 범람 극한호우 관련 자료 전부", *group("2025-flood"))
    add("find_all", "2023년 새솔도 대설 한파 때 만든 문서 다 보여줘", *group("2023-snow"))
    add("find_all", "축제 인파 밀집 특별대책 관련 자료 전부", *group("2026-crowd"))
    add("find_all", "타운홀 미팅 관련 파일 전부", *group("2025-townhall"))
    add("find_all", "복구지원팀이 만든 피해 복구계획들 전부",
        *[f[k]["recovery"] for k in f if "recovery_total" in f[k]])  # fmt: skip

    # 여러 판 중 특정 판
    add("version", "태풍 도래솔 상황보고 2보", f["2023-typhoon"]["report-2보"])
    add("version", "한빛도 동시다발 산불 첫 보고(1보)", f["2025-fire"]["report-1보"])
    add("version", "2023년에 나온 풍수해 위기관리 매뉴얼", "manual-제3판")
    add("version", "2025년 3분기 재난물자 비축 현황", "routine-2025-stock-q3")
    add("version", "2024년 대피소 지정 현황 엑셀", r24["shelter"])

    # 다른 말로 묻기 (자료의 낱말을 모름)
    add(
        "no_term",
        "물난리 때 지하차도 들어가지 말라고 보낸 문자",
        f["2023-flood"]["sms"],
        f["2025-flood"]["sms"],
    )
    add("no_term", "공장에서 독한 가스 샜을 때 창문 닫으라고 보낸 문자", f["2025-chem"]["sms"])
    add("no_term", "눈 많이 와서 길 끊긴 마을이 몇 곳이었지?", *trio("2023-snow"))
    # (범위 없이 물으면 실제 공개 보도자료의 폭염·지진 자료도 정답이 됨 → 사건 범위를 붙임)
    # 회의자료(중간 집계 숫자 카드)도 답이 됨 — D-21 보충 (2026-11-28 검색 결과로 확인)
    add("no_term", "2024년 여름 더위 먹어서 병원 간 사람이 몇 명이었지?", *trio("2024-heat"),
        f["2024-heat"]["hq"])  # fmt: skip
    add("no_term", "솔뫼군 땅 흔들렸을 때 건물 점검 몇 군데 했지?", *trio("2024-quake"))

    # 사람·표 칸
    by_han = [s["id"] for s in specs if "한지우" in s.get("byline", "")]
    add("unspecified", "한지우 주무관이 작성한 문서들", *by_han)
    for s in specs:
        if s["id"] == "2024-quake-log-xlsx":
            hit = next((r for r in s["sheets"][0]["rows"] if "엘리베이터 갇힘" in r[2]), None)
            if hit:
                add("excel", f"지진 때 {hit[2].split()[0]}에서 엘리베이터 갇힘 신고 들어온 기록",
                    s["id"])  # fmt: skip
    add("excel", f"2023년 대피소 지정 현황에서 {r23['shelter_row'][2]} 주소", r23["shelter"])

    # 비슷한 행사 여럿 중 계절로 고르기 (차담회 4번, 봄은 2024-05 하나) — 2026-11-30
    add("unspecified", "그때 봄즈음에 차담회 있었는데, 차담회 했던 곳 어디지?",
        "cafe-result", "cafe-plan", "photo-cafe", "photo-cafe2")  # fmt: skip
    # 연도별 통계 엑셀 넷에서 한 칸씩 (국감 엑셀에도 재난별 재난문자 건수가 있음)
    add("aggregate", "산불로 인한 재난문자 발송 건수 연도별로 정리해줘",
        "routine-2026-smsyears-xlsx", *[f"routine-{y}-smsstat-xlsx" for y in (2023, 2024, 2025, 2026)])  # fmt: skip

    return [{"id": f"a{n:03d}", "question": t, "type": qt, "answers": [{"doc": d, "pages": []} for d in docs]}
            for n, (qt, t, docs) in enumerate(qs, start=101)]  # fmt: skip
