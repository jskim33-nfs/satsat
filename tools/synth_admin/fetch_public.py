"""실제 공개 문서 내려받기 (정책브리핑 보도자료 첨부 HWP·HWPX·PDF + 업무계획·재해연보·재난연감).

  .venv\\Scripts\\python -m tools.synth_admin.fetch_public [--out E:\\satsat-admin-samples\\공개자료]
  연도별 보도자료: 같은 명령 + --years 2020-2025 --per-year 20

- 정책브리핑(korea.kr) 보도자료는 공공누리 제1유형(출처 표시) — 글 자료만 쓴다(검색 평가용, 재배포 안 함).
- 받은 파일은 저장소 밖에 두고 git에 넣지 않는다. 이미 받은 파일은 건너뛴다.
- 화면에는 개수·크기만 (자료 내용은 출력하지 않음).
"""

from __future__ import annotations

import argparse
import html
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path

UA = {"User-Agent": "Mozilla/5.0 (compatible; satsat-eval/0.1)"}
BASE = "https://www.korea.kr"
# 재난 대응 보도자료 (호우·태풍·산불·대설·한파·폭염·지진·훈련), 2026-11-27 웹 검색으로 모음
NEWS_IDS = [
    156581040, 156581539, 156581918, 156581926, 156582111, 156581224, 156581250, 156580953,
    156581922, 156499203, 156556408, 156585040, 156526269, 156584766, 156584797, 156526222,
    156584337, 156789209, 156788699, 156556836, 156671265, 156543617, 156588203, 156585423,
    156555645, 156577531, 156588727, 156789140, 156585703, 156536831, 156461472,
]  # fmt: skip
DIRECT = [  # 공개 PDF (업무계획·가이드라인)
    ("행정안전부 2025 업무계획.pdf", "https://mois.go.kr/plan2025/download/2025plan.pdf"),
    # 2020~2024 업무계획 (2026-12-02 확인, 2022는 새 정부 업무보고 보도자료)
    ("행정안전부 2020 업무계획.pdf", "https://www.mois.go.kr/plan2020/download/2020plan.pdf"),
    ("행정안전부 2021 업무계획.pdf", "https://www.mois.go.kr/plan2021/download/2021plan.pdf"),
    (
        "행정안전부 2022 새정부 업무보고.pdf",
        "https://www.mois.go.kr/plan2022/download/2022report.pdf",
    ),
    ("행정안전부 2023 업무계획.pdf", "https://www.mois.go.kr/plan2023/download/plan2023_MOIS.pdf"),
    (
        "행정안전부 2023 업무계획 보도자료.pdf",
        "https://www.mois.go.kr/plan2023/download/plan2023_news_MOIS.pdf",
    ),
    ("행정안전부 2024 업무보고.pdf", "https://www.mois.go.kr/plan2024/download/2024report.pdf"),
]
# 행정안전부 누리집 > 통계 게시판(BBSMSTR_000000000014)의 연간 간행물 첨부 (2026-12-02 확인).
# 재해연보 = 자연재난 피해·복구 통계, 재난연감 = 사회재난 통계. (게시글 번호, 첨부 번호, 저장 이름)
MOIS_FILE = "https://www.mois.go.kr/cmm/fms/FileDown.do?atchFileId={}&fileSn={}"
YEARBOOKS = [
    ("FILE_00106722_jvo9gA", 0, "2020년 재해연보(자연재난).pdf"),
    ("FILE_00105934tBK5R5k", 2, "2020년 재난연감(사회재난).pdf"),
    ("FILE_00115201hy77rHu", 0, "2021년 재해연보(자연재난).pdf"),
    ("FILE_00115051EPg8X1r", 0, "2021년 재난연감(사회재난).pdf"),
    ("FILE_00115051EPg8X1r", 1, "2021년 재난연감 통계표(사회재난).xlsx"),
    ("FILE_00124108hcgug9m", 0, "2022년 재해연보(자연재난).pdf"),
    ("FILE_00124553g9p96sz", 0, "2022년 재난연감(사회재난).pdf"),
    ("FILE_00133093vdbpaR0", 0, "2023년 재해연보(자연재난).pdf"),
    ("FILE_001330612-k-Wul", 0, "2023년 재난연감(사회재난).pdf"),
    ("FILE_00141549C3LGhPz", 0, "2024년 재해연보(자연재난).pdf"),
    ("FILE_00141774W2_a_k_", 0, "2024년 재난연감(사회재난).pdf"),
    ("FILE_00144811DpxMR2W", 0, "2025년 재난·사고 피해조사.pdf"),
]  # fmt: skip
MAX_BYTES = 40 * 1024 * 1024


def _get(url: str) -> tuple[bytes, dict]:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read(MAX_BYTES + 1), dict(r.headers)


def _filename(headers: dict, fallback: str) -> str:
    cd = headers.get("Content-Disposition", "")
    m = re.search(r"filename\*=UTF-8''([^;]+)", cd) or re.search(r'filename="?([^";]+)"?', cd)
    if not m:
        return fallback
    raw = m.group(1)
    try:
        name = urllib.parse.unquote(raw, encoding="utf-8", errors="strict")
    except UnicodeDecodeError:
        name = urllib.parse.unquote(raw, encoding="cp949")
    if "%" not in raw:  # 헤더가 latin-1로 풀린 UTF-8/CP949
        b = raw.encode("latin-1", errors="ignore")
        for enc in ("utf-8", "cp949"):
            try:
                name = b.decode(enc)
                break
            except UnicodeDecodeError:
                continue
    return re.sub(r'[\\/:*?"<>|]', "_", name).strip()


def _safe(s: str) -> str:
    return re.sub(r'[\\/:*?"<>|\r\n\t]', " ", s).strip()[:60]


def fetch_news(nid: int, out: Path) -> int:
    page, _ = _get(f"{BASE}/briefing/pressReleaseView.do?newsId={nid}")
    text = page.decode("utf-8", errors="replace")
    t = re.search(r"<title>(.*?)</title>", text, re.S)
    title = _safe(html.unescape(t.group(1)).split("|")[0]) if t else str(nid)
    d = re.search(r"(20\d\d)\.(\d\d)\.(\d\d)", text)
    stamp = f"{d.group(1)}{d.group(2)}{d.group(3)}" if d else "날짜미상"
    folder = out / "정책브리핑 보도자료" / f"{stamp}_{title}"
    n = 0
    for fid in dict.fromkeys(
        re.findall(r"/common/download\.do\?fileId=(\d+)&amp;tblKey=(\w+)", text)
    ):
        url = f"{BASE}/common/download.do?fileId={fid[0]}&tblKey={fid[1]}"
        data, headers = _get(url)
        if len(data) > MAX_BYTES:
            continue
        name = _filename(headers, f"{fid[0]}.bin")
        if not name.lower().endswith((".hwp", ".hwpx", ".pdf")):
            continue
        folder.mkdir(parents=True, exist_ok=True)
        dest = folder / name
        if not dest.exists():
            dest.write_bytes(data)
            n += 1
        time.sleep(0.5)
    return n


MOIS = "A00031"  # 정책브리핑 부처 코드: 행정안전부
TOPIC_WORDS = ("호우", "태풍", "산불", "대설", "한파", "폭염", "지진", "대피", "훈련", "민방위", "인파",
               "침수", "산사태", "복구", "재난문자", "재난", "중대본", "안전점검", "풍수해", "화학")  # fmt: skip


def crawl_ids(
    pages: int, limit: int, start: str = "2021-01-01", end: str = "2026-11-27"
) -> list[int]:
    """행정안전부 보도자료 목록(start~end)을 훑어 제목에 재난 낱말이 있는 것의 newsId."""
    out: list[int] = []
    for page in range(1, pages + 1):
        url = (f"{BASE}/briefing/pressReleaseList.do?repCodeType=A&repCode={MOIS}"
               f"&startDate={start}&endDate={end}&pageIndex={page}")  # fmt: skip
        text = _get(url)[0].decode("utf-8", errors="replace")
        items = re.findall(r"pressReleaseView\.do\?newsId=(\d+)[^>]*>\s*<span class=\"text\">\s*"
                           r"<strong>([^<]+)</strong>", text)  # fmt: skip
        if not items:
            break
        for nid, title in items:
            if int(nid) not in out and any(w in title for w in TOPIC_WORDS):
                out.append(int(nid))
        if len(out) >= limit:
            break
        time.sleep(1)
    return out[:limit]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path(r"E:\satsat-admin-samples\공개자료"))
    ap.add_argument(
        "--crawl", type=int, default=0, help="목록을 훑어 더 받을 보도자료 수 (0=고정 목록만)"
    )
    ap.add_argument("--pages", type=int, default=150, help="훑을 목록 쪽 수 상한")
    ap.add_argument("--years", help="연도별로 고르기, 예: 2020-2025 (--per-year건씩)")
    ap.add_argument("--per-year", type=int, default=20)
    args = ap.parse_args()
    total = fails = 0
    ids = list(NEWS_IDS)
    if args.crawl:
        extra = [n for n in crawl_ids(args.pages, args.crawl + len(ids)) if n not in ids]
        ids += extra[: args.crawl]
        print(f"목록에서 고른 보도자료 {len(extra[: args.crawl])}건", flush=True)
    if args.years:  # 최근 것에 몰리지 않게 해마다 같은 수
        y0, y1 = (int(y) for y in args.years.split("-"))
        for y in range(y0, y1 + 1):
            # 한 해 목록을 다 훑고 고르게 뽑는다 (앞에서부터 자르면 12월 것만 남아 여름 호우가 빠짐)
            got = [n for n in crawl_ids(args.pages, 10_000, f"{y}-01-01", f"{y}-12-31")
                   if n not in ids]  # fmt: skip
            step = max(1, len(got) / args.per_year) if got else 1
            new_ids = list(
                dict.fromkeys(got[int(i * step)] for i in range(min(args.per_year, len(got))))
            )
            ids += new_ids
            print(f"{y}년 보도자료 {len(new_ids)}건", flush=True)
    for i, nid in enumerate(ids, 1):
        try:
            total += fetch_news(nid, args.out)
        except Exception as e:  # noqa: BLE001 - 한 건 실패가 전체를 멈추지 않게
            fails += 1
            print(f"  실패 {nid}: {type(e).__name__}", flush=True)
        if i % 20 == 0:
            print(f"[{i}/{len(ids)}] 받은 파일 {total}", flush=True)
        time.sleep(1)
    for name, url in DIRECT:
        dest = args.out / "공개 PDF" / name
        if dest.exists():
            continue
        try:
            data, _ = _get(url)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
            total += 1
        except Exception as e:  # noqa: BLE001
            fails += 1
            print(f"  실패 {name}: {type(e).__name__}", flush=True)
    for fid, sn, name in YEARBOOKS:
        dest = args.out / "행안부 통계 간행물" / name
        if dest.exists():
            continue
        try:
            data, _ = _get(MOIS_FILE.format(fid, sn))
            if len(data) > MAX_BYTES or len(data) < 10_000:
                raise ValueError("크기 이상")
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
            total += 1
        except Exception as e:  # noqa: BLE001
            fails += 1
            print(f"  실패 {name}: {type(e).__name__}", flush=True)
        time.sleep(1)
    print(f"끝: 받은 파일 {total} · 실패 {fails} → {args.out}", flush=True)


if __name__ == "__main__":
    main()
