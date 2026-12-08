"""재난 유형별(행안부 위기관리 표준매뉴얼 분류) 정책브리핑 보도자료 받기.

실행: E:\\SATSAT 에서  .venv\\Scripts\\python -X utf8 <이 파일>
- 낱말로 검색 → 제목에 낱말이 든 것만 → 유형당 최대 PER건 (최근 것에 몰리지 않게 고르게)
- 검색: 정책브리핑 통합 검색의 보도자료 묶음(briefingroom_korea_2023), 제목에서만, 첫·가운데·끝 쪽
  (보도자료 목록의 srchWord는 본문까지 찾고 최신순이라 제목에 낱말이 든 지난 사례가 안 나옴)
- 제목 낱말만 맞고 재난과 무관한 것은 SKIP으로 거름 (2026-12-08 첫 수집에서 손으로 지운 것)
- 받는 일은 fetch_public.fetch_news (첨부 HWP·HWPX·PDF). 진행 기록은 harvest_manifest.json(--manifest)
- 화면에는 개수만
"""

from __future__ import annotations

import argparse
import json
import re
import time
import urllib.parse
from pathlib import Path

from tools.synth_admin.fetch_public import BASE, _get, fetch_news

OUT = Path(r"E:\satsat-admin-samples\공개자료")
# 제목에 낱말은 있지만 재난과 무관 (예: '저수' 문화행사, '화산섬' 세계유산, 공항 개항, 국민대차대조표)
SKIP = ("국민대차대조표", "도심난동", "세계유산", "장애인용", "개항", "문화정보원", "항해 위험물",
        "중학생", "역사.지하차도")  # fmt: skip
PER = 4

# (분류, 유형, 검색 낱말들) — 낱말 하나하나가 검색어이자 제목 거르기
THEMES = [
    ("자연", "풍수해(태풍)", ["힌남노", "카눈", "태풍 피해"]),
    ("자연", "풍수해(호우·침수)", ["극한호우", "지하차도", "하천 범람"]),
    ("자연", "지진", ["포항 지진", "경주 지진", "지진 피해"]),
    ("자연", "가뭄", ["가뭄"]),
    ("자연", "산사태", ["산사태"]),
    ("자연", "낙뢰", ["낙뢰"]),
    ("자연", "한파·대설", ["한파 피해", "대설 피해"]),
    ("자연", "폭염", ["폭염 피해", "온열질환"]),
    ("자연", "황사", ["황사"]),
    ("자연", "조류 대발생(녹조·적조)", ["녹조", "적조"]),
    ("자연", "해파리", ["해파리"]),
    ("자연", "조수(대조기·해수 범람)", ["대조기", "만조"]),
    ("자연", "우주전파", ["우주전파", "태양 흑점"]),
    ("자연", "화산", ["화산"]),
    ("사회", "산불", ["대형산불", "의성 산불", "울진 산불", "강릉 산불"]),
    ("사회", "화학사고", ["화학사고", "유해화학물질 누출"]),
    ("사회", "환경·해양오염", ["해양오염", "기름 유출"]),
    ("사회", "철도", ["열차 탈선", "철도 사고"]),
    ("사회", "다중이용시설 화재", ["물류창고 화재", "아리셀", "전기차 화재", "화재 참사"]),
    ("사회", "해양 사고", ["어선 사고", "선박 사고", "낚시어선"]),
    ("사회", "사업장", ["중대재해", "산업재해 사고"]),
    ("사회", "건축물 붕괴", ["붕괴 사고", "아파트 붕괴"]),
    ("사회", "가축전염병", ["아프리카돼지열병", "고병원성 조류인플루엔자", "구제역", "럼피스킨"]),
    ("사회", "감염병", ["코로나19 중앙재난안전대책본부", "메르스", "엠폭스"]),
    ("사회", "방송통신", ["데이터센터 화재", "통신 장애", "통신재난"]),
    ("사회", "전기·에너지", ["정전 사고", "전력수급 비상"]),
    ("사회", "수도·먹는 물", ["수돗물 유충", "급수 중단", "식수 공급"]),
    ("사회", "미세먼지", ["미세먼지 비상저감", "미세먼지 계절관리제"]),
    ("사회", "도로", ["다중추돌", "도로 살얼음"]),
    ("사회", "항공기", ["항공기 사고", "무안공항"]),
    ("사회", "가스·위험물", ["가스 폭발", "위험물"]),
    ("사회", "유·도선", ["유람선", "유도선"]),
    ("사회", "다중운집 인파", ["이태원", "인파 관리", "인파사고"]),
    ("사회", "행정정보시스템", ["행정전산망", "국가정보자원관리원"]),
    ("사회", "지반침하", ["지반침하", "땅꺼짐", "싱크홀"]),
    ("사회", "야영장·축제", ["잼버리", "지역축제 안전"]),
    ("사회", "저수지·댐", ["저수지", "댐 방류"]),
    ("사회", "승강기", ["승강기 사고"]),
    ("사회", "방사능", ["방사능 방재", "원전 사고"]),
    ("사회", "국가핵심기반", ["국가핵심기반"]),
]


def _page(word: str, p: int) -> tuple[list[int], int]:
    """통합 검색의 보도자료 묶음, 제목에서만, 50건씩. (newsId들, 전체 건수)"""
    q = urllib.parse.quote(word)
    url = (f"{BASE}/totalSearch.do?topSearchKeyword={q}&keyword={q}"
           f"&where=briefingroom_korea_2023&multiFlag=Y&range=TITLE&punit=50&scnt={p}&sort=DATE")  # fmt: skip
    text = _get(url)[0].decode("utf-8", errors="replace")
    ids = [int(n) for n in dict.fromkeys(re.findall(r"pressReleaseView\.do\?newsId=(\d+)", text))]
    m = re.search(r"전체\((\d[\d,]*)\)", text)
    return ids, int(m.group(1).replace(",", "")) if m else 0


def search(word: str) -> list[tuple[int, str]]:
    """첫 쪽·가운데·마지막 쪽 → 최근 것과 지난 사례를 함께."""
    ids, total = _page(word, 1)
    last = max(1, -(-total // 50))
    for p in sorted({(last + 1) // 2, last} - {1}):
        time.sleep(1)
        ids += [n for n in _page(word, p)[0] if n not in ids]
    return [(n, "") for n in ids]


def _title_ok(nid: int) -> bool:
    page = _get(f"{BASE}/briefing/pressReleaseView.do?newsId={nid}")[0].decode("utf-8", "replace")
    t = re.search(r"<title>(.*?)</title>", page, re.S)
    return not (t and any(w in t.group(1) for w in SKIP))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", type=Path, default=OUT.parent / "harvest_manifest.json")
    MANIFEST = ap.parse_args().manifest
    have = json.loads(MANIFEST.read_text("utf-8")) if MANIFEST.exists() else {}
    seen = {n for v in have.values() for n in v["ids"]}
    total = 0
    for group, name, words in THEMES:
        if name in have:
            continue
        found: list[int] = []
        for w in words:
            try:
                found += [n for n, _ in search(w) if n not in found and n not in seen]
            except Exception as e:  # noqa: BLE001
                print(f"  검색 실패 {name}: {type(e).__name__}", flush=True)
        found.sort()  # newsId는 시간순 → 고르게 골라 여러 해를 덮음
        step = max(1, len(found) / PER) if found else 1
        pick = list(dict.fromkeys(found[int(i * step)] for i in range(min(PER, len(found)))))
        got = 0
        for nid in pick:
            try:
                if not _title_ok(nid):
                    continue
                got += fetch_news(nid, OUT)
            except Exception as e:  # noqa: BLE001
                print(f"  받기 실패 {nid}: {type(e).__name__}", flush=True)
            time.sleep(1)
        seen.update(pick)
        have[name] = {"group": group, "found": len(found), "ids": pick, "files": got}
        MANIFEST.write_text(json.dumps(have, ensure_ascii=False, indent=1), "utf-8")
        total += got
        print(
            f"{group} {name}: 검색 {len(found)}건 → 보도자료 {len(pick)}건, 파일 {got}", flush=True
        )
    print(f"끝: 새 파일 {total}", flush=True)


if __name__ == "__main__":
    main()
