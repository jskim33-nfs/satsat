"""SearchProvider 인터페이스와 로컬 구현 (ARCHITECTURE 6절).

로컬 검색 흐름:
  질의 → 용어 사전 확장(가중 토큰) → 청크 BM25 · 파일 이름 BM25
       → 쪽 단위 순위 두 개 → RRF → 상위 N쪽 → SearchHit

- 청크 순위 → 쪽 순위: 그 쪽에서 가장 잘 맞은 청크의 순위.
- 파일 이름 순위 → 쪽 순위: 이름이 맞은 문서의 상위 쪽(본문에서 잘 맞은 순,
  없으면 1쪽)으로 편다.
- 문서 ID는 내용 해시(sha256). 같은 내용의 사본은 하나로 본다.
나중에 공용 DB provider가 생겨도 SearchRequest/SearchHit은 그대로 쓴다 (분산 검색 대비).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Protocol

import sqlcipher3

from satsat.domain.models import Glossary
from satsat.index.lexical import ChunkHit, LexicalIndex, document_titles
from satsat.index.vectors import VectorIndex
from satsat.models.base import Embedder, Reranker
from satsat.search.dates import DocDate, Period, doc_date, match_level, query_period
from satsat.search.expand import QUERY_WEIGHT, VARIANT_WEIGHT, ExpandedQuery, QueryExpander
from satsat.search.rrf import rrf
from satsat.search.variants import corpus_words, query_variants

CANDIDATE_CHUNKS = 300  # BM25에서 가져올 청크 후보
CANDIDATE_TITLES = 50
TITLE_PAGES_PER_DOC = 3  # 파일 이름 순위에서 문서당 펼칠 쪽 수
TITLE_WEIGHT = 1.0  # 파일 이름 순위의 RRF 가중치 (평가로 조정)
VECTOR_WEIGHT = 1.5  # 벡터 순위의 RRF 가중치 (2026-11-27 평가로 1.0 → 1.5, D-28)
# 폴더 이름 순위: '관련 자료 전부·다 보여줘' 같은 묶어 찾기 질의에서만 RRF에 더한다.
# 사건 폴더 안의 사진처럼 이름·본문에 단서가 없는 파일까지 모으기 위함.
# 늘 넣으면 화재 평가 MRR이 떨어짐 (0.800 → 0.771, D-33).
FOLDER_WEIGHT = 1.0
FIND_ALL_WORDS = ("전부", "모두", "다 보여", "관련 자료", "관련 파일", "관련 문서", "전체 자료")


def wants_all(query: str) -> bool:
    """질의가 관련 자료를 묶어 모두 찾는지."""
    return any(w in query for w in FIND_ALL_WORDS)


SNIPPET_CHARS = 160
# 표기 변형을 의미 검색에 반영하는 방식 (평가로 결정, D-27): none | append(질의 뒤에 덧붙임)
# | second(낱말을 바꾼 질의로 한 번 더 검색해 낮은 가중치로 더함)
VARIANT_VECTOR = "second"
VARIANT_VECTOR_WEIGHT = 0.5
# '사진·이미지'를 찾는 질의: 이미 찾은 후보 가운데 이미지 파일만 모은 순위를 RRF에 하나 더 넣는다.
# 새 후보를 끌어오지 않고 순서만 바꾼다. 휴대폰으로 받은 사진이 같은 내용의 원본 문서에 밀리던 문제
# (행정 평가 카톡 사진). 분야와 무관한 일반어만 (PRD-8). 가중치는 평가로 정함.
IMAGE_FORMATS = ("jpg", "jpeg", "png", "bmp", "gif", "tif", "tiff", "webp")
IMAGE_INTENT_WORDS = ("사진", "이미지", "photo", "image")
IMAGE_INTENT_WEIGHT = 1.0
# 날짜('2024년 3월', '작년')가 든 질의: 후보 가운데 문서 날짜가 맞는 것(연·월 일치 먼저)만 모은
# 순위를 RRF에 더한다. 질의의 연도 숫자가 파일 이름에 연도가 든 다른 문서와 맞아 정답이 밀리던 문제.
DATE_INTENT_WEIGHT = 1.0
# 질의 연도와 문서 날짜의 연도가 확실히 다르면 결합 점수에 곱한다 (1.0 = 끔, 평가로 정함)
DATE_MISMATCH_FACTOR = 0.8
# 재정렬(D-35 실험): 결합 상위 몇 쪽에 재정렬 순위를 RRF로 섞는다.
# 재정렬 점수가 기준 아래면 잘라낸다 (0 = 안 자름)
RERANK_TOP = 30
RERANK_WEIGHT = 1.0
RERANK_MIN = 0.0
RERANK_TEXT_CHARS = 800


@dataclass(frozen=True)
class SearchRequest:
    query: str
    k: int = 10
    doc_ids: frozenset[str] | None = None  # 이 문서들 안에서만 (필터)
    expand: bool = True  # 용어 사전 확장
    lexical: bool = True  # 키워드(BM25) 순위 사용
    vectors: bool = True  # 벡터 순위 사용 (벡터 색인이 있을 때)
    variants: bool = True  # 표기 변형(리프레쉬/리프레시 등)도 찾기 — 평가 'no-variants'로 비교
    exclude_chunk_types: tuple[str, ...] = ()  # 이 종류의 청크는 순위에서 뺀다 (예: AI 그림 설명)
    # '사진' 질의면 이미지 파일 순위를 더함 — 평가 'no-image-intent'로 비교
    image_intent: bool = True
    # 날짜가 든 질의면 문서 날짜가 맞는 순위를 더함 — 평가 'no-date-intent'로 비교
    date_intent: bool = True
    date_demote: bool = True  # 다른 연도 문서 점수 깎기 — 평가 'no-date-demote'로 비교
    rerank: bool = True  # 재정렬 모델이 있으면 사용 (provider에 reranker를 줄 때만 작동)
    rerank_min: float | None = None  # 재정렬 점수가 이보다 낮으면 뺀다 (None = 모듈 기본값)
    folders: bool = True  # 폴더 이름 순위 사용 — 평가 'no-folders'로 비교


@dataclass(frozen=True)
class SearchHit:
    """개인·공용 DB 공통 응답 형식."""

    doc_id: str
    source_db: str
    title: str
    page_no: int
    snippet: str
    image_ids: tuple[str, ...]  # (페이지 이미지, 썸네일) — 추측 불가능한 저장소 ID
    rank: int
    score: float  # RRF 점수 (같은 검색 안에서만 의미 있음)
    access_level: str = "internal"
    origin_ref: str = ""  # 원본 추적용 (로컬: "file:<id>")
    chunk_ids: tuple[int, ...] = field(default=())
    snippet_source: str = "text"  # text(원문) | ocr(AI 판독 — 화면에서 구분 표시)
    rerank_score: float | None = None  # 재정렬 모델 점수 0~1 (재정렬한 상위 쪽만, D-35)


class SearchProvider(Protocol):
    name: str

    def search(self, req: SearchRequest) -> list[SearchHit]: ...


def _snippet(text: str, weights: dict[str, float]) -> str:
    """원래 질의 토큰이 처음 나오는 곳 주변, 없으면 확장 토큰, 없으면 앞부분."""
    flat = " ".join(text.split())
    low = flat.lower()
    best = -1
    for min_w in (QUERY_WEIGHT, 0.0):
        positions = [
            low.find(tok)
            for tok, w in weights.items()
            if w >= min_w and len(tok) >= 2 and low.find(tok) >= 0
        ]
        if positions:
            best = min(positions)
            break
    start = max(0, best - SNIPPET_CHARS // 4) if best >= 0 else 0
    end = start + SNIPPET_CHARS
    return ("…" if start else "") + flat[start:end] + ("…" if end < len(flat) else "")


def wants_image(query: str) -> bool:
    """질의가 사진·이미지 자체를 찾는지 (낱말 포함 여부, 대소문자 무시)."""
    low = query.lower()
    return any(w in low for w in IMAGE_INTENT_WORDS)


class LocalSearchProvider:
    name = "local"

    def __init__(
        self,
        conn: sqlcipher3.Connection,
        lexical: LexicalIndex,
        glossary: Glossary,
        *,
        vectors: VectorIndex | None = None,
        embedder: Embedder | None = None,
        reranker: Reranker | None = None,
    ) -> None:
        if (vectors is None) != (embedder is None):
            raise ValueError("벡터 색인과 임베딩 모델은 함께 지정해야 합니다.")
        if vectors is not None and embedder is not None and vectors.model_id != embedder.model_id:
            raise ValueError("벡터 색인과 질의 임베딩 모델이 다릅니다.")
        self.conn = conn
        self.lexical = lexical
        self.vectors = vectors
        self.embedder = embedder
        self.reranker = reranker
        self.expander = QueryExpander(glossary, lexical.tokenizer)
        self.titles = document_titles(conn)
        self._vocab: Counter[str] | None = None  # 표기 변형 확인용 자료 낱말 (처음 쓸 때 만듦)
        self._dates: dict[str, DocDate | None] | None = None
        self._periods: dict[str, Period | None] | None = None
        self.today = date.today()
        marks = ",".join("?" * len(IMAGE_FORMATS))
        self.image_docs = {
            r[0]
            for r in conn.execute(
                f"SELECT DISTINCT sha256 FROM files WHERE status='done' AND format IN ({marks})",
                IMAGE_FORMATS,
            )
        }

    @property
    def doc_dates(self) -> dict[str, DocDate | None]:
        """문서별 날짜(D-46) — 처음 쓸 때 파일 이름·첫 쪽 앞부분에서 계산(색인 다시 올리면 새로)."""
        if self._dates is None:
            heads = dict(self.conn.execute("SELECT sha256, text FROM page_texts WHERE page_no=1"))
            self._dates = {
                sha: doc_date(title, heads.get(sha) or "") for sha, title in self.titles.items()
            }
        return self._dates

    @property
    def doc_periods(self) -> dict[str, Period | None]:
        """문서별 날짜(연·월) — 검색에서 질의 날짜와 맞출 때."""
        if self._periods is None:
            self._periods = {sha: d.period if d else None for sha, d in self.doc_dates.items()}
        return self._periods

    def date_fields(self, doc_id: str) -> dict[str, str | None]:
        """API에 싣는 문서 날짜: {'doc_date': '2025-11-05'|'2025-11'|'2025'|None, 'date_source'}."""
        d = self.doc_dates.get(doc_id)
        return {"doc_date": d.iso if d else None, "date_source": d.source if d else None}

    @property
    def vocab(self) -> Counter[str]:
        if self._vocab is None:
            self._vocab = corpus_words(self.conn)
        return self._vocab

    def expand(
        self, query: str, *, use_glossary: bool = True, use_variants: bool = True
    ) -> ExpandedQuery:
        if use_glossary:
            q = self.expander.expand(query)
        else:
            q = ExpandedQuery(query, dict.fromkeys(self.lexical.query_tokens(query), QUERY_WEIGHT))
        if use_variants:
            q.variants = query_variants(query, self.vocab)
            for _, v in q.variants:
                for tok in self.lexical.query_tokens(v):
                    if len(tok) >= 2 and q.weights.get(tok, 0.0) < VARIANT_WEIGHT:
                        q.weights[tok] = VARIANT_WEIGHT
        return q

    def search(self, req: SearchRequest) -> list[SearchHit]:
        q = self.expand(req.query, use_glossary=req.expand, use_variants=req.variants)
        shas = set(req.doc_ids) if req.doc_ids is not None else None
        use_vectors = req.vectors and self.vectors is not None and self.embedder is not None
        use_lexical = req.lexical and bool(q.weights)
        if not req.query.strip() or not (use_lexical or use_vectors):
            return []

        rankings: list[list[tuple[str, int]]] = []
        weights: list[float] = []
        page_chunks: dict[tuple[str, int], list[int]] = {}
        doc_pages: dict[str, list[int]] = {}

        excluded: set[int] = set()
        if req.exclude_chunk_types:
            excluded = {
                r[0]
                for r in self.conn.execute(
                    "SELECT id FROM chunks WHERE chunk_type IN "
                    f"({','.join('?' * len(req.exclude_chunk_types))})",
                    req.exclude_chunk_types,
                )
            }

        def pages_of(hits: list[ChunkHit]) -> list[tuple[str, int]]:
            """청크 순위 → 쪽 순위 (쪽의 순위 = 그 쪽에서 가장 잘 맞은 청크의 순위)."""
            ranking: list[tuple[str, int]] = []
            for h in hits:
                if h.chunk_id in excluded:
                    continue
                key = (h.sha256, h.page_no)
                if key not in ranking:
                    ranking.append(key)
                chunks = page_chunks.setdefault(key, [])
                if not chunks:
                    doc_pages.setdefault(h.sha256, []).append(h.page_no)
                if h.chunk_id not in chunks:
                    chunks.append(h.chunk_id)
            return ranking

        if use_lexical:
            rankings.append(pages_of(self.lexical.search_chunks(q.weights, CANDIDATE_CHUNKS, shas)))
            weights.append(1.0)
        if use_vectors:
            assert self.vectors is not None and self.embedder is not None
            vtext = " ".join(dict.fromkeys(v for _, v in q.variants))
            text = req.query
            if q.variants and VARIANT_VECTOR == "append":
                text = f"{req.query} {vtext}"
            qvec = self.embedder.embed_query(text)
            rankings.append(pages_of(self.vectors.search(qvec, CANDIDATE_CHUNKS, shas)))
            if q.variants and VARIANT_VECTOR == "second":
                # 낱말을 자료 표기로 바꾼 질의로 한 번 더 (원래 질의 순위는 그대로 두고 더함)
                alt = req.query
                for w, v in q.variants:
                    alt = alt.replace(w, v, 1)
                rankings.append(
                    pages_of(
                        self.vectors.search(self.embedder.embed_query(alt), CANDIDATE_CHUNKS, shas)
                    )
                )
                weights.extend([VECTOR_WEIGHT, VECTOR_WEIGHT * VARIANT_VECTOR_WEIGHT])
            else:
                weights.append(VECTOR_WEIGHT)
        if use_lexical:
            # 파일 이름 순위 → 그 문서의 상위 쪽 (본문·벡터에서 잘 맞은 순, 없으면 1쪽)
            title_rank: list[tuple[str, int]] = []
            for t in self.lexical.search_titles(q.weights, CANDIDATE_TITLES, shas):
                pages = doc_pages.get(t.sha256) or [1]
                title_rank.extend((t.sha256, p) for p in pages[:TITLE_PAGES_PER_DOC])
            rankings.append(title_rank)
            weights.append(TITLE_WEIGHT)
            if req.folders and FOLDER_WEIGHT > 0 and wants_all(req.query):
                folder_rank: list[tuple[str, int]] = []
                for t in self.lexical.search_folders(q.weights, CANDIDATE_TITLES, shas):
                    pages = doc_pages.get(t.sha256) or [1]
                    folder_rank.extend((t.sha256, p) for p in pages[:TITLE_PAGES_PER_DOC])
                if folder_rank:
                    rankings.append(folder_rank)
                    weights.append(FOLDER_WEIGHT)

        if req.image_intent and self.image_docs and wants_image(req.query):
            images = [key for key, _ in rrf(rankings, weights=weights) if key[0] in self.image_docs]
            if images:
                rankings.append(images)
                weights.append(IMAGE_INTENT_WEIGHT)

        want = query_period(req.query, self.today) if req.date_intent else None
        if want is not None:
            levels = {
                key: match_level(self.doc_periods.get(key[0]), want)
                for key, _ in rrf(rankings, weights=weights)
            }
            dated = [k for k in levels if levels[k] == 2] + [k for k in levels if levels[k] == 1]
            if dated:
                rankings.append(dated)
                weights.append(DATE_INTENT_WEIGHT)

        fused = rrf(rankings, weights=weights)
        if want is not None and req.date_demote and DATE_MISMATCH_FACTOR < 1.0:
            # 날짜가 확실히 다른 연도인 문서는 점수를 깎는다 (날짜를 모르는 문서는 그대로)
            periods = self.doc_periods
            fused = sorted(
                (
                    (key, score * DATE_MISMATCH_FACTOR)
                    if (p := periods.get(key[0])) is not None and p.year != want.year
                    else (key, score)
                    for key, score in fused
                ),
                key=lambda x: -x[1],
            )
        rr_scores: dict[tuple[str, int], float] = {}
        if req.rerank and self.reranker is not None and fused:
            fused, rr_scores = self._rerank(req, fused[: max(req.k, RERANK_TOP)])
        fused = fused[: req.k]
        hits = [
            self._hit(sha, page_no, rank, score, page_chunks.get((sha, page_no), []), q)
            for rank, ((sha, page_no), score) in enumerate(fused, 1)
        ]
        if rr_scores:
            hits = [replace(h, rerank_score=rr_scores.get((h.doc_id, h.page_no))) for h in hits]
        return hits

    def _rerank(
        self, req: SearchRequest, fused: list[tuple[tuple[str, int], float]]
    ) -> tuple[list[tuple[tuple[str, int], float]], dict[tuple[str, int], float]]:
        """상위 RERANK_TOP쪽: 기존 순위와 재정렬 순위를 RRF로 섞는다(사진 의도·날짜 보정 유지).
        재정렬 점수가 기준 아래인 쪽은 뺀다. 아래쪽(재정렬 안 한 쪽)은 뒤에 그대로."""
        assert self.reranker is not None
        head, rest = fused[:RERANK_TOP], fused[RERANK_TOP:]
        texts = []
        for (sha, page_no), _ in head:
            # 그 쪽의 검색 조각 전부 (본문·표·OCR·그림 설명 — 사진은 그림 설명뿐)
            body = " ".join(
                " ".join(r[0].split())
                for r in self.conn.execute(
                    "SELECT text FROM chunks WHERE sha256=? AND page_no=? ORDER BY seq",
                    (sha, page_no),
                )
            )[:RERANK_TEXT_CHARS]
            texts.append(f"{self.titles.get(sha, '')}\n{body}")
        scores = dict(zip((k for k, _ in head), self.reranker.score(req.query, texts), strict=True))
        by_rerank = sorted(scores, key=lambda k: -scores[k])
        mixed = rrf([[k for k, _ in head], by_rerank], weights=[1.0, RERANK_WEIGHT])
        floor = RERANK_MIN if req.rerank_min is None else req.rerank_min
        kept = [(k, s) for k, s in mixed if scores[k] >= floor]
        if floor > 0:
            return kept, scores
        low = min((s for _, s in kept), default=0.0)
        tail = [(k, low * 0.5 * (1 - i / max(len(rest), 1))) for i, (k, _) in enumerate(rest)]
        return kept + tail, scores

    def _hit(
        self,
        sha: str,
        page_no: int,
        rank: int,
        score: float,
        chunk_ids: list[int],
        q: ExpandedQuery,
    ) -> SearchHit:
        if chunk_ids:
            row = self.conn.execute(
                "SELECT text, chunk_type FROM chunks WHERE id=?", (chunk_ids[0],)
            ).fetchone()
        else:
            row = self.conn.execute(
                "SELECT text, 'text' FROM page_texts WHERE sha256=? AND page_no=?", (sha, page_no)
            ).fetchone()
        page = self.conn.execute(
            "SELECT image_id, thumb_id FROM pages WHERE sha256=? AND page_no=?", (sha, page_no)
        ).fetchone()
        file_id = self.conn.execute(
            "SELECT MIN(id) FROM files WHERE sha256=? AND status='done'", (sha,)
        ).fetchone()[0]
        return SearchHit(
            doc_id=sha,
            source_db=self.name,
            title=self.titles.get(sha, ""),
            page_no=page_no,
            snippet=_snippet(row[0], q.weights) if row else "",
            image_ids=tuple(page) if page else (),
            rank=rank,
            score=score,
            origin_ref=f"file:{file_id}" if file_id is not None else "",
            chunk_ids=tuple(chunk_ids),
            # AI가 만든 글(OCR 판독·그림 설명)은 원문과 구분해 표시
            snippet_source=row[1] if row and row[1] in ("ocr", "figure") else "text",
        )
