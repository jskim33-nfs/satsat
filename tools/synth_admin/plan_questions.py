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

    for ev in (e for e in EVENTS if e.key != "2024-cafe"):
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
