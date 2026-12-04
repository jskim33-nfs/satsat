"""전체판 문서 사양: world.py의 재난 12건·행사 9건·정기 업무(2023~2026)를 틀로 곱해 만든다.

- 시험판(plan_slice: 2024 누리도 산불 + 차담회)은 손으로 다듬은 것이라 그대로 포함한다.
- 나머지는 틀(상황보고·집계·재난문자·회의자료·보도자료·복구계획·지원금·공문·사진, 행사 계획·결과,
  정기 엑셀·계획서)로 자동 생성. 숫자는 world.py 사실에서 나눠 쓰므로 문서끼리 맞는다.
- 사양마다 group(묶음)을 단다 → make_slice가 묶음 단위로 만들고, 사람이 묶음마다 점검한다.
- 오늘 = 2026-11-27. 이 날짜 뒤의 문서는 만들지 않는다.
"""

from __future__ import annotations

import hashlib
import random
from datetime import date, timedelta

from . import plan_slice
from .scenes import SCENES, prompt
from .world import DEPT, DISASTERS, EVENTS, PEOPLE, REGIONS

TODAY = date(2026, 11, 27)
FIXED = ("규모", "풍속", "기온", "강수량", "적설", "반경", "누출량")  # 시간이 지나도 안 바뀌는 값
DONGS = [
    "새빛동",
    "한울동",
    "솔내동",
    "미르동",
    "가람동",
    "별빛동",
    "다솜동",
    "나래동",
    "윤슬동",
    "바람동",
]
SCHOOLS = ["초등학교", "중학교", "고등학교"]
DIST_ALL = [d for ds in REGIONS.values() for d in ds]
TL = ["시각", "주요 조치", "기관"]


def _rng(*key: object) -> random.Random:
    h = hashlib.sha256("|".join(map(str, key)).encode()).hexdigest()
    return random.Random(int(h[:12], 16))


RESEED = {
    "2025-fire-p2": 1,
    "2023-flood-meet": 1,
    "2025-fire-meet": 1,
}  # 사람이 점검해서 다시 뽑은 사진 (머리 없는 사람 등)


def _seed(*key: object) -> int:
    base = int(hashlib.sha256("|".join(map(str, key)).encode()).hexdigest()[:6], 16) % 100000
    return base + RESEED.get(str(key[0]), 0) * 7919


def _d(s: str) -> date:
    return date.fromisoformat(s)


def _dot(d: date) -> str:
    return f"{d.year}. {d.month}. {d.day}."


def _split(total: int, n: int, rng: random.Random) -> list[int]:
    """total을 n개로 나눈 정수 (합이 정확히 total)."""
    if n == 1:
        return [total]
    w = [rng.uniform(0.6, 1.6) for _ in range(n)]
    parts = [int(total * x / sum(w)) for x in w]
    parts[0] += total - sum(parts)
    return parts


def _stage(facts: dict, ratio: float) -> dict:
    """초기 판(1보·2보)의 숫자: 누적 값은 비율만큼, 고정 값은 그대로."""
    out = {}
    for k, v in facts.items():
        if isinstance(v, int) and not any(f in k for f in FIXED) and k != "재난문자":
            out[k] = max(0, round(v * ratio))
        elif k != "재난문자":
            out[k] = v
    return out


def _num(v: object) -> str:
    return f"{v:,}" if isinstance(v, int) else str(v)


def _shelters(district: str, n: int, rng: random.Random) -> list[str]:
    names = []
    for i in range(n):
        dong = DONGS[(i * 3 + len(district)) % len(DONGS)]
        kind = rng.choice([f"{dong[:-1]}{rng.choice(SCHOOLS)} 체육관", f"{dong} 행정복지센터",
                           f"{dong} 경로당", f"{district} 실내체육관", f"{dong} 마을회관"])  # fmt: skip
        names.append(kind if kind not in names else f"{kind}({i + 1})")
    return names


def _noisy_name(stem: str, ext: str, d: date, rng: random.Random) -> str:
    """실무 파일 이름의 잡음: 날짜 접두사·(최종)·_수정 등."""
    r = rng.random()
    if r < 0.2:
        return f"{d:%y%m%d}_{stem}.{ext}"
    if r < 0.32:
        return f"{stem}(최종).{ext}"
    if r < 0.4:
        return f"{stem}_수정.{ext}"
    return f"{stem}.{ext}"


# ───────── 재난 유형별 지식 (틀에 끼우는 말) ─────────

KIND = {
    "호우": {
        "scenes": ["flood_underpass", "volunteer_cleanup"],
        "situation": "정체전선 영향으로 시간당 강한 비가 집중됨, 하천 수위 급상승",
        "actions": "지하차도·하천변 산책로 통제, 산사태 취약지역 주민 사전 대피, 배수펌프장 가동 점검",
        "sms": [
            "[{d}] 호우경보 발효 중. {v} 하천변·지하차도 출입을 삼가 주십시오.",
            "[{d}] {v} 일대 침수 우려. 저지대 주민은 인근 대피소로 이동 바랍니다.",
            "[{d}] 산사태 위험. {v} 주민은 즉시 마을회관으로 대피 바랍니다.",
        ],
        "must_sms": "[{d}] 오늘 {t} {v} 지하차도 진입을 전면 통제합니다. 차량은 우회하고 보행자도 접근하지 마십시오.",
        "agencies": ["소방", "경찰", "지자체", "군", "한국수자원공사(가상)"],
    },
    "태풍": {
        "scenes": ["typhoon_coast", "typhoon_damage"],
        "situation": "태풍이 남해안으로 북상하며 강풍과 해일 위험이 커짐",
        "actions": "선박 대피·조업 통제, 해안가 저지대 주민 대피, 간판·시설물 결박, 정전 복구반 대기",
        "sms": [
            "[{d}] 태풍 접근 중. {v} 해안가·방파제 접근을 금지합니다.",
            "[{d}] 강풍으로 {v} 일대 낙하물 위험. 외출을 자제해 주십시오.",
            "[{d}] 해일 우려. {v} 저지대 주민은 지정 대피소로 이동 바랍니다.",
        ],
        "must_sms": "[{d}] {t} 태풍 최근접 예상. {v} 해안 저지대 주민은 지금 바로 대피소로 이동하십시오.",
        "agencies": ["해양경찰", "소방", "지자체", "한국전력(가상)", "군"],
    },
    "대설": {
        "scenes": ["snow_village", "snow_greenhouse"],
        "situation": "대설경보 속 폭설이 이어져 산간 마을 진입로가 끊기고 비닐하우스 붕괴가 잇따름",
        "actions": "제설 장비 전진 배치, 고립 마을 생필품 전달, 취약 시설물 지붕 눈 치우기",
        "sms": [
            "[{d}] 대설경보. {v} 일대 차량 운행을 자제하고 대중교통을 이용 바랍니다.",
            "[{d}] 비닐하우스·축사 지붕 눈을 치워 주십시오. 붕괴 위험이 큽니다.",
            "[{d}] {v} 진입로 통제. 고립 주민은 읍면사무소로 연락 바랍니다.",
        ],
        "must_sms": "[{d}] {t} 현재 {v} 진입로가 통제되었습니다. 고립 가구는 국번 없이 119로 연락하시면 생필품을 전달해 드립니다.",
        "agencies": ["지자체", "도로관리청(가상)", "소방", "군", "경찰"],
    },
    "산불": {
        "scenes": ["wildfire_far", "wildfire_after"],
        "situation": "건조특보 속 강풍으로 산불이 빠르게 번짐",
        "actions": "진화 헬기 집중 투입, 주민 대피, 방화선 구축, 야간 진화대 운영",
        "sms": [
            "[{d}] {v} 일대 산불 발생. 인근 주민은 입산을 자제하고 안전에 유의 바랍니다.",
            "[{d}] {v} 산불 확산 중. 주민께서는 마을회관으로 대피 준비 바랍니다.",
            "[{d}] 산불 연기로 {v} 일대 도로 통행이 통제됩니다. 우회 바랍니다.",
        ],
        "must_sms": "[{d}] {t} {v} 방향으로 산불이 번지고 있습니다. {v} 주민은 지금 즉시 지정 대피소로 이동하십시오.",
        "agencies": ["산림 당국", "소방", "군", "지자체", "경찰"],
    },
    "폭염": {
        "scenes": ["heat_shelter", "heat_street"],
        "situation": "폭염경보가 길게 이어져 온열질환자가 급증함",
        "actions": "무더위쉼터 연장 운영, 취약계층 안부 확인, 야외 작업 중지 권고, 살수차 운영",
        "sms": [
            "[{d}] 폭염경보. 낮 12시~5시 야외 활동을 자제하고 물을 자주 드십시오.",
            "[{d}] {v} 무더위쉼터를 밤 9시까지 연장 운영합니다.",
            "[{d}] 어르신 안부를 확인해 주십시오. 어지러우면 즉시 119에 연락하십시오.",
        ],
        "must_sms": "[{d}] 오늘 {t} 기준 체감온도 38도. {v} 무더위쉼터는 주말에도 문을 엽니다. 홀로 계신 어르신 안부를 꼭 확인해 주세요.",
        "agencies": ["보건소", "지자체", "소방", "고용노동 당국(가상)", "경찰"],
    },
    "지진": {
        "scenes": ["quake_damage", "quake_inspection"],
        "situation": "규모 4 이상 지진으로 진앙 인근에서 진동이 크게 느껴짐",
        "actions": "시설물 긴급 안전점검, 여진 대비 대피 안내, 학교·공공건물 피해 확인",
        "sms": [
            "[{d}] 지진 발생. 여진에 대비하여 건물 밖 넓은 곳으로 대피하십시오.",
            "[{d}] {v} 일대 시설물 긴급 점검 중. 금 간 건물 출입을 삼가 주십시오.",
            "[{d}] 여진 가능성. 가스 밸브를 잠그고 낙하물에 주의 바랍니다.",
        ],
        "must_sms": "[{d}] {t} 규모 지진 발생. 흔들림이 멈추면 계단으로 나와 {v} 운동장 등 넓은 곳으로 대피하십시오.",
        "agencies": ["지자체", "소방", "시설안전 점검반(가상)", "교육청", "경찰"],
    },
    "화학사고": {
        "scenes": ["chem_response", "chem_decon"],
        "situation": "산업단지 공장에서 유해화학물질이 누출되어 주변 지역 통제",
        "actions": "주민 실내 대피·창문 닫기 안내, 통제선 설정, 대기 측정, 제독 실시",
        "sms": [
            "[{d}] 화학물질 누출. {v} 주민은 창문을 닫고 실내에 머무르십시오.",
            "[{d}] {v} 일대 도로 통제 중. 사고 지역 접근을 금지합니다.",
            "[{d}] 눈·목 통증이 있으면 즉시 보건소나 119로 연락 바랍니다.",
        ],
        "must_sms": "[{d}] {t} {v} 산업단지 화학물질 누출. 반경 안 주민은 외출하지 말고 창문과 환기구를 닫으십시오.",
        "agencies": ["화학사고 대응 당국(가상)", "소방", "경찰", "보건소", "지자체"],
    },
    "다중밀집": {
        "scenes": ["crowd_festival", "crowd_control"],
        "situation": "가을 축제철 인파가 몰려 좁은 골목·역 주변 밀집 위험이 커짐",
        "actions": "축제별 안전관리계획 점검, 일방통행 동선, 인파 관리 인력 배치, 실시간 밀집도 감시",
        "sms": [
            "[{d}] {v} 축제 인파 밀집. 다른 길로 우회해 주십시오.",
            "[{d}] {v} 역 주변 혼잡. 안전요원 안내에 따라 이동 바랍니다.",
            "[{d}] 좁은 골목에 멈추지 마시고 한 방향으로 이동해 주십시오.",
        ],
        "must_sms": "[{d}] {t} {v} 일대 인파가 매우 많습니다. 밀지 말고 안전요원 안내에 따라 한 방향으로 이동해 주십시오.",
        "agencies": ["경찰", "소방", "지자체", "교통 당국(가상)", "축제 주최 측"],
    },
}

PRESS_THANKS = [
    "현장을 끝까지 지켜 주신 대응 인력과 불편을 참아 주신 {r} 주민 여러분께 깊이 감사드립니다",
    "밤낮없이 구조와 복구에 힘써 주신 모든 분의 헌신이 피해를 줄였습니다",
    "서로를 먼저 챙겨 주신 {r} 주민 여러분 덕분에 더 큰 피해를 막을 수 있었습니다",
    "정부는 피해 주민이 하루빨리 일상을 되찾을 때까지 끝까지 곁에 있겠습니다",
    "작은 신고 하나, 이웃의 안부 전화 한 통이 생명을 지켰습니다",
]


# ───────── 재난 틀 ─────────


def disaster_specs(dz, idx: int) -> tuple[list[dict], list[dict], dict]:
    """재난 하나 → (문서 사양, 사진 요청, 질문용 사실)."""
    k = KIND[dz.kind]
    rng = _rng(dz.key)
    s, e = _d(dz.start), _d(dz.end)
    folder = f"재난대응/{s.year}/{s:%Y-%m} {dz.name.replace(chr(39), '')}"
    region, dists = dz.region, list(dz.districts)
    F = dz.facts  # noqa: N806
    g = dz.key
    out: list[dict] = []
    photos = []
    ids = {}

    # 사진 2장 (+ 회의실)
    for j, sc in enumerate(k["scenes"], 1):
        pid = f"{g}-p{j}"
        photos.append(
            {"id": pid, "seed": _seed(pid), "prompt": prompt(sc), "width": 1216, "height": 832}
        )
        name = f"IMG_{s + timedelta(days=j - 1):%Y%m%d}_{rng.randint(90000, 179999):06d}" if j == 1 \
            else f"{dists[0]}_현장_{j}"  # fmt: skip
        out.append({"id": f"photo-{pid}", "group": g, "fmt": "jpg", "date": str(s), "scene_id": pid,
                    "path": f"{folder}/사진/{name}.jpg"})  # fmt: skip
        ids[f"photo{j}"] = f"photo-{pid}"
    mid = f"{g}-meet"
    photos.append(
        {
            "id": mid,
            "seed": _seed(mid),
            "prompt": prompt("meeting_room"),
            "width": 1216,
            "height": 832,
        }
    )

    # 상황보고 1보·2보·최종보 (하루짜리는 1보·최종보)
    stages = [("1보", s, 0.35), ("2보", s + (e - s) / 2, 0.7), ("최종보", e, 1.0)]
    if s == e:
        stages = [("1보", s, 0.5), ("최종보", e, 1.0)]
    if dz.ongoing:  # 진행 중: 마지막 보고(2보)가 지금까지의 누적 값
        stages = [("1보", s, 0.45), ("2보", e, 1.0)]
    for n, day, ratio in stages:
        sf = _stage(F, ratio)
        fmt = "hwpx" if (n == "최종보" and s.year >= 2024) else "hwp"
        rid = f"{g}-report-{n}"
        ids[f"report-{n}"] = rid
        span = (day - s).days  # 최종보는 사건 전체 기간에 걸쳐, 1보는 첫날
        tl_rows = [[f"{s + timedelta(days=span * j // 4):%m.%d.} {h:02d}:{m:02d}", a, ag]
                   for j, ((h, m), a, ag) in enumerate(zip(
            [(6, 0), (9, 30), (13, 0), (17, 40), (21, 10)],
            ["상황판단회의 개최", "대응 단계 조정", "현장 지원반 파견", "관계기관 합동 점검", "야간 대응 체계 전환"],
            [DEPT, "중앙대책본부", "국가안전관리부", "합동", region], strict=False))]  # fmt: skip
        sections = [
            (
                "개요",
                {
                    "재난": dz.name,
                    "기간": f"{dz.start}~" if n != "최종보" else f"{dz.start}~{dz.end}",
                    "지역": f"{region} {', '.join(dists)}",
                    "보고_기준": f"{day} 18:00",
                },
                7,
            ),  # fmt: skip
            (
                "발생 상황",
                {
                    "상황": k["situation"],
                    **{a: b for a, b in sf.items() if any(f in a for f in FIXED)},
                },
                7,
            ),
            ("피해 상황", {a: b for a, b in sf.items() if not any(f in a for f in FIXED)}, 8),
            ("대응 경과", {"내용": "아래 표의 시간대별 조치 요약과 대응 수준 변화"}, 5),
            (
                "주요 조치사항",
                {
                    "조치": k["actions"],
                    "참여기관": ", ".join(k["agencies"][:4]),
                    "재난문자": f"{round(F.get('재난문자', 10) * ratio)}건 발송",
                },
                9,
            ),  # fmt: skip
            (
                "향후 계획",
                {
                    "내용": "피해 조사·복구 체계로 전환"
                    if n == "최종보"
                    else "확산 방지와 추가 피해 예방에 총력"
                },
                5,
            ),
        ]
        if n == "최종보":
            sections.insert(5, ("평가 및 개선 사항", {"잘된점": "사전 대피 안내로 인명피해 최소화",
                                                 "개선점": "취약계층 이동 지원 인력 부족, 상황 전파 지연 일부 발생"}, 6))  # fmt: skip
        out.append({
            "id": rid, "group": g, "fmt": fmt, "date": str(day),
            "path": f"{folder}/상황보고/{_noisy_name(f'{dz.name} 상황보고({n})', fmt, day, rng)}",
            "title": f"{dz.name} 상황보고({n})", "byline": f"{day} · {DEPT} 상황팀",
            "sections": sections, "tables": [{"after": "대응 경과", "header": TL, "rows": tl_rows}],
            "images": ([{"scene_id": f"{g}-p1", "after": "피해 상황",
                         "caption": f"<사진 1> {dists[0]} 현장({day.month}. {day.day}.)"}] if n == "최종보" else []),
        })  # fmt: skip

    # 피해 현황 집계 (엑셀)
    nums = {a: b for a, b in F.items() if isinstance(b, int) and not any(f in a for f in FIXED)
            and a != "재난문자"}  # fmt: skip
    cols = list(nums)[:6]
    split = {c: _split(nums[c], len(dists), _rng(g, c)) for c in cols}
    rows = [[dd, *[split[c][i] for c in cols]] for i, dd in enumerate(dists)]
    sheets = [{"name": "피해총괄", "title": f"{dz.name} 피해 총괄 ({_dot(e)} 18:00 기준)",
               "header_rows": [["시군구", *[c.replace("_", " ") for c in cols]]], "rows": rows,
               "total_row": ["합계", *[nums[c] for c in cols]]}]  # fmt: skip
    evac = F.get("대피_주민") or F.get("이재민_명") or F.get("고립_주민")
    if evac:
        sh_rows = []
        for dd, part in zip(dists, _split(evac, len(dists), _rng(g, "evac")), strict=True):
            names = _shelters(dd, 3, _rng(g, dd))
            sh_rows += [
                [dd, nm, v, ""]
                for nm, v in zip(names, _split(part, 3, _rng(g, dd, 1)), strict=True)
            ]
        sheets.append({"name": "대피현황", "title": "대피소별 대피 인원",
                       "header_rows": [["시군구", "대피소", "인원(명)", "비고"]], "rows": sh_rows,
                       "total_row": ["합계", "", evac, ""]})  # fmt: skip
    ag = k["agencies"]
    staff = F.get("진화_인력") or F.get("안전관리_인력") or rng.randint(800, 4000)
    sheets.append({"name": "동원현황", "title": "인력·장비 동원 현황",
                   "header_rows": [["기관", "인력(명)", "장비(대)"]],
                   "rows": [[a, v, rng.randint(5, 120)] for a, v in zip(ag, _split(staff, len(ag), _rng(g, "st")), strict=True)],
                   "total_row": ["합계", staff, ""]})  # fmt: skip
    did = f"{g}-damage-xlsx"
    ids["damage"] = did
    out.append({"id": did, "group": g, "fmt": "xlsx", "date": str(e if dz.ongoing else e + timedelta(days=1)),
                "path": f"{folder}/{_noisy_name(f'{dz.name} 피해현황 집계', 'xlsx', e, rng)}", "sheets": sheets})  # fmt: skip

    # 재난문자 발송 내역 (엑셀)
    n_sms = F.get("재난문자", 10)
    sms_rows = []
    for i in range(n_sms):
        day = s + timedelta(days=(i * max(1, (e - s).days + 1)) // n_sms)
        dd = dists[i % len(dists)]
        sms_rows.append([f"{day} {6 + (i * 7) % 15:02d}:{(i * 13) % 60:02d}", f"{region} {dd}", f"{region} {dd}청",
                         rng.choice(k["sms"]).format(d=dd, v=rng.choice(DONGS))])  # fmt: skip
    v = DONGS[idx % len(DONGS)]
    t = f"{9 + idx % 8}:{(idx * 7) % 60:02d}"
    must_sms = k["must_sms"].format(d=dists[0], v=v, t=t)
    sms_rows[min(3, n_sms - 1)] = [
        f"{s} {t}",
        f"{region} {dists[0]}",
        f"{region} {dists[0]}청",
        must_sms,
    ]
    sid = f"{g}-sms-xlsx"
    ids["sms"] = sid
    out.append({"id": sid, "group": g, "fmt": "xlsx", "date": str(e),
                "path": f"{folder}/재난문자 발송내역({dz.name.replace(chr(39), '')}).xlsx",
                "sheets": [{"name": "발송내역", "title": f"{dz.name} 재난문자 발송 내역",
                            "header_rows": [["발송 일시", "대상 지역", "발송 기관", "문구"]], "rows": sms_rows}]})  # fmt: skip

    # 상황 접수 일지 (엑셀): 시각·접수 경로·내용·조치·처리 — 상황실 근무자가 쓰는 표
    log_rows = []
    days = max(1, (e - s).days + 1)
    kinds_txt = {"호우": ["도로 침수", "하천 범람 우려", "토사 유출", "지하차도 물 고임"],
                 "태풍": ["간판 낙하", "가로수 쓰러짐", "정전", "선박 결박 요청"],
                 "대설": ["도로 고립", "비닐하우스 붕괴", "차량 고립", "제설 요청"],
                 "산불": ["연기 신고", "불씨 재발화", "대피 요청", "도로 통제 요청"],
                 "폭염": ["온열질환 의심", "쉼터 냉방 고장", "독거 어르신 연락 두절", "가축 폐사"],
                 "지진": ["벽체 균열", "낙하물", "가스 냄새", "엘리베이터 갇힘"],
                 "화학사고": ["악취 신고", "눈 따가움", "통제선 문의", "대피 문의"],
                 "다중밀집": ["인파 밀집", "길 잃은 아이", "응급환자", "교통 혼잡"]}[dz.kind]  # fmt: skip
    for i in range(rng.randint(40, 90)):
        day = s + timedelta(days=i % days)
        log_rows.append([f"{day} {(7 + i * 5) % 24:02d}:{(i * 17) % 60:02d}", rng.choice(["119 이첩", "112 이첩", "지자체 보고", "주민 전화", "현장 보고"]),
                         f"{rng.choice(dists)} {rng.choice(DONGS)} {rng.choice(kinds_txt)}",
                         rng.choice(["현장 출동", "관계기관 전파", "주민 대피 안내", "통제 조치", "확인 중"]),
                         rng.choice(["완료", "완료", "완료", "진행 중"])])  # fmt: skip
    log_rows.sort(key=lambda r: r[0])  # 일지는 시간순
    out.append({"id": f"{g}-log-xlsx", "group": g, "fmt": "xlsx", "date": str(e),
                "path": f"{folder}/상황 접수 일지_{dz.name.replace(chr(39), '')}.xlsx",
                "sheets": [{"name": "접수일지", "title": f"{dz.name} 상황 접수·처리 일지",
                            "header_rows": [["접수 일시", "경로", "내용", "조치", "처리"]], "rows": log_rows}]})  # fmt: skip

    # 중대본 회의자료 (PPT)
    mday = s + (e - s) / 2
    stats = [(a.replace("_", " "), _num(b)) for a, b in list(_stage(F, 0.7).items())[:4]]
    pid = f"{g}-hq-pptx"
    ids["hq"] = pid
    out.append({
        "id": pid, "group": g, "fmt": "pptx", "date": str(mday),
        "path": f"{folder}/중대본 회의자료({mday.month}.{mday.day}.)_{dz.name.replace(chr(39), '')}.pptx",
        "meta": {"title": f"{dz.name} 대처 상황", "sub": "중앙재난안전대책본부 회의 자료",
                 "date": f"{_dot(mday)} 10:00", "dept": f"국가안전관리부 {DEPT}"},
        "slides": [
            {"title": "상황 개요", "key": k["situation"], "stats": stats,
             "bullets": [f"기간: {dz.start}~", f"지역: {region} {', '.join(dists)}", "대응: 중앙대책본부 가동"],
             "image": f"{g}-p1", "caption": f"{dists[0]} 현장"},
            {"title": "주요 조치", "key": "관계기관 총력 대응 중",
             "bullets": [a.strip() for a in k["actions"].split(",")] + ["- 2시간 간격 상황 공유"],
             "image": f"{g}-meet", "caption": "중앙대책본부 회의"},
            {"title": "인력·장비 동원", "key": f"인력 {staff:,}명 투입",
             "table": {"header": ["기관", "인력(명)"],
                       "rows": [[a, b] for a, b in zip(ag, _split(staff, len(ag), _rng(g, "st")), strict=True)]},
             "bullets": ["취약 지역 우선 배치", "- 교대 근무로 24시간 유지"]},
            {"title": "향후 조치", "key": "추가 피해 예방과 신속한 복구 준비",
             "bullets": ["취약계층 보호 강화", "피해 조사 착수 준비", "- 중앙·지방 합동 조사단", "복구 재원 검토"]},
        ],
    })  # fmt: skip

    # 진행 중 사건: 마무리 뒤에 나오는 문서(보도자료·복구계획·지원금·공문·카톡 최종보)는 아직 없다
    if dz.ongoing:
        return out, photos, {"must_sms": must_sms, **ids}

    # 보도자료 (PDF)
    thanks = PRESS_THANKS[idx % len(PRESS_THANKS)].format(r=dists[0])
    prid = f"{g}-press"
    ids["press"] = prid
    out.append({
        "id": prid, "group": g, "fmt": "pdf", "date": str(e),
        "path": f"{folder}/보도자료_{dz.name.replace(chr(39), '')} 대응 결과({e.month}.{e.day}.).pdf",
        "title": f"{dz.name}, 범정부 총력 대응으로 상황 마무리", "byline": f"보도자료 · {_dot(e)} · {DEPT}",
        "sections": [("요약", {"내용": f"{dz.name} 대응 결과와 향후 지원 계획"}, 4),
                     ("주요 내용", {a: b for a, b in F.items() if a != "재난문자"}, 8),
                     ("대응 경과", {"조치": k["actions"]}, 6),
                     ("주민 지원", {"지원": "임시주거시설, 구호물품, 재난심리 상담, 생활안정지원금"}, 6),
                     ("담당 부서", {"부서": f"국가안전관리부 {DEPT}", "담당": "상황팀장 강도윤"}, 2)],
        "must": {"주요 내용": [thanks]},
    })  # fmt: skip

    # 복구계획(한글) + 재난지원금 산정(엑셀)
    total = rng.randint(120, 1800)
    items = ["시설 복구", "주택 복구 지원", "공공시설 복구"]
    amounts = _split(total, 3, _rng(g, "rec"))
    rec_day = e + timedelta(days=rng.randint(12, 25))
    rcid = f"{g}-recovery"
    ids["recovery"] = rcid
    if rec_day <= TODAY:
        out.append({
            "id": rcid, "group": g, "fmt": "hwp", "date": str(rec_day),
            "path": f"{folder}/{_noisy_name(f'{dz.name} 피해 복구계획(안)', 'hwp', rec_day, rng)}",
            "title": f"{dz.name} 피해 복구계획(안)", "byline": f"{_dot(rec_day)} · 복구지원팀",
            "sections": [("추진 배경", {a: b for a, b in F.items() if a != "재난문자"}, 7),
                         ("피해 조사 결과", {"조사": "중앙·지방 합동조사로 분야별 피해 확정"}, 6),
                         ("복구 원칙", {"원칙": "응급 복구 우선, 재발 방지형 개선 복구, 주민 생계 회복"}, 5),
                         ("복구 사업", {"총사업비_억원": total, "주요사업": ", ".join(items)}, 7),
                         ("추진 일정", {"응급": "1개월 내", "항구": "다음 해 말"}, 4)],
            "tables": [{"after": "복구 사업", "header": ["사업", "사업비(억원)", "주관"],
                        "rows": [[a, b, c] for a, b, c in zip(items, amounts, [region, ", ".join(dists), region], strict=True)]
                        + [["합계", total, ""]]}],
        })  # fmt: skip
        ids["recovery_total"] = total
        hh = F.get("이재민_세대") or F.get("주택_전소") or F.get("시설_피해")
        if hh:
            parts = _split(hh, len(dists), _rng(g, "hh"))
            rows = []
            for dd, p in zip(dists, parts, strict=True):
                full, half = round(p * 0.3), round(p * 0.25)
                flood = p - full - half
                rows.append([dd, full, half, flood, full * 1600 + half * 800 + flood * 300])
            sheets = [{"name": "산정총괄", "title": f"{dz.name} 재난지원금 산정 (단위: 세대, 만원)",
                       "header_rows": [["시군구", "피해 세대", "", "", "지원금"], ["", "전파", "반파", "침수", "(만원)"]],
                       "merges": ["A2:A3", "B2:D2"], "rows": rows,
                       "total_row": ["합계", sum(r[1] for r in rows), sum(r[2] for r in rows),
                                     sum(r[3] for r in rows), sum(r[4] for r in rows)]},
                      {"name": "지원기준", "title": "세대당 지원 단가",
                       "header_rows": [["구분", "단가(만원)", "근거"]],
                       "rows": [["전파", 1600, "재난지원 기준(가상)"], ["반파", 800, "〃"], ["침수", 300, "〃"]]}]  # fmt: skip
            ids["aid_total"] = sum(r[4] for r in rows)
            out.append({"id": f"{g}-aid-xlsx", "group": g, "fmt": "xlsx", "date": str(rec_day),
                        "path": f"{folder}/재난지원금 산정내역_{dz.name.replace(chr(39), '')}.xlsx", "sheets": sheets})  # fmt: skip
            ids["aid"] = f"{g}-aid-xlsx"

    # 스캔 공문
    lday = e + timedelta(days=2)
    doc_no = f"{DEPT}-{1000 + idx * 137 + rng.randint(1, 99)} ({_dot(lday)})"
    ids["letter"], ids["doc_no"] = f"{g}-letter", doc_no
    out.append({
        "id": f"{g}-letter", "group": g, "fmt": "scan", "date": str(lday),
        "path": f"{folder}/스캔_{dz.name.replace(chr(39), '')} 피해주민 지원 협조 요청.pdf", "doc_no": doc_no,
        "title": f"{dz.name} 피해 주민 지원 협조 요청", "byline": f"수신: {region}지사 · 발신: 국가안전관리부장관",
        "sections": [("관련", {"근거": "재난 및 안전관리 기본법(가상 인용)"}, 2),
                     ("요청 사항", {"내용": "임시주거시설 운영, 구호물품 지원, 재난심리 상담, 세제 감면 안내",
                                "대상": ", ".join(dists)}, 7),
                     ("회신", {"기한": _dot(lday + timedelta(days=7)), "담당": "복구지원팀"}, 2)],
    })  # fmt: skip

    # 휴대폰으로 찍은 최종보 (세 건에 한 번)
    if idx % 3 == 0:
        out.append({"id": f"{g}-phone", "group": g, "fmt": "phone", "date": str(e), "of": f"{g}-report-최종보",
                    "path": f"카톡 받은 파일/KakaoTalk_{e:%Y%m%d}_{rng.randint(100000, 235959)}.jpg"})  # fmt: skip
        ids["phone"] = f"{g}-phone"
    return out, photos, {"must_sms": must_sms, "thanks": thanks, **ids}


# ───────── 행사 틀 ─────────

EVENT_SCENE = {"sinmu": "townhall", "townhall": "townhall", "visit": "site_visit_group",
               "perf": "small_meeting", "volunteer": "volunteer_cleanup", "award": "award_ceremony"}  # fmt: skip
# 분기 차담회는 카페마다 다른 장면 (사진 1: 서 있는 단체, 사진 2: 탁자 위)
CAFE_SCENES = {"2024-cafe-q3": ("cafe_river_group", "cafe_river_table"),
               "2024-cafe-q4": ("cafe_book_group", "cafe_book_table"),
               "2025-cafe-q1": ("cafe_bakery_group", "cafe_bakery_table")}  # fmt: skip


def event_specs(ev) -> tuple[list[dict], list[dict], dict]:
    d = _d(ev.date)
    kind = ev.key.split("-")[1]
    folder = f"행사·조직/{d.year}/{d:%Y-%m} {ev.name}"
    g = ev.key
    rng = _rng(g)
    photos, out, ids = [], [], {}
    for j in (1, 2):
        sc = CAFE_SCENES[g][j - 1] if g in CAFE_SCENES else EVENT_SCENE[kind]
        pid = f"{g}-p{j}"
        kw = {"n": max(4, min(ev.people, 8))} if "{n}" in SCENES[sc] else {}
        photos.append(
            {
                "id": pid,
                "seed": _seed(pid),
                "prompt": prompt(sc, **kw),
                "width": 1216,
                "height": 832,
            }
        )
        name = (
            f"{d:%Y%m%d}_{ev.name.replace(' ', '')}_{j}"
            if j == 1
            else f"IMG_{rng.randint(1000, 9999)}"
        )
        out.append({"id": f"photo-{pid}", "group": g, "fmt": "jpg", "date": ev.date, "scene_id": pid,
                    "path": f"{folder}/사진/{name}.jpg"})  # fmt: skip
        ids[f"photo{j}"] = f"photo-{pid}"
    owner = ["한지우", "류가은", "배수아", "문태오", "표서윤"][len(g) % 5]
    if kind != "award":
        pday = d - timedelta(days=rng.randint(7, 14))
        out.append({
            "id": f"{g}-plan", "group": g, "fmt": "hwp", "date": str(pday),
            "path": f"{folder}/{_noisy_name(f'{ev.name} 추진 계획(안)', 'hwp', pday, rng)}",
            "title": f"{DEPT} {ev.name} 추진 계획(안)", "byline": f"{_dot(pday)} · {PEOPLE[owner][1]} {owner}",
            "sections": [("추진 배경", {"배경": "업무 공유와 조직 소통 강화 필요"}, 5),
                         ("추진 목적", {k: v for k, v in ev.facts.items() if k in ("주제", "형식", "체험", "활동")}, 4),
                         ("행사 개요", {"일시": ev.date, "장소": ev.place, "참석": f"{ev.people}명", "준비": f"{owner} 주무관"}, 6),
                         ("세부 운영 방안", {"내용": "사전 의견 수렴, 안전 관리, 이동 동선 확인"}, 6),
                         ("소요 예산", {"재원": "부서 운영비", "1인": f"{rng.choice([10, 15, 20])},000원"}, 3),
                         ("유의 사항", {"내용": "재난 발생 시 즉시 복귀, 청탁금지법 기준 준수"}, 4)],
        })  # fmt: skip
        ids["plan"] = f"{g}-plan"
        rday = d + timedelta(days=rng.randint(2, 6))
        if rday <= TODAY:
            out.append({
                "id": f"{g}-result", "group": g, "fmt": "hwp", "date": str(rday),
                "path": f"{folder}/{_noisy_name(f'{ev.name} 결과 보고', 'hwp', rday, rng)}",
                "title": f"{DEPT} {ev.name} 결과 보고", "byline": f"{_dot(rday)} · {PEOPLE[owner][1]} {owner}",
                "sections": [("행사 개요", {"일시": ev.date, "장소": ev.place, "참석": f"{ev.people}명"}, 5),
                             ("진행 내용", dict(ev.facts), 7),
                             ("주요 성과", {"내용": "부서 간 이해 증진, 개선 의견 수렴"}, 6),
                             ("현장 사진", {}, 1),
                             ("향후 계획", {"내용": "개선 의견 반영, 정례화 검토"}, 4)],
                "images": [{"scene_id": f"{g}-p1", "after": "현장 사진",
                            "caption": f"<사진 1> {ev.name}({d.month}. {d.day}.)"}],
            })  # fmt: skip
            ids["result"] = f"{g}-result"
    if kind in ("townhall", "perf"):
        out.append({
            "id": f"{g}-pptx", "group": g, "fmt": "pptx", "date": ev.date,
            "path": f"{folder}/{ev.name} 발표자료.pptx",
            "meta": {"title": ev.name, "sub": "발표 자료", "date": _dot(d), "dept": f"국가안전관리부 {DEPT}"},
            "slides": [
                {"title": "추진 개요", "key": next(iter(ev.facts.values())),
                 "bullets": [f"일시: {_dot(d)}", f"장소: {ev.place}", f"대상: {ev.people}명"], "image": f"{g}-p2"},
                {"title": "주요 내용", "key": "한 해의 성과와 과제 공유",
                 "bullets": [f"{a.replace('_', ' ')}: {b}" for a, b in ev.facts.items()] + ["- 질의응답"]},
                {"title": "향후 과제", "key": "현장 중심 재난 대응 역량 강화",
                 "bullets": ["상황 전파 체계 개선", "- 재난문자 문구 표준화", "훈련 내실화"]},
            ],
        })  # fmt: skip
        ids["pptx"] = f"{g}-pptx"
    if kind == "award":
        out.append({
            "id": f"{g}-press", "group": g, "fmt": "pdf", "date": ev.date,
            "path": f"{folder}/보도자료_{ev.name}.pdf", "title": f"국가안전관리부, {ev.facts['상']} 수상",
            "byline": f"보도자료 · {_dot(d)} · {DEPT}",
            "sections": [("주요 내용", {"상": ev.facts["상"], "장소": ev.place}, 6),
                         ("수상 배경", {"사례": "하늬강 범람 사전 대피, 산불 대피 신속 전파"}, 6),
                         ("소감", {"과장": "윤서진"}, 3)],
        })  # fmt: skip
        ids["press"] = f"{g}-press"
    return out, photos, ids


# ───────── 정기 업무 (연도별·분기별) ─────────

SMS_TYPES = ["호우", "태풍", "대설", "산불", "폭염", "지진", "화학사고", "다중밀집", "기타"]


def _sms_rows(year: int) -> list[list]:
    """한 해의 월별·유형별 재난문자 건수 행 [월, 유형별…, 계] (연도 통계·여러 해 요약이 같은 값)."""
    g = f"routine-{year}"
    last_month = 12 if year < TODAY.year else TODAY.month - 1
    rows = []
    for m in range(1, last_month + 1):
        cnt = {t: 0 for t in SMS_TYPES}
        for x in DISASTERS:
            if _d(x.start).year == year and _d(x.start).month == m:
                cnt[x.kind] += x.facts.get("재난문자", 0)
        cnt["기타"] = _rng(g, "sms", m).randint(2, 15)
        rows.append([f"{m}월", *[cnt[t] for t in SMS_TYPES], sum(cnt.values())])
    return rows


def routine_specs(year: int) -> tuple[list[dict], dict]:
    g = f"routine-{year}"
    rng = _rng(g)
    out, ids = [], {}
    base = f"정기업무/{year}"

    # 대피소 지정 현황 (연 1회, 대형 시트)
    rows = []
    for region, dists in REGIONS.items():
        for dd in dists:
            for nm in _shelters(dd, 14, _rng(g, dd)):
                cap = _rng(g, dd, nm).randint(40, 900)
                rows.append([region, dd, nm, f"{region} {dd} {rng.choice(DONGS)} {rng.randint(1, 300)}",
                             cap, rng.choice(["지진옥외", "실내구호", "실내구호", "임시주거"])])  # fmt: skip
    ids["shelter_row"] = rows[17]
    out.append({"id": f"{g}-shelter-xlsx", "group": g, "fmt": "xlsx", "date": f"{year}-02-15",
                "path": f"{base}/대피소/{year}년 대피소 지정 현황.xlsx",
                "sheets": [{"name": f"{year} 지정현황", "title": f"{year}년 대피소 지정 현황 (가상)",
                            "header_rows": [["광역", "시군구", "시설명", "주소", "수용 인원(명)", "유형"]],
                            "rows": rows, "total_row": ["합계", "", "", "", sum(r[4] for r in rows), ""]}]})  # fmt: skip
    ids["shelter"] = f"{g}-shelter-xlsx"

    # 안전점검 대상·결과
    rows = []
    for i in range(80):
        dd = DIST_ALL[i % len(DIST_ALL)]
        grade = rng.choice(["A", "B", "B", "C", "C", "D"])
        rows.append([f"{year}-{(i % 9) + 3:02d}-{(i % 27) + 1:02d}", dd,
                     rng.choice(["교량", "지하차도", "옹벽", "급경사지", "노후 청사", "체육관"]) + f" {i + 1}",
                     grade, "보수 필요" if grade in ("C", "D") else "이상 없음"])  # fmt: skip
    out.append({"id": f"{g}-inspect-xlsx", "group": g, "fmt": "xlsx", "date": f"{year}-10-30",
                "path": f"{base}/안전점검/{year} 안전점검 결과.xlsx",
                "sheets": [{"name": "점검결과", "title": f"{year}년 재난취약시설 안전점검 결과",
                            "header_rows": [["점검일", "시군구", "시설", "등급", "조치"]], "rows": rows},
                           {"name": "등급별 요약", "title": "등급별 시설 수",
                            "header_rows": [["등급", "시설 수"]],
                            "rows": [[gr, sum(1 for r in rows if r[3] == gr)] for gr in "ABCD"]}]})  # fmt: skip
    ids["inspect_d"] = sum(1 for r in rows if r[3] == "D")
    ids["inspect"] = f"{g}-inspect-xlsx"

    # 장비·물자 비축 (분기별)
    items = [
        "응급구호세트",
        "모포",
        "생수(2L)",
        "실내구호텐트",
        "양수기",
        "모래주머니",
        "방진마스크",
        "발전기",
    ]
    for q in (1, 2, 3, 4):
        qd = date(year, q * 3, 28)
        if qd > TODAY:
            break
        rows = [
            [it, dd, _rng(g, q, it, dd).randint(20, 3000)] for it in items for dd in DIST_ALL[::4]
        ]
        out.append({"id": f"{g}-stock-q{q}", "group": g, "fmt": "xlsx", "date": str(qd),
                    "path": f"{base}/비축물자/{year}년 {q}분기 재난물자 비축 현황.xlsx",
                    "sheets": [{"name": f"{q}분기", "title": f"{year}년 {q}분기 재난관리 물자 비축 현황",
                                "header_rows": [["품목", "시군구", "수량"]], "rows": rows}]})  # fmt: skip
        if q == 3:
            ids["stock_q3_row"] = rows[5]
            ids["stock_q3"] = f"{g}-stock-q3"

    # 예산 집행 (월별 시트)
    budget_items = ["상황실 운영", "재난문자 시스템 유지", "훈련 운영", "물자 구입", "교육·홍보"]
    sheets = []
    last_month = 12 if year < TODAY.year else TODAY.month - 1
    for m in range(1, last_month + 1):
        sheets.append({"name": f"{m}월", "title": f"{year}년 {m}월 예산 집행 내역 (단위: 천원)",
                       "header_rows": [["사업", "예산", "집행", "잔액"]],
                       "rows": [[b, bud := _rng(g, m, b).randint(5000, 90000), ex := round(bud * _rng(g, m, b, 1).uniform(0.4, 1.0)), bud - ex]
                                for b in budget_items]})  # fmt: skip
    out.append({"id": f"{g}-budget-xlsx", "group": g, "fmt": "xlsx", "date": f"{year}-{last_month:02d}-28",
                "path": f"{base}/예산/{year} 예산 집행 내역(월별).xlsx", "sheets": sheets})  # fmt: skip

    # 재난문자 발송 통계 (월별·유형별)
    types = SMS_TYPES
    rows = _sms_rows(year)
    out.append({"id": f"{g}-smsstat-xlsx", "group": g, "fmt": "xlsx", "date": f"{year}-{last_month:02d}-28",
                "path": f"{base}/재난문자/{year} 재난문자 발송 통계.xlsx",
                "sheets": [{"name": "월별", "title": f"{year}년 재난문자 월별·유형별 발송 건수",
                            "header_rows": [["월", *types, "계"]], "rows": rows,
                            "total_row": ["합계", *[sum(r[i + 1] for r in rows) for i in range(len(types))],
                                          sum(r[-1] for r in rows)]}]})  # fmt: skip

    # 연도별 요약 (올해만): 연도마다 파일이 따로라 '연도별로 정리' 질문에 네 해가 다 안 잡힘
    # → 실무에서 만드는 여러 해 요약표 (값은 연도별 통계와 같음, 2026-11-30)
    if year == TODAY.year:
        years = list(range(2023, year + 1))
        yrows = []
        for y in years:
            mr = _sms_rows(y)
            yrows.append([f"{y}년" + (f"(1~{len(mr)}월)" if len(mr) < 12 else ""),
                          *[sum(r[i + 1] for r in mr) for i in range(len(types))], sum(r[-1] for r in mr)])  # fmt: skip
        out.append({"id": f"{g}-smsyears-xlsx", "group": g, "fmt": "xlsx", "date": f"{year}-{last_month + 1:02d}-05",
                    "path": f"{base}/재난문자/연도별 재난문자 발송 실적({years[0]}~{year}).xlsx",
                    "sheets": [{"name": "연도별", "title": f"연도별·유형별 재난문자 발송 실적 ({years[0]}~{year})",
                                "header_rows": [["연도", *types, "계"]], "rows": yrows}]})  # fmt: skip
        ids["smsyears"] = f"{g}-smsyears-xlsx"

    # 여름철·겨울철 자연재난 대책 (계획서)
    for season, md, focus in (
        ("여름철", "05-10", "호우·태풍·폭염"),
        ("겨울철", "11-12", "대설·한파"),
    ):
        dd = date.fromisoformat(f"{year}-{md}")
        if dd > TODAY:
            continue
        prev = [x.name for x in DISASTERS if _d(x.start).year == year - 1]
        sid = f"{g}-{'summer' if season == '여름철' else 'winter'}"
        out.append({
            "id": sid, "group": g, "fmt": "hwp", "date": str(dd),
            "path": f"{base}/대책/{year}년 {season} 자연재난 대책.hwp",
            "title": f"{year}년 {season} 자연재난 대책", "byline": f"{_dot(dd)} · {DEPT} 대비훈련팀",
            "sections": [("추진 배경", {"전년_주요재난": ", ".join(prev) or "없음", "대상": focus}, 7),
                         ("기간", {"기간": "5. 15.~10. 15." if season == "여름철" else "11. 15.~다음 해 3. 15."}, 3),
                         ("중점 추진 과제", {"과제": "인명피해 우려 지역 사전 대피, 취약시설 점검, 상황 전파 체계 개선"}, 9),
                         ("분야별 대책", {"분야": focus}, 8),
                         ("추진 체계", {"주관": DEPT, "협조": "관계부처·지자체"}, 4)],
        })  # fmt: skip
        ids[sid.split("-")[-1]] = sid

    # 훈련 계획(한글)·결과(PPT)
    tday = date(year, 5 if year % 2 else 10, 20)
    if tday <= TODAY:
        out.append({
            "id": f"{g}-drill-plan", "group": g, "fmt": "hwp", "date": str(tday - timedelta(days=30)),
            "path": f"{base}/훈련/{year} 안전한국훈련 계획.hwp",
            "title": f"{year}년 재난대응 안전한국훈련 기본계획", "byline": f"{_dot(tday - timedelta(days=30))} · 대비훈련팀",
            "sections": [("훈련 개요", {"일시": str(tday), "유형": rng.choice(["지진", "호우", "화학사고", "다중밀집"])}, 6),
                         ("훈련 시나리오", {"단계": "상황 접수 → 전파 → 대피 → 복구"}, 8),
                         ("참여 기관", {"기관": "소방·경찰·지자체·군·민간단체"}, 4),
                         ("평가 방법", {"방법": "관찰 평가표, 사후 강평"}, 5)],
        })  # fmt: skip
        out.append({
            "id": f"{g}-drill-pptx", "group": g, "fmt": "pptx", "date": str(tday + timedelta(days=7)),
            "path": f"{base}/훈련/{year} 안전한국훈련 결과보고.pptx",
            "meta": {"title": f"{year} 안전한국훈련 결과", "sub": "결과 보고", "date": _dot(tday + timedelta(days=7)),
                     "dept": f"국가안전관리부 {DEPT}"},
            "slides": [{"title": "훈련 결과", "key": "상황 전파 시간 단축, 대피 안내 누락 일부 발견",
                        "stats": [("참여 기관", f"{rng.randint(12, 40)}개"), ("참여 인원", f"{rng.randint(300, 2500):,}명")],
                        "bullets": ["상황 접수부터 전파까지 단계별 점검", "- 관찰 평가 결과 반영"]},
                       {"title": "개선 과제", "key": "다음 훈련까지 보완",
                        "bullets": ["대피 안내 다중화", "취약계층 이동 지원", "- 담당자 1:1 지정"]}],
        })  # fmt: skip
        ids["drill"] = f"{g}-drill-pptx"

    # 국정감사 요구자료 (10월)
    kday = date(year, 10, 7)
    if kday <= TODAY:
        past = [
            x
            for x in DISASTERS
            if _d(x.start).year < year or (_d(x.start).year == year and _d(x.start) < kday)
        ]
        rows = [
            [x.start[:4], x.name, x.kind, x.facts.get("사망", 0), x.facts.get("재난문자", 0)]
            for x in past
        ]
        out.append({"id": f"{g}-audit-xlsx", "group": g, "fmt": "xlsx", "date": str(kday),
                    "path": f"{base}/국감/{year} 국정감사 요구자료_재난 발생 현황.xlsx",
                    "sheets": [{"name": "재난현황", "title": f"{year} 국정감사 요구자료: 연도별 주요 재난 현황",
                                "header_rows": [["연도", "재난", "유형", "사망(명)", "재난문자(건)"]], "rows": rows}]})  # fmt: skip
        out.append({
            "id": f"{g}-audit-hwp", "group": g, "fmt": "hwp", "date": str(kday),
            "path": f"{base}/국감/{year} 국정감사 요구자료 답변서.hwp",
            "title": f"{year}년 국정감사 요구자료 답변서", "byline": f"{_dot(kday)} · {DEPT}",
            "sections": [("요구 사항", {"요구": "최근 주요 재난 발생 현황과 재난문자 운영 실적"}, 4),
                         ("답변", {"재난_수": len(rows), "재난문자_합계": sum(r[4] for r in rows)}, 8),
                         ("향후 개선 계획", {"내용": "재난문자 문구 표준화, 발송 지연 단축"}, 5)],
        })  # fmt: skip
        ids["audit"] = f"{g}-audit-xlsx"
        ids["audit_hwp"] = f"{g}-audit-hwp"
        ids["audit_sms"] = sum(r[4] for r in rows)
    return out, ids


def manual_specs() -> list[dict]:
    out = []
    for ver, day, change in (("제3판", "2023-03-02", "지하차도 통제 기준 신설"),
                             ("제4판", "2025-02-20", "극한호우 대응 단계와 재난문자 문구 기준 개정")):  # fmt: skip
        out.append({
            "id": f"manual-{ver}", "group": "manual", "fmt": "hwp", "date": day,
            "path": f"정기업무/매뉴얼/풍수해 위기관리 실무매뉴얼({ver}).hwp",
            "title": f"풍수해 위기관리 실무매뉴얼({ver})", "byline": f"{day} · {DEPT}",
            "sections": [("개정 이력", {"판": ver, "주요_개정": change}, 4),
                         ("목적과 적용 범위", {"범위": "호우·태풍 재난 대응"}, 5),
                         ("위기 경보 단계", {"단계": "관심·주의·경계·심각"}, 8),
                         ("단계별 조치", {"조치": "상황판단회의, 비상근무, 재난문자, 대피 명령"}, 10),
                         ("기관별 임무", {"기관": "중앙·광역·기초·유관기관"}, 8),
                         ("상황 전파 체계", {"전파": "상황실 → 관계기관 → 주민"}, 6)],
        })  # fmt: skip
    return out


# ───────── 묶음 ─────────

_CACHE: dict = {}


def _build() -> dict:
    if _CACHE:
        return _CACHE
    docs = [dict(d, group=("2024-fire" if d["id"].startswith(("fire", "photo-fire")) else "2024-cafe"))
            for d in plan_slice.specs()]  # fmt: skip
    photos = list(plan_slice.scene_requests())
    facts: dict = {}
    for i, dz in enumerate(DISASTERS):
        if dz.key == "2024-fire":
            continue
        o, p, f = disaster_specs(dz, i)
        docs += o
        photos += p
        facts[dz.key] = f
    for ev in EVENTS:
        if ev.key == "2024-cafe":
            continue
        o, p, f = event_specs(ev)
        docs += o
        photos += p
        facts[ev.key] = f
    for y in (2023, 2024, 2025, 2026):
        o, f = routine_specs(y)
        docs += o
        facts[f"routine-{y}"] = f
    docs += manual_specs()
    _CACHE.update(docs=docs, photos=photos, facts=facts)
    return _CACHE


def specs() -> list[dict]:
    return _build()["docs"]


def scene_requests() -> list[dict]:
    return _build()["photos"]


def groups() -> list[str]:
    seen: list[str] = []
    for d in specs():
        if d["group"] not in seen:
            seen.append(d["group"])
    return seen


def questions(root: str) -> list[dict]:
    """실무자 질문 (정답을 안다): 시험판 30문항 + 틀로 만든 문항."""
    from .plan_questions import full_questions, hard_questions, ongoing_questions, public_questions

    qs = plan_slice.questions(root)
    # a012 '산불 끝나고 불탄 산이랑 집 찍은 현장 사진': 전체판에는 산불이 셋 → 다른 산불의
    # 피해 현장 사진도 정답 (D-21 정답 보충, 검색 결과로 확인 2026-11-27)
    path = {s["id"]: f"{root}\\{s['path'].replace('/', chr(92))}" for s in specs()}
    for q in qs:
        if q["id"] == "a012":
            q["answers"] += [
                {"doc": path[f"photo-{k}-p2"], "pages": []} for k in ("2025-fire", "2026-fire")
            ]
        # a001 '차담회 하면서 카페에서 단체사진 찍은 거 언제·어디': 분기 차담회 셋도 카페 단체 사진
        # → 그 결과 보고·단체 사진도 정답 (2026-11-30)
        if q["id"] == "a001":
            q["answers"] += [
                {"doc": path[i], "pages": []}
                for k in CAFE_SCENES
                for i in (f"{k}-result", f"photo-{k}-p1")
                if i in path
            ]
    b = _build()
    return (
        qs
        + full_questions(root, specs(), b["facts"])
        + hard_questions(root, specs(), b["facts"])
        + public_questions(root)
        + ongoing_questions(root, specs(), b["facts"])
    )
