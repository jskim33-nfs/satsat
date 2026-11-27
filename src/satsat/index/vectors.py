"""텍스트 벡터 색인.

- 문서(내용 해시)마다 청크 벡터를 float16 행렬로 묶어 암호화 저장소에 넣는다 (평문 벡터 파일 없음).
- 메타 DB `doc_vectors`에 임베딩 키·모델 버전·청크 구성 서명을 기록한다.
  모델 버전이나 청크(재추출)가 바뀐 문서만 다시 임베딩한다. 임베딩 키마다 색인이 따로다.
- 검색: 시작할 때 살아 있는 문서의 벡터를 메모리에 올려 내적(코사인)으로 전부 비교한다.
  수만 청크 규모에서는 근사 색인(FAISS 등) 없이 수 ms.
- 색인 텍스트는 BM25와 같다 (제목 경로 + 본문).
"""

from __future__ import annotations

import hashlib
import io
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass

import numpy as np
import sqlcipher3

from satsat.index.lexical import ChunkHit, chunk_index_text
from satsat.index.lexical import ensure_schema as lexical_schema
from satsat.models.base import Embedder
from satsat.store.storage import Storage

BLOB_NAMESPACE = "vectors"
KEY_BYTES = 16

SCHEMA = """
CREATE TABLE IF NOT EXISTS doc_vectors (
    model_key     TEXT NOT NULL,
    sha256        TEXT NOT NULL,
    model_id      TEXT NOT NULL,
    model_version TEXT NOT NULL,
    blob_id       TEXT NOT NULL,
    n             INTEGER NOT NULL,
    dim           INTEGER NOT NULL,
    chunk_sig     TEXT NOT NULL,
    created_at    REAL NOT NULL,
    PRIMARY KEY (model_key, sha256)
);
"""

_LIVE_SHAS = "SELECT DISTINCT sha256 FROM files WHERE status='done'"


def ensure_schema(conn: sqlcipher3.Connection) -> None:
    lexical_schema(conn)
    conn.executescript(SCHEMA)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(doc_vectors)")}
    if "text_keys" not in cols:  # 글 지문을 함께 저장했는지 (예전 묶음은 0 → 지문만 채움)
        conn.execute("ALTER TABLE doc_vectors ADD COLUMN text_keys INTEGER NOT NULL DEFAULT 0")


def _chunk_sig(rows: Iterable[tuple[int, str, str]]) -> str:
    """청크 구성 서명: id + 제목 경로 + 본문 (SQLite는 지운 id를 재사용 → id만으로는 부족)."""
    h = hashlib.sha256()
    for cid, heading, text in rows:
        h.update(f"{cid}\x1f{heading}\x1f{text}\x1e".encode())
    return h.hexdigest()[:16]


def _text_key(heading: str, text: str) -> bytes:
    """청크 글 지문 (임베딩 입력과 같은 글). 재추출로 id가 바뀌어도 글이 같으면 벡터를 다시 쓴다."""
    return hashlib.blake2b(chunk_index_text(heading, text).encode(), digest_size=KEY_BYTES).digest()


def _pack(ids: np.ndarray, vecs: np.ndarray, keys: list[bytes]) -> bytes:
    buf = io.BytesIO()
    key_arr = np.frombuffer(b"".join(keys), dtype=np.uint8).reshape(len(keys), KEY_BYTES)
    np.savez(buf, ids=ids.astype(np.int64), vecs=vecs.astype(np.float16), keys=key_arr)
    return buf.getvalue()


def _unpack(data: bytes) -> tuple[np.ndarray, np.ndarray]:
    with np.load(io.BytesIO(data), allow_pickle=False) as z:
        return z["ids"], z["vecs"]


def _unpack_by_key(data: bytes) -> dict[bytes, np.ndarray]:
    """글 지문 → 벡터 (지문이 없는 예전 묶음이면 빈 사전)."""
    with np.load(io.BytesIO(data), allow_pickle=False) as z:
        if "keys" not in z.files:
            return {}
        return {bytes(k): v for k, v in zip(z["keys"], z["vecs"], strict=True)}


def update_vectors(
    storage: Storage,
    conn: sqlcipher3.Connection,
    embedder: Embedder,
    key: str,
    *,
    sha: str | None = None,
    should_stop: Callable[[], bool] = lambda: False,
    on_doc: Callable[[int, int], None] | None = None,
    stats_out: dict[str, int] | None = None,
) -> int:
    """벡터가 없거나 낡은 문서를 임베딩한다. 처리한 문서 수. 문서 단위라 중단해도 이어서 된다.

    재추출로 청크 id만 바뀐 경우: 같은 모델 버전의 예전 벡터 중 글 지문이 같은 청크는 다시 쓰고,
    새로 생기거나 바뀐 청크만 모델로 임베딩한다 (전체 재추출 뒤 전체 재임베딩 방지).
    지문이 없는 예전 묶음은 청크가 그대로면 모델 없이 지문만 채운다.
    stats_out을 주면 {"embedded": 모델로 계산한 청크 수, "reused": 다시 쓴 청크 수}를 채운다."""
    ensure_schema(conn)
    if sha is not None:
        shas = [sha]
    else:
        shas = [r[0] for r in conn.execute(f"{_LIVE_SHAS} ORDER BY sha256")]
    existing = {
        r[0]: (r[1], r[2], r[3], r[4])
        for r in conn.execute(
            "SELECT sha256, model_version, chunk_sig, blob_id, text_keys FROM doc_vectors "
            "WHERE model_key=?",
            (key,),
        )
    }
    todo: list[tuple[str, list[tuple[int, str, str]]]] = []
    for s in shas:
        rows = conn.execute(
            "SELECT id, heading_path, text FROM chunks WHERE sha256=? ORDER BY id", (s,)
        ).fetchall()
        prev = existing.get(s)
        if prev and prev[0] == embedder.version and prev[1] == _chunk_sig(rows) and prev[3]:
            continue
        todo.append((s, rows))

    done = 0
    stats = {"embedded": 0, "reused": 0}
    for s, rows in todo:
        if should_stop():
            break
        ids = np.array([r[0] for r in rows], dtype=np.int64)
        keys = [_text_key(r[1], r[2]) for r in rows]
        old = existing.get(s)
        reuse: dict[bytes, np.ndarray] = {}
        if old and old[0] == embedder.version and storage.blobs.exists(old[2]):
            data = storage.blobs.get(old[2])
            reuse = _unpack_by_key(data)
            if not reuse and old[1] == _chunk_sig(rows):  # 지문 없는 예전 묶음, 청크 그대로
                _, old_vecs = _unpack(data)
                reuse = dict(zip(keys, old_vecs, strict=True))
        missing = [i for i, k in enumerate(keys) if k not in reuse]
        new_vecs = (
            embedder.embed_documents([chunk_index_text(rows[i][1], rows[i][2]) for i in missing])
            if missing
            else np.zeros((0, embedder.dim), dtype=np.float32)
        )
        fresh = dict(zip((keys[i] for i in missing), new_vecs, strict=True))
        vecs = (
            np.stack([fresh[k] if k in fresh else reuse[k] for k in keys]).astype(np.float32)
            if rows
            else np.zeros((0, embedder.dim), dtype=np.float32)
        )
        stats["embedded"] += len(missing)
        stats["reused"] += len(rows) - len(missing)
        sig = _chunk_sig(rows)
        blob_id = storage.blobs.put_named(
            BLOB_NAMESPACE, f"{key}:{embedder.version}:{s}:{sig}", _pack(ids, vecs, keys)
        )
        with conn:
            conn.execute(
                "INSERT OR REPLACE INTO doc_vectors(model_key, sha256, model_id, model_version, "
                "blob_id, n, dim, chunk_sig, created_at, text_keys) VALUES (?,?,?,?,?,?,?,?,?,1)",
                (key, s, embedder.model_id, embedder.version, blob_id, len(rows), embedder.dim,
                 sig, time.time()),
            )  # fmt: skip
        if old and old[2] != blob_id and storage.blobs.exists(old[2]):
            storage.blobs.delete(old[2])
        done += 1
        if on_doc:
            on_doc(done, len(todo))
    if stats_out is not None:
        stats_out.update(stats)
    return done


@dataclass
class VectorIndex:
    key: str
    model_id: str
    model_version: str
    matrix: np.ndarray  # (n, dim) float32, 행 정규화
    chunk_ids: np.ndarray  # (n,) int64
    shas: list[str]  # 행 → 문서
    page_nos: np.ndarray  # (n,) 행 → 쪽
    stale_docs: int = 0  # 버전이 달라 빠진 문서 수 (재임베딩 필요)

    def __len__(self) -> int:
        return len(self.chunk_ids)

    def search(
        self, query: np.ndarray, k: int = 100, shas: set[str] | None = None
    ) -> list[ChunkHit]:
        if len(self) == 0:
            return []
        scores = self.matrix @ query.astype(np.float32)
        if shas is not None:
            mask = np.fromiter((s in shas for s in self.shas), dtype=bool, count=len(self.shas))
            scores = np.where(mask, scores, -np.inf)
        k = min(k, len(scores))
        top = np.argpartition(-scores, k - 1)[:k]
        top = top[np.argsort(-scores[top], kind="stable")]
        return [
            ChunkHit(int(self.chunk_ids[i]), self.shas[i], int(self.page_nos[i]), float(scores[i]))
            for i in top
            if np.isfinite(scores[i])
        ]


def load_vectors(
    storage: Storage, conn: sqlcipher3.Connection, key: str, embedder: Embedder
) -> VectorIndex:
    """살아 있는 문서 중 현재 모델 버전으로 만든 벡터만 올린다."""
    ensure_schema(conn)
    rows = conn.execute(
        "SELECT sha256, model_version, blob_id FROM doc_vectors "
        f"WHERE model_key=? AND sha256 IN ({_LIVE_SHAS}) ORDER BY sha256",
        (key,),
    ).fetchall()
    pages = dict(
        conn.execute(f"SELECT id, page_no FROM chunks WHERE sha256 IN ({_LIVE_SHAS})").fetchall()
    )
    mats: list[np.ndarray] = []
    ids: list[np.ndarray] = []
    shas: list[str] = []
    stale = 0
    for sha, version, blob_id in rows:
        if version != embedder.version:
            stale += 1
            continue
        cids, vecs = _unpack(storage.blobs.get(blob_id))
        if len(cids) == 0:
            continue
        mats.append(vecs.astype(np.float32))
        ids.append(cids)
        shas.extend([sha] * len(cids))
    dim = embedder.dim
    matrix = np.vstack(mats) if mats else np.zeros((0, dim), dtype=np.float32)
    chunk_ids = np.concatenate(ids) if ids else np.zeros(0, dtype=np.int64)
    page_nos = np.array([pages.get(int(c), 0) for c in chunk_ids], dtype=np.int32)
    with conn:
        conn.execute(
            "INSERT OR REPLACE INTO index_info VALUES (?,?,?,?,?)",
            (f"vector:{key}", embedder.model_id, embedder.version, time.time(),
             len(set(shas))),
        )  # fmt: skip
    return VectorIndex(
        key, embedder.model_id, embedder.version, matrix, chunk_ids, shas, page_nos, stale
    )
