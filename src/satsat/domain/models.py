"""도메인 팩 데이터 구조. 엔진은 분야를 모르고 이 구조만 다룬다."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path


def normalize_surface(text: str) -> str:
    """용어 비교용 정규화: NFKC, 소문자, 공백 제거."""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).lower()


@dataclass(frozen=True)
class Term:
    canonical: str
    synonyms: tuple[str, ...] = ()
    en: tuple[str, ...] = ()
    abbr: tuple[str, ...] = ()
    related: tuple[str, ...] = ()
    category: str = ""
    note: str = ""
    reviewed: bool = False
    source_file: str = ""

    def surfaces(self) -> tuple[str, ...]:
        """같은 뜻으로 매칭되는 모든 표기 (related 제외)."""
        return (self.canonical, *self.synonyms, *self.en, *self.abbr)


@dataclass
class Glossary:
    terms: list[Term] = field(default_factory=list)
    _index: dict[str, Term] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        for t in self.terms:
            for s in t.surfaces():
                self._index[normalize_surface(s)] = t

    def find(self, surface: str) -> Term | None:
        return self._index.get(normalize_surface(surface))

    def __len__(self) -> int:
        return len(self.terms)


@dataclass(frozen=True)
class Grade:
    id: str
    label: str
    rank: int  # 0이 가장 신뢰도 높음
    description: str = ""


@dataclass(frozen=True)
class Facet:
    id: str
    label: str
    multi: bool = True
    values: tuple[str, ...] | None = None  # None이면 자유 태그
    description: str = ""


@dataclass(frozen=True)
class DomainPack:
    name: str
    version: str
    title: str
    root: Path
    glossary: Glossary
    grades: tuple[Grade, ...]
    default_grade: str
    facets: tuple[Facet, ...]
    prompts: dict[str, str]
    sources: tuple[str, ...]
    eval_path: Path | None
    examples: tuple[str, ...] = ()  # 검색 첫 화면의 예시 질문 (pack.yaml examples)
    doc_code: str | None = (
        None  # 파일 이름 속 문서 번호 정규식 — 번호가 다르면 유사 중복으로 묶지 않음
    )

    def grade(self, grade_id: str) -> Grade:
        for g in self.grades:
            if g.id == grade_id:
                return g
        raise KeyError(grade_id)
