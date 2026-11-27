"""도메인 팩 로더 테스트 (PRD 4.5, 완료 기준 8)."""

from __future__ import annotations

import shutil
import textwrap
from pathlib import Path

import pytest

from satsat.config import REPO_ROOT, load_settings
from satsat.domain import PackError, load_configured_pack, load_pack
from satsat.domain.models import normalize_surface

DOMAINS = REPO_ROOT / "domains"


# ───────── 실제 팩 ─────────


def test_template_pack_loads_with_empty_knowledge() -> None:
    pack = load_pack(DOMAINS, "_template")
    assert pack.name == "_template"
    assert len(pack.glossary) == 0
    assert pack.facets == ()
    assert pack.sources == ()
    assert [g.id for g in pack.grades] == ["official", "internal", "other"]
    assert pack.default_grade == "other"


def test_fire_pack_loads() -> None:
    pack = load_pack(DOMAINS, "fire-investigation")
    assert len(pack.glossary) >= 50
    assert [g.label for g in pack.grades][:3] == ["법령", "표준", "기관 SOP"]
    assert pack.grade("law").rank < pack.grade("training").rank
    assert {f.id for f in pack.facets} >= {"incident_type", "ignition_source"}
    # 동의어·약어·영문 어느 표기로든 같은 용어를 찾는다
    term = pack.glossary.find("합선")
    assert term is not None and term.canonical == "단락"
    assert pack.glossary.find("thermal runaway").canonical == "열폭주"
    assert pack.glossary.find("bleve").canonical == "비등액체팽창증기폭발"
    assert pack.glossary.find("폭발 방지장치").canonical == "파열방지 안전장치"


def test_configured_pack_from_settings(tmp_path: Path) -> None:
    settings = load_settings(
        {"SATSAT_DATA_DIR": str(tmp_path), "SATSAT_DOMAIN_PACK": "fire-investigation"}
    )
    assert load_configured_pack(settings).name == "fire-investigation"
    default = load_settings({"SATSAT_DATA_DIR": str(tmp_path)})
    assert load_configured_pack(default).name == "_template"


# 분야 용어이면서 소프트웨어 일반어이기도 한 표기 (엔진에서 다른 뜻으로 쓰임)
_GENERAL_WORDS = {
    "어댑터",  # 엔진: 모델 어댑터 계층 / 팩: 충전 어댑터 제품
    "파이프",  # 엔진: 처리 파이프라인 / 팩: 배관(pipe)
    "커넥터",  # 엔진: 외부 소스 커넥터 / 팩: 전기 커넥터(표기 변형 커낵터)
}


def test_engine_has_no_domain_terms() -> None:
    """PRD 완료 기준 8: 엔진 코드에 분야 용어가 하드코딩되지 않는다."""
    pack = load_pack(DOMAINS, "fire-investigation")
    surfaces = {
        normalize_surface(s)
        for t in pack.glossary.terms
        for s in (t.canonical, *t.synonyms)
        if len(normalize_surface(s)) >= 3  # 짧은 일반어 오탐 방지
    } - _GENERAL_WORDS
    found = []
    for path in (REPO_ROOT / "src" / "satsat").rglob("*.py"):
        code = normalize_surface(path.read_text(encoding="utf-8"))
        found += [f"{path.name}: {s}" for s in surfaces if s in code]
    assert not found, found


# ───────── 검증 오류 ─────────


def _make_pack(root: Path, name: str = "demo", glossary: str = "terms: []\n") -> Path:
    shutil.copytree(DOMAINS / "_template", root / name)
    (root / name / "pack.yaml").write_text(f"name: {name}\nversion: 1.0.0\n", encoding="utf-8")
    (root / name / "glossary" / "example.yaml").write_text(glossary, encoding="utf-8")
    return root / name


def test_copied_template_works_as_new_domain(tmp_path: Path) -> None:
    _make_pack(tmp_path, "law-cases")
    pack = load_pack(tmp_path, "law-cases")
    assert pack.title == "law-cases" and pack.version == "1.0.0"


@pytest.mark.parametrize(
    ("glossary", "message"),
    [
        ("terms:\n  - synonyms: [가나]\n", "canonical"),
        ("terms:\n  - canonical: 가나다\n    synonyms: [셀]\n", "한 글자"),
        (
            "terms:\n  - canonical: 가나다\n    synonyms: [라마바]\n"
            "  - canonical: 사아자\n    abbr: [라마 바]\n",
            "중복",
        ),
        ("terms:\n  - canonical: 가나다\n    synonym: [오타필드]\n", "알 수 없는"),
        ("terms:\n  - canonical: 가나다\n    synonyms: 문자열\n", "목록"),
        ("terms: [\n", "YAML"),
    ],
)
def test_glossary_validation_errors(tmp_path: Path, glossary: str, message: str) -> None:
    _make_pack(tmp_path, glossary=glossary)
    with pytest.raises(PackError, match=message):
        load_pack(tmp_path, "demo")


def test_name_mismatch_and_missing_pack(tmp_path: Path) -> None:
    root = _make_pack(tmp_path)
    (root / "pack.yaml").write_text("name: other\n", encoding="utf-8")
    with pytest.raises(PackError, match="폴더 이름"):
        load_pack(tmp_path, "demo")
    with pytest.raises(PackError, match="찾을 수 없"):
        load_pack(tmp_path, "nothing")


@pytest.mark.parametrize("name", ["../x", "a/b", "..", "", "C:x"])
def test_bad_pack_names_rejected(tmp_path: Path, name: str) -> None:
    with pytest.raises(PackError):
        load_pack(tmp_path, name)


def test_missing_source_connector_rejected(tmp_path: Path) -> None:
    root = _make_pack(tmp_path)
    (root / "pack.yaml").write_text("name: demo\nsources: [recall]\n", encoding="utf-8")
    with pytest.raises(PackError, match="커넥터"):
        load_pack(tmp_path, "demo")


def test_grades_validation(tmp_path: Path) -> None:
    root = _make_pack(tmp_path)
    (root / "grades.yaml").write_text(
        textwrap.dedent("""\
        grades:
          - id: a
          - id: a
        """),
        encoding="utf-8",
    )
    with pytest.raises(PackError, match="중복"):
        load_pack(tmp_path, "demo")
    (root / "grades.yaml").write_text("grades:\n  - id: a\ndefault: z\n", encoding="utf-8")
    with pytest.raises(PackError, match="default"):
        load_pack(tmp_path, "demo")
    (root / "grades.yaml").unlink()
    with pytest.raises(PackError, match="최소 1개"):
        load_pack(tmp_path, "demo")


def test_pack_examples_are_loaded() -> None:
    pack = load_pack(DOMAINS, "fire-investigation")
    assert 1 <= len(pack.examples) <= 6
    assert load_pack(DOMAINS, "_template").examples == ()  # 예시가 없어도 동작
