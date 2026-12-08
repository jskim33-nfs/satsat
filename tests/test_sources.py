"""외부 자료 연계 (D-06): 키 읽기, 리콜 커넥터 변환·요청, 로컬 맞춤, 동기화 기록. 전부 합성 자료.

네트워크는 쓰지 않는다 (커넥터 요청은 urlopen을 바꿔 끼워 확인)."""

from __future__ import annotations

import importlib.util
import io
import json
import urllib.parse
from datetime import datetime
from pathlib import Path

import pytest

from satsat.domain import load_pack
from satsat.security.keys import InMemoryKeyProvider
from satsat.sources import ExternalRecord, SourceError, load_source, read_secret
from satsat.sources import store as ext_store
from satsat.sources.match import ExternalMatcher
from satsat.store.storage import Storage

ROOT = Path(__file__).resolve().parents[1]
FIRE = ROOT / "domains" / "fire-investigation"


def rec(rid: str, title: str, keys: list[tuple[str, float]], published: str = "2024-01-02"):
    return ExternalRecord("demo", rid, title, published, (("모델", "X"),), tuple(keys), "")


# ───────── 키 읽기 ─────────


def test_read_secret_env_first_then_dotenv(tmp_path: Path, monkeypatch) -> None:
    env = tmp_path / ".env"
    env.write_text("# 주석\nOTHER=1\nDEMO_KEY = 'zyx-파일값'\n", encoding="utf-8")
    monkeypatch.delenv("DEMO_KEY", raising=False)
    assert read_secret("DEMO_KEY", env) == "zyx-파일값"
    monkeypatch.setenv("DEMO_KEY", "환경값")
    assert read_secret("DEMO_KEY", env) == "환경값"
    assert read_secret("NOPE_KEY", env) is None
    assert read_secret("DEMO_KEY", tmp_path / "없음") == "환경값"


# ───────── 맞춤 ─────────


def test_match_key_in_query_ranks_specific_first() -> None:
    m = ExternalMatcher(
        [
            rec("1", "김치냉장고", [("김치냉장고", 2.0), ("가온채", 3.0)], "2019-05-01"),
            rec("2", "김치냉장고", [("김치냉장고", 2.0), ("다른상표", 3.0)], "2021-05-01"),
            rec("3", "전기히터", [("전기히터", 2.0)]),
        ]
    )
    items, total = m.match("가온채 김치냉장고 화재")
    assert total == 2
    assert [r.record_id for r in items] == ["1", "2"]  # 브랜드까지 맞은 것이 먼저
    items, total = m.match("김치냉장고 화재")
    assert [r.record_id for r in items] == ["2", "1"]  # 같은 점수면 최근 공표 먼저
    assert m.match("수소 폭발")[1] == 0


def test_match_glossary_surface_must_equal_record_key() -> None:
    m = ExternalMatcher(
        [
            rec("1", "김치냉장고", [("김치냉장고", 2.0)]),
            rec("2", "보조배터리팩", [("보조배터리팩", 2.0)]),
        ]
    )
    # 질의엔 제품명이 없지만 사전 관련어(김치냉장고)가 레코드 표기와 같다
    items, _ = m.match("가온채 냄새", terms=["가온채"], related=["김치냉장고"])
    assert [r.record_id for r in items] == ["1"]
    # 사전 표기 '배터리'는 '보조배터리팩'과 같지 않다 → 부분 일치로 끌어오지 않음
    assert m.match("배터리 화재", terms=["배터리"])[1] == 0


def test_match_two_char_key_must_be_whole_word() -> None:
    m = ExternalMatcher([rec("1", "난로", [("그래", 3.0), ("난로", 2.0)])])
    assert m.match("열폭주 그래프")[1] == 0  # '그래프' 속 '그래'는 아님
    assert m.match("난로가 넘어짐")[1] == 1  # 조사만 붙은 것은 같은 낱말
    assert m.match("석유난로 화재")[1] == 0


def test_match_short_or_partial_ascii_keys_ignored() -> None:
    m = ExternalMatcher(
        [
            rec("1", "선풍기", [("JJ", 3.0), ("QW-77", 4.0)]),  # 영문 4자 미만은 버림
            rec("2", "전기포트", [("KP-1200", 4.0)]),
        ]
    )
    assert m.match("jj 브랜드")[1] == 0
    assert [r.record_id for r in m.match("모델 QW 77 확인")[0]] == ["1"]  # 4자부터 씀
    assert [r.record_id for r in m.match("KP 1200 전기포트")[0]] == ["2"]  # 공백·하이픈 무시
    assert m.match("KP-12005 포트")[1] == 0  # 더 긴 모델 번호의 조각은 아님


def test_match_rest_of_query_found_in_fields_ranks_first() -> None:
    def r(rid, reason, pub, keys=(("누리카", 2.0),)):
        return ExternalRecord("demo", rid, "누리카", pub, (("사유", reason),), keys)

    m = ExternalMatcher(
        [
            r("1", "안전띠 고정 불량", "2025-01-01"),
            r("2", "배선 합선으로 화재 발생 가능", "2020-01-01"),
            r("3", "배터리 과열로 화재 우려", "2019-01-01"),
            r("4", "다른 차 배터리 화재", "2026-01-01", (("다른차", 2.0),)),
            r("5", "브랜드 일치 리콜", "2018-01-01", (("누리카", 2.0), ("가온", 3.0))),
        ]
    )
    items, total = m.match("누리카 배터리 화재가")
    # 낱말 둘('배터리'·'화재가'→'화재')이 내용에 있는 3 > 하나만 있는 2 > 없는 것(최근 먼저)
    assert [x.record_id for x in items] == ["3", "2", "1", "5"]
    assert total == 4  # 표기가 안 맞은 4는 내용만으로 끌려오지 않음
    # 내용 맞춤은 상한이 있어 더 구체적인 표기 맞춤(브랜드)을 뒤집지 않음
    assert m.match("가온 누리카 배터리 화재")[0][0].record_id == "5"


def test_match_short_mixed_ascii_model_whole_word_only() -> None:
    m = ExternalMatcher([rec("1", "승용차", [("Z7", 4.0)])])
    assert m.match("Z7 화재")[1] == 1  # 영문+숫자 2자는 씀
    assert m.match("MZ7 화재")[1] == 0  # 다른 모델명 속 조각은 아님
    assert m.match("Z70 화재")[1] == 0


# ───────── 리콜 커넥터 (화재 팩) ─────────


def _recall_module():
    """화재 팩 리콜 커넥터 모듈 (urlopen·PAUSE를 바꿔 끼우려고 직접 불러옴)."""
    spec = importlib.util.spec_from_file_location("recall_kr_t", FIRE / "sources" / "recall_kr.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_load_source_from_pack() -> None:
    src = load_source(FIRE, "recall_kr")
    assert src.name == "recall_kr" and src.secret_name == "SAFETYKOREA_AUTH_KEY"
    with pytest.raises(SourceError):
        load_source(FIRE, "nope")


SAMPLE = {
    "recallUid": "990001",
    "recallProductName": "김치냉장고(스탠드형)",
    "recallBrandName": "가온채",
    "recallModelName": "GX-1234K, GX-5678K",
    "recallTypeName": "자발적리콜",
    "recallCmpnyName": "(주)가온전자",
    "makerName": "가온전자",
    "productItemName": "전기용품>냉장고",
    "publishDate": "20240315",
    "harmDscr": "전원부 결함으로 화재 우려",
    "accidentCaseDscr": None,
    "publishActionDscr": "무상 점검 및 부품 교체",
    "recallInqryTel": None,
    "recallFiles": [{"fileDiv": "전체사진", "imageUrl": "http://img.example/x.jpg"}],
}


def test_recall_record_mapping() -> None:
    mod = _recall_module()
    r = mod.to_record(SAMPLE)
    assert r.record_id == "990001" and r.title == "김치냉장고(스탠드형)"
    assert r.published == "2024-03-15"
    keys = dict(r.keys)
    assert keys["GX-1234K"] > keys["가온채"] > keys["김치냉장고"]
    assert "스탠드형" in keys and "냉장고" in keys and "가온전자" in keys
    fields = dict(r.fields)
    assert fields["제품 결함"] == "전원부 결함으로 화재 우려"
    assert "위해 정보" not in fields  # 빈 값은 보이지 않음
    # 사진 주소는 받지 않음
    assert "x.jpg" not in json.dumps(r.__dict__, ensure_ascii=False, default=str)
    assert r.url.endswith("recallUid=990001")
    assert mod.to_record({"recallUid": "1"}) is None


def test_recall_html_values_become_plain_text_with_url() -> None:
    mod = _recall_module()
    action = (
        '누리집(<a target="_blank" href="http://svc.example/free?a=1&amp;b=2">'
        '<font color="blue">svc.example</font></a>)<br/> 또는 상담실&nbsp;(0000-0000)로 접수'
        '<a href="javascript:alert(1)">눌러</a>'
    )
    r = mod.to_record(dict(SAMPLE, publishActionDscr=action))
    got = dict(r.fields)["소비자 행동요령"]
    assert got == "누리집(http://svc.example/free?a=1&b=2)\n또는 상담실 (0000-0000)로 접수눌러"
    assert "<" not in got and "javascript" not in got


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_recall_sync_sends_only_year_and_header(monkeypatch) -> None:
    mod = _recall_module()
    src = mod.SOURCE
    sent = []

    def fake_urlopen(req, timeout=0):
        sent.append(req)
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(req.full_url).query)
        year = qs["conditionValue"][0]
        rows = [dict(SAMPLE, recallUid=f"u{year}")] if year == "2026" else []
        code = "2000" if rows else "2004"
        return _Resp(json.dumps({"resultCode": code, "resultData": rows}).encode())

    monkeypatch.setattr(mod.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(mod, "PAUSE", 0)
    got = list(src.sync(datetime(2025, 6, 1), "서비스아이디-합성"))
    years = [urllib.parse.parse_qs(urllib.parse.urlparse(r.full_url).query) for r in sent]
    assert [y["conditionKey"] for y in years] == [["publishDate"]] * len(sent)
    assert years[0]["conditionValue"] == ["2025"]  # 증분: 마지막 동기화 해부터
    assert all(r.get_header("Authkey") == "서비스아이디-합성" for r in sent)
    assert all(r.full_url.startswith("https://www.safetykorea.kr/") for r in sent)
    assert "서비스아이디" not in sent[0].full_url  # 키는 주소에 넣지 않음
    assert [r.record_id for r in got] == ["u2026"]


def test_recall_sync_error_codes(monkeypatch) -> None:
    mod = _recall_module()
    src = mod.SOURCE
    monkeypatch.setattr(mod, "PAUSE", 0)
    monkeypatch.setattr(
        mod.urllib.request,
        "urlopen",
        lambda req, timeout=0: _Resp(json.dumps({"resultCode": "4001"}).encode()),
    )
    with pytest.raises(SourceError, match="IP"):
        list(src.sync(None, "k"))
    with pytest.raises(SourceError, match="키"):
        list(src.sync(None, None))


def test_fire_pack_declares_recall_source() -> None:
    pack = load_pack(ROOT / "domains", "fire-investigation")
    assert pack.sources == ("recall_kr", "recall_car")
    assert load_pack(ROOT / "domains", "_template").sources == ()


# ───────── 자동차 리콜 커넥터 (화재 팩, 연간 CSV) ─────────


def _car_module():
    spec = importlib.util.spec_from_file_location(
        "recall_car_t", FIRE / "sources" / "recall_car.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


CAR_CSV = (
    "제작자,차명,생산기간(부터),생산기간(까지),리콜개시일,리콜사유\n"
    "가온모터스(주),누리카Ⅱ 일렉트릭(NK EV),2023-01-01,2023-06-30,2025-03-02,"
    "배선 손상으로 화재 우려\n"
    "가온모터스(주),누리밴(NV),2023-02-01,2023-05-30,2025-03-02,배선 손상으로 화재 우려\n"
    '라온자동차,RX 7000,2024-01-01,2024-02-01,2025-07-01,"제동등, 점등 불량"\n'
)


def test_car_recall_groups_same_recall_and_name_keys() -> None:
    mod = _car_module()
    recs = mod.to_records(CAR_CSV)
    assert len(recs) == 2
    nk = next(r for r in recs if "누리밴" in r.title)
    assert nk.published == "2025-03-02" and nk.source == "recall_car"
    keys = dict(nk.keys)
    assert {"누리카Ⅱ 일렉트릭(NK EV)", "누리카Ⅱ 일렉트릭", "NK EV", "누리카", "누리밴"} <= set(keys)
    assert dict(nk.fields)["리콜 사유"] == "배선 손상으로 화재 우려"
    # ID는 내용으로 정해져 다음 해 받아도 같은 리콜은 덮어씀
    assert [r.record_id for r in mod.to_records(CAR_CSV)] == [r.record_id for r in recs]
    m = ExternalMatcher(recs)
    assert [r.title for r in m.match("누리카 화재")[0]] == [nk.title]
    assert m.match("RX 7000 제동")[1] == 1
    assert m.match("전기차 화재")[1] == 0
    with pytest.raises(SourceError, match="열"):
        mod.to_records("회사,이름\n가,나\n")


def test_car_recall_paren_generic_word_not_key() -> None:
    mod = _car_module()
    (r,) = mod.to_records(
        "제작자,차명,생산기간(부터),생산기간(까지),리콜개시일,리콜대수,리콜사유\n"
        "라온자동차,누리 Z.E(전기차),2018-01-01,2018-03-01,2019-03-11,1200,충전구 결함\n"
    )
    assert "전기차" not in dict(r.keys) and "누리 Z.E" in dict(r.keys)
    assert dict(r.fields)["리콜 대수"] == "1,200대"
    assert ExternalMatcher([r]).match("전기차 화재")[1] == 0


def test_car_recall_download_sends_only_dataset_id(monkeypatch) -> None:
    mod = _car_module()
    monkeypatch.setattr(mod, "PAUSE", 0)
    sent = []

    def fake_urlopen(req, timeout=0):
        sent.append(req)
        u = req.full_url
        if u.endswith("fileData.do"):
            body = '<input type="hidden" id="publicDataDetailPk" value="uddi:zz-합성" />'
        elif "selectFileDataDownload" in u:
            body = json.dumps({"status": True, "atchFileId": "FILE_Z1", "fileDetailSn": "1"})
        elif "check-limit" in u:
            body = json.dumps({"needCaptcha": False})
        else:
            return _Resp(CAR_CSV.encode("cp949"))
        return _Resp(body.encode())

    monkeypatch.setattr(mod.urllib.request, "urlopen", fake_urlopen)
    got = list(mod.SOURCE.sync(None, None))
    assert len(got) == 2
    assert all(r.full_url.startswith("https://www.data.go.kr/") for r in sent)
    form = urllib.parse.parse_qs(sent[1].data.decode())
    assert form["publicDataPk"] == ["15125831"] and form["publicDataDetailPk"] == ["uddi:zz-합성"]
    assert "atchFileId=FILE_Z1" in sent[-1].full_url
    # 캡차를 요구하면 멈춤
    monkeypatch.setattr(
        mod.urllib.request,
        "urlopen",
        lambda req, timeout=0: (
            fake_urlopen(req)
            if "check-limit" not in req.full_url
            else _Resp(b'{"needCaptcha": true}')
        ),
    )
    with pytest.raises(SourceError, match="캡차"):
        list(mod.SOURCE.sync(None, None))


# ───────── 저장·동기화 기록 ─────────


class _FakeSource:
    name = "demo"
    label = "데모 자료"
    agency = "합성 기관"
    notice = ""
    secret_name = "DEMO_SOURCE_KEY"

    def __init__(self, records=(), fail: Exception | None = None) -> None:
        self.records = list(records)
        self.fail = fail
        self.since = "unset"

    def sync(self, since, secret):
        self.since = since
        if self.fail:
            raise self.fail
        yield from self.records


@pytest.fixture
def conn(tmp_path: Path):
    st = Storage(tmp_path / "data", InMemoryKeyProvider(), require_encrypted_workdir=False)
    c = st.connect()
    yield c
    c.close()


def test_sync_store_status_and_reload(conn) -> None:
    src = _FakeSource([rec("1", "김치냉장고", [("김치냉장고", 2.0)])])
    n = ext_store.sync_source(conn, src, secret=lambda k: "합성키", now=1000.0)
    assert n == 1 and src.since is None
    st = ext_store.status(conn, "demo")
    assert st["records"] == 1 and st["last_ok"] == 1000.0 and st["error"] is None
    # 두 번째는 증분 (마지막 성공 시각을 넘김), 같은 ID는 덮어씀
    src2 = _FakeSource([rec("1", "김치냉장고 개정", [("김치냉장고", 2.0)])])
    ext_store.sync_source(conn, src2, secret=lambda k: "합성키", now=2000.0)
    assert src2.since == datetime.fromtimestamp(1000.0)
    loaded = ext_store.load_records(conn, "demo")
    assert [r.title for r in loaded] == ["김치냉장고 개정"]
    assert loaded[0].keys == (("김치냉장고", 2.0),)


def test_sync_failure_recorded_without_losing_records(conn) -> None:
    ok = _FakeSource([rec("1", "김치냉장고", [("김치냉장고", 2.0)])])
    ext_store.sync_source(conn, ok, secret=lambda k: "합성키", now=1000.0)
    with pytest.raises(SourceError, match="키"):
        ext_store.sync_source(conn, _FakeSource(), secret=lambda k: None, now=1500.0)
    with pytest.raises(SourceError, match="OSError"):
        ext_store.sync_source(
            conn, _FakeSource(fail=OSError("비밀 주소 http://x")), secret=lambda k: "k", now=2000.0
        )
    st = ext_store.status(conn, "demo")
    assert st["records"] == 1 and st["last_ok"] == 1000.0 and st["last_try"] == 2000.0
    assert "비밀" not in st["error"]  # 예외 메시지(주소 등)는 기록하지 않음
