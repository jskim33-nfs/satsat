"""자동차 리콜 — 한국교통안전공단_차종별 리콜대수 (공공데이터포털 파일데이터 15125831, D-48).

- 연 1회 갱신되는 CSV(제작자·차명·생산기간·리콜개시일·리콜대수·리콜사유), 2012년부터 누적.
  이용허락 제한 없음, 키 없음. ('자동차결함 리콜현황' 3048950은 최근 한 해만 있어 쓰지 않음)
- 받을 때마다 덮어쓰지 않고 쌓는다(같은 리콜은 같은 ID).
- 내려받기는 포털의 '다운로드' 버튼과 같은 요청이다: 상세 화면 → 파일 정보 → 내려받기.
  보내는 것은 데이터셋 번호뿐이다. 사용자 질의어·자료 내용은 보내지 않는다 (SECURITY 4절).
- 같은 리콜(제작자·개시일·사유가 같음)에 걸린 여러 차명은 레코드 하나로 묶는다.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import time
import urllib.parse
import urllib.request
from collections.abc import Iterable
from datetime import datetime

from satsat.sources import ExternalRecord, SourceError

PORTAL = "https://www.data.go.kr"
DATASET = "15125831"
PAGE = f"{PORTAL}/data/{DATASET}/fileData.do"
PAUSE = 0.5
TIMEOUT = 60
MAX_BYTES = 20 * 1024 * 1024
UA = "satsat-recall-sync/1"

COLUMNS = ("제작자", "차명", "생산기간(부터)", "생산기간(까지)", "리콜개시일", "리콜사유")
W_NAME, W_MAKER = 4.0, 3.0
_DETAIL_PK = re.compile(r'id="publicDataDetailPk"[^>]*value="([^"]+)"')
_PAREN = re.compile(r"\(([^()]*)\)")
_HEAD = re.compile(r"[가-힣]{2,}")  # 차명 맨 앞 한글 이름
MAX_TITLE_NAMES = 3


def _get(url: str, data: dict | None = None) -> bytes:
    body = urllib.parse.urlencode(data).encode() if data is not None else None
    req = urllib.request.Request(url, data=body, headers={"User-Agent": UA})
    time.sleep(PAUSE)
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:  # noqa: S310 (고정 https 주소)
        out = r.read(MAX_BYTES + 1)
    if len(out) > MAX_BYTES:
        raise SourceError("내려받은 파일이 너무 큽니다.")
    return out


def download_csv() -> str:
    """포털에서 현재 CSV를 받아 글자로 돌려준다 (CP949 또는 UTF-8)."""
    page = _get(PAGE).decode("utf-8", "replace")
    m = _DETAIL_PK.search(page)
    if not m:
        raise SourceError("공공데이터포털 화면 형식이 바뀌었습니다 (파일 번호를 찾지 못함).")
    info = json.loads(
        _get(
            f"{PORTAL}/tcs/dss/selectFileDataDownload.do",
            {
                "publicDataDetailPk": m.group(1),
                "publicDataPk": DATASET,
                "atchFileId": "",
                "fileDetailSn": "1",
                "publicDataTyCode": "PR0051",
            },
        )
    )
    file_id, sn = info.get("atchFileId"), info.get("fileDetailSn") or "1"
    if not info.get("status") or not file_id:
        raise SourceError("공공데이터포털이 파일 정보를 주지 않았습니다.")
    q = {"atchFileId": file_id, "fileDetailSn": sn}
    limit = json.loads(_get(f"{PORTAL}/cmm/cmm/check-limit.json", q))
    if limit.get("needCaptcha"):
        raise SourceError("공공데이터포털이 사람 확인(캡차)을 요구합니다. 나중에 다시 하세요.")
    raw = _get(f"{PORTAL}/cmm/cmm/fileDownload.do?{urllib.parse.urlencode(q)}")
    for enc in ("utf-8-sig", "cp949"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    raise SourceError("파일 글자 인코딩을 알 수 없습니다.")


def _names(name: str) -> list[str]:
    """차명 표기: 그대로 + 괄호 뺀 것 + 괄호 안(차종 코드, 영문 4자 미만은 맞춤에서 버려짐)."""
    base = _PAREN.sub(" ", name).strip()
    # 괄호 안은 영문·숫자 코드만 (예: SP2, HR EV). '(전기차)'·'(디젤)' 같은 일반어는 버림
    inner = [p.strip() for p in _PAREN.findall(name) if re.search(r"[A-Za-z0-9]", p)]
    head = _HEAD.match(base)  # '포터II 일렉트릭' → '포터', '봉고Ⅲ 전기차' → '봉고'
    return [n for n in dict.fromkeys([name, base, *inner, head[0] if head else ""]) if n]


def to_records(text: str) -> list[ExternalRecord]:
    rows = list(csv.DictReader(io.StringIO(text)))
    if rows and any(c not in rows[0] for c in COLUMNS):
        raise SourceError("파일 열 구성이 바뀌었습니다.")
    groups: dict[tuple[str, str, str], list[dict]] = {}
    for r in rows:
        r = {k: (v or "").strip() for k, v in r.items() if k}
        if not r.get("차명") or not r.get("제작자"):
            continue
        groups.setdefault((r["제작자"], r["리콜개시일"], r["리콜사유"]), []).append(r)
    out = []
    for (maker, start, reason), rs in groups.items():
        names = list(dict.fromkeys(r["차명"] for r in rs))
        periods = list(
            dict.fromkeys(f"{r['생산기간(부터)']} ~ {r['생산기간(까지)']}".strip(" ~") for r in rs)
        )
        keys = [(n, W_NAME) for name in names for n in _names(name)]
        keys.append((maker, W_MAKER))
        title = " · ".join(names[:MAX_TITLE_NAMES])
        if len(names) > MAX_TITLE_NAMES:
            title += f" 외 {len(names) - MAX_TITLE_NAMES}종"
        rid = hashlib.sha256(f"{maker}\n{start}\n{reason}".encode()).hexdigest()[:24]
        counts = [int(c) for r in rs if (c := r.get("리콜대수", "").replace(",", "")).isdigit()]
        fields = [
            ("제작자", maker),
            ("차명", ", ".join(names)),
            (
                "생산기간",
                " / ".join(p for p in periods if p) if len(periods) <= 3 else "차명별 상이",
            ),
            ("리콜 대수", f"{sum(counts):,}대" if counts else ""),
            ("리콜 사유", reason),
        ]
        out.append(
            ExternalRecord(
                source="recall_car",
                record_id=rid,
                title=title,
                published=start if re.fullmatch(r"\d{4}-\d{2}-\d{2}", start) else "",
                fields=tuple((k, v) for k, v in fields if v),
                keys=tuple(keys),
            )
        )
    return out


class RecallCar:
    name = "recall_car"
    label = "자동차 리콜"
    agency = "한국교통안전공단 (공공데이터포털 연간 공개 파일)"
    notice = (
        "해마다 공개되는 파일(2012년부터)이라 올해 리콜은 다음 공개 때 들어옵니다. "
        "차량별 대상 여부는 자동차리콜센터(car.go.kr)에서 확인하세요."
    )
    secret_name = ""

    def sync(self, since: datetime | None, secret: str | None) -> Iterable[ExternalRecord]:
        # 파일이 하나뿐이라 증분 구분 없이 매번 받는다 (약 300KB). 지난 해 레코드는 DB에 남는다
        return iter(to_records(download_csv()))


SOURCE = RecallCar()
