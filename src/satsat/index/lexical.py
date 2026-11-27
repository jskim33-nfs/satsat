"""키워드 색인: 청크 BM25 + 문서 제목(파일 이름) BM25.

- 청크 토큰은 암호화 DB(`chunk_tokens`)에 캐시한다. 새·바뀐 청크만 형태소 분석한다.
  청크가 지워지면(재추출) 외래 키로 토큰도 지워진다.
- 색인에는 현재 살아 있는 문서(files.status='done')의 청크만 넣는다.
- 색인 텍스트 = 제목 경로 + 본문. 제목 경로가 같은 절의 청크를 함께 끌어올린다.
- 문서 제목 색인은 따로 두고 검색 단계에서 RRF로 합친다 (청크마다 제목을 덧붙이면 길이 왜곡).
"""

from __future__ import annotations

import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import PurePath

import sqlcipher3

from satsat.extract.pipeline import ensure_schema as extract_schema
from satsat.index.bm25 import Bm25Index
from satsat.index.tokenizer import KoreanTokenizer

INDEX_TYPE = "bm25"

SCHEMA = """
CREATE TABLE IF NOT EXISTS chunk_tokens (
    chunk_id  INTEGER PRIMARY KEY REFERENCES chunks(id) ON DELETE CASCADE,
    tokenizer TEXT NOT NULL,
    tokens    TEXT NOT NULL      -- 공백으로 구분 (토큰에는 공백이 없다)
);
CREATE TABLE IF NOT EXISTS index_info (
    index_type    TEXT PRIMARY KEY,
    model_name    TEXT NOT NULL,
    model_version TEXT NOT NULL,
    built_at      REAL NOT NULL,
    doc_count     INTEGER NOT NULL
);
"""

_LIVE_SHAS = "SELECT DISTINCT sha256 FROM files WHERE status='done'"


def ensure_schema(conn: sqlcipher3.Connection) -> None:
    extract_schema(conn)
    conn.executescript(SCHEMA)


def chunk_index_text(heading_path: str, text: str) -> str:
    return f"{heading_path}\n{text}" if heading_path else text


def update_tokens(
    conn: sqlcipher3.Connection,
    tokenizer: KoreanTokenizer,
    *,
    sha: str | None = None,
    batch: int = 500,
) -> int:
    """토큰이 없거나 분석기 버전이 다른 청크를 분석해 캐시한다. 처리한 청크 수."""
    ensure_schema(conn)
    where = "(t.chunk_id IS NULL OR t.tokenizer != ?)"
    params: list = [tokenizer.version]
    if sha is not None:
        where += " AND c.sha256 = ?"
        params.append(sha)
    rows = conn.execute(
        "SELECT c.id, c.heading_path, c.text FROM chunks c "
        f"LEFT JOIN chunk_tokens t ON t.chunk_id = c.id WHERE {where}",
        params,
    ).fetchall()
    done = 0
    for i in range(0, len(rows), batch):
        part = rows[i : i + batch]
        tokens = tokenizer.tokenize_many(chunk_index_text(r[1], r[2]) for r in part)
        with conn:
            conn.executemany(
                "INSERT OR REPLACE INTO chunk_tokens VALUES (?,?,?)",
                [(r[0], tokenizer.version, " ".join(t)) for r, t in zip(part, tokens, strict=True)],
            )
        done += len(part)
    return done


@dataclass(frozen=True)
class ChunkHit:
    chunk_id: int
    sha256: str
    page_no: int
    score: float


@dataclass(frozen=True)
class TitleHit:
    sha256: str
    score: float


@dataclass
class LexicalIndex:
    tokenizer: KoreanTokenizer
    chunks: Bm25Index
    titles: Bm25Index
    chunk_meta: dict[int, tuple[str, int]]  # chunk_id → (sha256, page_no)
    title_shas: list[str]
    chunks_by_sha: dict[str, list[int]] = field(default_factory=dict)
    # 폴더 이름 색인 (title_shas와 같은 순서) — 단서 없는 파일(사진)을 사건 폴더로 찾기
    folders: Bm25Index | None = None

    def search_folders(
        self, query: Mapping[str, float] | Sequence[str], k: int = 100, shas: set[str] | None = None
    ) -> list[TitleHit]:
        if self.folders is None:
            return []
        allowed = None
        if shas is not None:
            allowed = {i for i, s in enumerate(self.title_shas) if s in shas}
        return [
            TitleHit(self.title_shas[h.key], h.score)
            for h in self.folders.search(query, k, allowed)
        ]

    def query_tokens(self, text: str) -> list[str]:
        return self.tokenizer.tokenize(text)

    def search_chunks(
        self,
        query: Mapping[str, float] | Sequence[str],
        k: int = 100,
        shas: set[str] | None = None,
    ) -> list[ChunkHit]:
        allowed = None
        if shas is not None:
            allowed = {cid for s in shas for cid in self.chunks_by_sha.get(s, ())}
        return [
            ChunkHit(h.key, *self.chunk_meta[h.key], h.score)
            for h in self.chunks.search(query, k, allowed)
        ]

    def search_titles(
        self,
        query: Mapping[str, float] | Sequence[str],
        k: int = 100,
        shas: set[str] | None = None,
    ) -> list[TitleHit]:
        allowed = None
        if shas is not None:
            allowed = {i for i, s in enumerate(self.title_shas) if s in shas}
        return [
            TitleHit(self.title_shas[h.key], h.score) for h in self.titles.search(query, k, allowed)
        ]


def document_titles(conn: sqlcipher3.Connection) -> dict[str, str]:
    """내용 해시 → 대표 파일 이름(확장자 제외). 같은 내용의 사본이 여럿이면 가장 먼저 등록된 것."""
    titles: dict[str, str] = {}
    for sha, rel in conn.execute(
        "SELECT sha256, rel_path FROM files WHERE status='done' ORDER BY id"
    ):
        titles.setdefault(sha, PurePath(rel).stem)
    return titles


def document_folders(conn: sqlcipher3.Connection) -> dict[str, str]:
    """내용 해시 → 원본 폴더 안의 상위 폴더 이름들 (대표 파일 기준, 원본 폴더 자체는 빼고)."""
    folders: dict[str, str] = {}
    for sha, rel in conn.execute(
        "SELECT sha256, rel_path FROM files WHERE status='done' ORDER BY id"
    ):
        folders.setdefault(sha, " ".join(PurePath(rel).parent.parts))
    return folders


def title_text(name: str) -> str:
    """파일 이름 → 형태소 분석할 글. 밑줄로 이은 이름('화재사고_월별통계')은 형태소 분석기가
    한 덩어리로 보아 '월별통계'가 '월'·'통계'로 나뉘지 않는다 → 밑줄을 띄어쓰기로."""
    return re.sub(r"_+", " ", name)


def load_lexical(conn: sqlcipher3.Connection, tokenizer: KoreanTokenizer) -> LexicalIndex:
    """밀린 토큰을 분석하고 살아 있는 문서로 색인을 만든다."""
    update_tokens(conn, tokenizer)
    chunks = Bm25Index()
    meta: dict[int, tuple[str, int]] = {}
    by_sha: dict[str, list[int]] = {}
    for cid, sha, page_no, tokens in conn.execute(
        "SELECT c.id, c.sha256, c.page_no, t.tokens FROM chunks c "
        "JOIN chunk_tokens t ON t.chunk_id = c.id "
        f"WHERE c.sha256 IN ({_LIVE_SHAS}) ORDER BY c.id"
    ):
        chunks.add(cid, tokens.split())
        meta[cid] = (sha, page_no)
        by_sha.setdefault(sha, []).append(cid)

    titles = document_titles(conn)
    title_shas = list(titles)
    title_index = Bm25Index.build(
        (i, toks)
        for i, toks in enumerate(tokenizer.tokenize_many(title_text(titles[s]) for s in title_shas))
    )
    folders = document_folders(conn)
    folder_index = Bm25Index.build(
        (i, toks)
        for i, toks in enumerate(
            tokenizer.tokenize_many(title_text(folders.get(s, "")) for s in title_shas)
        )
    )
    with conn:
        conn.execute(
            "INSERT OR REPLACE INTO index_info VALUES (?,?,?,?,?)",
            (INDEX_TYPE, "kiwi", tokenizer.version, time.time(), len(by_sha)),
        )
    return LexicalIndex(tokenizer, chunks, title_index, meta, title_shas, by_sha, folder_index)
