"""국내 제품 리콜 — 국가기술표준원 제품안전정보센터(SafetyKorea) Open API (ARCHITECTURE 8절, D-06).

- 명세: 「Open API 인터페이스 설계서 v2.1」(safetykorea.kr/release/openapi). 서비스 ID는 HTTP 헤더
  `AuthKey`로 보낸다. 목록은 한 번에 최대 1,000줄 → 공표일 연도(앞자리 일치)로 나눠 받는다
  (연 150~500건).
- 보내는 것은 연도뿐이다. 사용자 질의어·자료 내용은 보내지 않는다 (SECURITY 4절).
- 레코드의 사진 주소(recallFiles)는 받지 않는다 (열람자 브라우저가 외부로 요청하지 않게).
"""

from __future__ import annotations

import html
import json
import re
import time
import urllib.parse
import urllib.request
from collections.abc import Iterator
from datetime import datetime

from satsat.sources import ExternalRecord, SourceError

API = "https://www.safetykorea.kr/openapi/api/recall/recallList.json"
DETAIL_PAGE = "https://www.safetykorea.kr/recall/ajax/recallBoard?recallUid={uid}"
FIRST_YEAR = 2010  # 실제 자료는 2012년부터
PAUSE = 0.3  # 요청 사이 (서비스에 부담 주지 않게)
TIMEOUT = 30
LIMIT = 1000  # 목록 한 번에 최대 줄 수 (설계서 2.1)

# 결과 코드 (설계서 6.2)
_ERRORS = {
    "4000": "서비스 ID가 올바르지 않습니다 (AuthKey).",
    "4001": "이 PC의 IP가 허용되지 않았습니다 (제품안전정보센터에 IP 등록 필요).",
    "4005": "요청 형식 오류입니다.",
    "5000": "제공 기관 서버 오류입니다.",
}
_NO_DATA = "2004"

# 표기 가중치: 모델명이 가장 구체적, 제품명은 넓다
W_MODEL, W_BRAND, W_COMPANY, W_PRODUCT = 4.0, 3.0, 3.0, 2.0
_EMPTY = {"", "-", "없음", "해당없음", "미상", "전체", "전모델", "전체모델", "회사정보없음", "null"}
_SPLIT = re.compile(r"[(),/·]+")


_A_TAG = re.compile(r"<a\b[^>]*?href\s*=\s*[\"']?([^\"'\s>]+)[^>]*>(.*?)</a\s*>", re.I | re.S)
_BR = re.compile(r"<br\s*/?>|</p\s*>", re.I)
_TAG = re.compile(r"<[^>]+>")


def _anchor(m: re.Match[str]) -> str:
    """링크는 주소를 글자로 남긴다 (화면이 http(s) 주소를 링크로 만듦)."""
    href = html.unescape(m.group(1)).strip()
    return href if href.lower().startswith(("http://", "https://")) else m.group(2)


def _s(v: object) -> str:
    """값 → 평문. 일부 항목은 HTML 조각(<a>·<font>·<br>)으로 온다."""
    if v is None:
        return ""
    t = str(v)
    if "<" in t:
        t = _BR.sub("\n", _A_TAG.sub(_anchor, t))
        t = _TAG.sub("", t)
    t = html.unescape(t)
    lines = (re.sub(r"[ \t ]+", " ", ln).strip() for ln in t.splitlines())
    return "\n".join(ln for ln in lines if ln)


def _useful(v: str) -> bool:
    return v.replace(" ", "") not in _EMPTY


def _date(v: str) -> str:
    v = re.sub(r"\D", "", v)
    return f"{v[:4]}-{v[4:6]}-{v[6:8]}" if len(v) == 8 else ""


def to_record(d: dict) -> ExternalRecord | None:
    uid = _s(d.get("recallUid"))
    product = _s(d.get("recallProductName"))
    if not uid or not product:
        return None
    brand = _s(d.get("recallBrandName"))
    models = [m.strip() for m in _s(d.get("recallModelName")).split(",")]
    company = _s(d.get("recallCmpnyName"))
    maker = _s(d.get("makerName"))
    item = _s(d.get("productItemName")).split(">")[-1].strip()

    keys: list[tuple[str, float]] = [(m, W_MODEL) for m in models if _useful(m)]
    if _useful(brand):
        keys.append((brand, W_BRAND))
    keys += [(c, W_COMPANY) for c in dict.fromkeys((company, maker)) if _useful(c)]
    parts = [product, *_SPLIT.split(product), item]
    keys += [(p.strip(), W_PRODUCT) for p in dict.fromkeys(parts) if _useful(p.strip())]

    shown_models = ", ".join(m for m in models if _useful(m))
    fields = [
        ("브랜드", brand if _useful(brand) else ""),
        ("모델", shown_models),
        ("리콜 사업자", company if _useful(company) else maker),
        ("리콜 종류", _s(d.get("recallTypeName"))),
        ("제품 결함", _s(d.get("harmDscr"))),
        ("위해 정보", _s(d.get("accidentCaseDscr"))),
        ("소비자 행동요령", _s(d.get("publishActionDscr"))),
        ("리콜 문의", _s(d.get("recallInqryTel"))),
    ]
    return ExternalRecord(
        source="recall_kr",
        record_id=uid,
        title=product,
        published=_date(_s(d.get("publishDate"))),
        fields=tuple((k, v) for k, v in fields if _useful(v)),
        keys=tuple(keys),
        url=DETAIL_PAGE.format(uid=urllib.parse.quote(uid)),
    )


def _fetch(prefix: str, key: str) -> list[dict]:
    """공표일이 prefix(연 'YYYY' 또는 월 'YYYYMM')로 시작하는 리콜 목록."""
    query = urllib.parse.urlencode({"conditionKey": "publishDate", "conditionValue": prefix})
    req = urllib.request.Request(
        f"{API}?{query}", headers={"AuthKey": key, "User-Agent": "satsat-recall-sync/1"}
    )
    time.sleep(PAUSE)
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:  # noqa: S310 (고정 https 주소)
        body = json.loads(r.read().decode("utf-8"))
    code = _s(body.get("resultCode"))
    if code == _NO_DATA:
        return []
    if code != "2000":
        raise SourceError(_ERRORS.get(code, f"제공 기관 결과 코드 {code}"))
    data = body.get("resultData") or []
    if not isinstance(data, list):
        raise SourceError("응답 형식이 명세와 다릅니다.")
    return data


def fetch_year(year: int, key: str) -> list[dict]:
    data = _fetch(str(year), key)
    if len(data) >= LIMIT:  # 한도에 걸리면 빠진 레코드가 있을 수 있다 → 월 단위로 다시
        data = [d for m in range(1, 13) for d in _fetch(f"{year}{m:02d}", key)]
    return data


class RecallKR:
    name = "recall_kr"
    label = "리콜 정보"
    agency = "국가기술표준원 제품안전정보센터"
    notice = (
        "공공 리콜 DB(제품안전정보센터)에 공표된 리콜만 보입니다. 기업 자율 무상수리·부품 교체 "
        "캠페인, 자동차 리콜은 없을 수 있습니다."
    )
    secret_name = "SAFETYKOREA_AUTH_KEY"

    def sync(self, since: datetime | None, secret: str | None) -> Iterator[ExternalRecord]:
        if not secret:
            raise SourceError(f"키({self.secret_name})가 없습니다.")
        now = datetime.now()
        # 증분: 마지막 동기화가 든 해부터 (1월이면 지난해도 — 늦게 등록된 공표분)
        first = FIRST_YEAR
        if since is not None:
            first = since.year - 1 if since.month == 1 else since.year
        for year in range(first, now.year + 1):
            for d in fetch_year(year, secret):
                rec = to_record(d) if isinstance(d, dict) else None
                if rec is not None:
                    yield rec


SOURCE = RecallKR()
