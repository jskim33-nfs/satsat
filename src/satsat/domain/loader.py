"""도메인 팩 로더.

팩 폴더 구조 (ARCHITECTURE.md 7절):
  pack.yaml         이름·버전·구성요소
  glossary/*.yaml   용어 사전
  grades.yaml       문서 등급 (위가 높은 신뢰도)
  facets.yaml       패싯 정의
  prompts/*.md      분야별 프롬프트 보강
  sources/<이름>.py  외부 소스 커넥터 (목록만 읽고, 불러오기는 sources 모듈 담당)
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

from satsat.config import Settings
from satsat.domain.models import (
    DomainPack,
    Facet,
    Glossary,
    Grade,
    Term,
    normalize_surface,
)

_NAME_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_-]{0,63}$")
_ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_TERM_FIELDS = {
    "canonical", "synonyms", "en", "abbr", "related", "category", "note", "reviewed",
}  # fmt: skip


class PackError(ValueError):
    """팩 구성이 잘못되었을 때. 메시지에 파일과 항목을 포함한다."""


def _load_yaml(path: Path) -> Any:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        raise PackError(f"{path.name}: YAML 문법 오류 — {e}") from e


def _str_list(value: Any, where: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise PackError(f"{where}: 문자열 목록이어야 합니다.")
    return tuple(v.strip() for v in value if v.strip())


# ───────── 용어 사전 ─────────


def load_glossary(folder: Path) -> Glossary:
    terms: list[Term] = []
    owner: dict[str, str] = {}
    if not folder.exists():
        return Glossary([])
    for path in sorted(folder.glob("*.yaml")):
        data = _load_yaml(path) or {}
        items = data.get("terms") or []
        if not isinstance(items, list):
            raise PackError(f"{path.name}: 'terms'는 목록이어야 합니다.")
        for n, raw in enumerate(items, 1):
            where = f"{path.name} #{n}"
            if not isinstance(raw, dict) or not isinstance(raw.get("canonical"), str):
                raise PackError(f"{where}: canonical(대표어)이 필요합니다.")
            unknown = set(raw) - _TERM_FIELDS
            if unknown:
                raise PackError(f"{where}: 알 수 없는 항목 {sorted(unknown)}")
            term = Term(
                canonical=raw["canonical"].strip(),
                synonyms=_str_list(raw.get("synonyms"), f"{where} synonyms"),
                en=_str_list(raw.get("en"), f"{where} en"),
                abbr=_str_list(raw.get("abbr"), f"{where} abbr"),
                related=_str_list(raw.get("related"), f"{where} related"),
                category=str(raw.get("category") or ""),
                note=str(raw.get("note") or ""),
                reviewed=bool(raw.get("reviewed", False)),
                source_file=path.name,
            )
            where = f"{path.name} '{term.canonical}'"
            for s in term.surfaces():
                key = normalize_surface(s)
                if len(key) < 2:
                    raise PackError(f"{where}: 한 글자 표기 '{s}'는 오탐 위험으로 금지")
                if key in owner and owner[key] != term.canonical:
                    raise PackError(f"{where}: '{s}'가 '{owner[key]}'에도 있습니다 (중복 표기)")
                owner[key] = term.canonical
            terms.append(term)
    return Glossary(terms)


# ───────── 등급·패싯 ─────────


def load_grades(path: Path) -> tuple[tuple[Grade, ...], str]:
    data = _load_yaml(path) if path.exists() else None
    if not data or not data.get("grades"):
        raise PackError(f"{path.name}: 문서 등급(grades)이 최소 1개 필요합니다.")
    grades = []
    for rank, raw in enumerate(data["grades"]):
        gid = raw.get("id") if isinstance(raw, dict) else None
        if not isinstance(gid, str) or not _ID_RE.fullmatch(gid):
            raise PackError(f"{path.name} #{rank + 1}: id는 영소문자·숫자·밑줄이어야 합니다.")
        grades.append(
            Grade(gid, str(raw.get("label") or gid), rank, str(raw.get("description") or ""))
        )
    ids = [g.id for g in grades]
    if len(set(ids)) != len(ids):
        raise PackError(f"{path.name}: 등급 id가 중복됩니다.")
    default = data.get("default", ids[-1])
    if default not in ids:
        raise PackError(f"{path.name}: default '{default}'가 등급 목록에 없습니다.")
    return tuple(grades), default


def load_facets(path: Path) -> tuple[Facet, ...]:
    if not path.exists():
        return ()
    data = _load_yaml(path) or {}
    facets = []
    for n, raw in enumerate(data.get("facets") or [], 1):
        fid = raw.get("id") if isinstance(raw, dict) else None
        if not isinstance(fid, str) or not _ID_RE.fullmatch(fid):
            raise PackError(f"{path.name} #{n}: id는 영소문자·숫자·밑줄이어야 합니다.")
        values = raw.get("values")
        facets.append(
            Facet(
                id=fid,
                label=str(raw.get("label") or fid),
                multi=bool(raw.get("multi", True)),
                values=None if values is None else _str_list(values, f"{path.name} {fid}"),
                description=str(raw.get("description") or ""),
            )
        )
    if len({f.id for f in facets}) != len(facets):
        raise PackError(f"{path.name}: 패싯 id가 중복됩니다.")
    return tuple(facets)


# ───────── 팩 ─────────


def load_configured_pack(settings: Settings) -> DomainPack:
    """설정(`SATSAT_DOMAIN_PACK`)에 지정된 팩을 읽는다."""
    return load_pack(settings.domains_dir, settings.domain_pack)


def load_pack(domains_root: Path, name: str) -> DomainPack:
    if not _NAME_RE.fullmatch(name):
        raise PackError(f"팩 이름이 올바르지 않습니다: {name!r}")
    root = (domains_root / name).resolve()
    if domains_root.resolve() not in root.parents:
        raise PackError("팩 경로가 domains 폴더를 벗어납니다.")
    manifest_path = root / "pack.yaml"
    if not manifest_path.exists():
        raise PackError(f"팩 '{name}'을 찾을 수 없습니다 (pack.yaml 없음).")
    manifest = _load_yaml(manifest_path) or {}
    if manifest.get("name") != name:
        raise PackError(f"pack.yaml의 name('{manifest.get('name')}')이 폴더 이름과 다릅니다.")

    grades, default_grade = load_grades(root / "grades.yaml")

    prompts = {
        p.stem: p.read_text(encoding="utf-8") for p in sorted((root / "prompts").glob("*.md"))
    }

    sources = _str_list(manifest.get("sources"), "pack.yaml sources")
    for s in sources:
        if not _ID_RE.fullmatch(s) or not (root / "sources" / f"{s}.py").exists():
            raise PackError(f"pack.yaml sources: '{s}' 커넥터 파일(sources/{s}.py)이 없습니다.")

    doc_code = manifest.get("doc_code")
    if doc_code is not None:
        if not isinstance(doc_code, str):
            raise PackError("pack.yaml doc_code: 정규식 문자열이어야 합니다.")
        try:
            re.compile(doc_code)
        except re.error as e:
            raise PackError(f"pack.yaml doc_code: 정규식 오류 — {e}") from e

    eval_rel = manifest.get("eval")
    eval_path = (root / eval_rel).resolve() if isinstance(eval_rel, str) else None
    if eval_path is not None and root not in eval_path.parents:
        raise PackError("pack.yaml eval 경로가 팩 폴더를 벗어납니다.")

    return DomainPack(
        name=name,
        version=str(manifest.get("version") or "0.0.0"),
        title=str(manifest.get("title") or name),
        root=root,
        glossary=load_glossary(root / "glossary"),
        grades=grades,
        default_grade=default_grade,
        facets=load_facets(root / "facets.yaml"),
        prompts=prompts,
        sources=sources,
        eval_path=eval_path,
        examples=_str_list(manifest.get("examples"), "pack.yaml examples")[:6],
        doc_code=doc_code,
    )
