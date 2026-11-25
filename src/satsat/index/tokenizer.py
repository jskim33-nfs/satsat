"""한국어 검색 토큰: Kiwi 형태소 + 이어진 명사의 복합어 조각.

Kiwi는 복합 명사를 낱말로 나눈다 (예: "정보보호관리체계" → "정보 + 보호 + 관리 + 체계").
낱말 형태소와 함께 원문에서 붙어 있는 명사를 이은 조각(정보보호, 보호관리, 정보보호관리 …)도 넣어
띄어쓰기가 달라도("정보보호 관리체계") 공통 조각으로 만난다.

분야 용어 사전은 쓰지 않는다 (엔진은 분야를 모른다, 사전이 바뀌어도 재색인 불필요).
사전은 질의 확장(search)에서만 쓴다.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Iterable, Iterator

import kiwipiepy
from kiwipiepy import Kiwi

TOKENIZER_REVISION = 1  # 토큰 규칙이 바뀌면 올린다 → 토큰 캐시 재생성
# 검색어가 되는 품사: 일반·고유명사, 수사, 어근, 외국어, 한자, 숫자, 동사·형용사 어간
_CONTENT_TAGS = {"NNG", "NNP", "NR", "XR", "SL", "SH", "SN", "VV", "VA"}
# 복합어 조각을 이루는 품사 (이어져 있으면 붙인다)
_COMPOUND_TAGS = {"NNG", "NNP", "XR", "SL", "SH", "SN"}
MAX_COMPOUND_PARTS = 4


def _norm_form(form: str, tag: str) -> str:
    return form.lower() if tag == "SL" else form


def _compounds(run: list[str]) -> Iterator[str]:
    for size in range(2, min(len(run), MAX_COMPOUND_PARTS) + 1):
        for i in range(len(run) - size + 1):
            yield "".join(run[i : i + size])
    if len(run) > MAX_COMPOUND_PARTS:
        yield "".join(run)  # 아주 긴 복합어는 전체도


class KoreanTokenizer:
    def __init__(self) -> None:
        self._kiwi = Kiwi()
        self.version = f"kiwi{kiwipiepy.__version__}-r{TOKENIZER_REVISION}"

    def _from_tokens(self, tokens) -> list[str]:  # noqa: ANN001 - Kiwi Token 목록
        out: list[str] = []
        run: list[str] = []
        run_end = -1
        for t in tokens:
            tag = str(t.tag).split("-")[0]  # VV-R 같은 불규칙 표시 제거
            form = _norm_form(t.form, tag)
            if tag in _CONTENT_TAGS:
                out.append(form)
            # 원문에서 붙어 있는(공백 없는) 명사만 잇는다 — "관리 체계" 사이처럼 공백 건너 잇지 않음
            if tag in _COMPOUND_TAGS and (not run or t.start == run_end):
                run.append(form)
                run_end = t.start + t.len
                continue
            if len(run) > 1:
                out.extend(_compounds(run))
            run = [form] if tag in _COMPOUND_TAGS else []
            run_end = t.start + t.len
        if len(run) > 1:
            out.extend(_compounds(run))
        return out

    def tokenize(self, text: str) -> list[str]:
        return self._from_tokens(self._kiwi.tokenize(unicodedata.normalize("NFKC", text)))

    def tokenize_many(self, texts: Iterable[str]) -> Iterator[list[str]]:
        """여러 문서를 한꺼번에 (Kiwi 내부 병렬 처리)."""
        normed = [unicodedata.normalize("NFKC", t) for t in texts]
        if not normed:
            return
        for tokens in self._kiwi.tokenize(normed):
            yield self._from_tokens(tokens)
