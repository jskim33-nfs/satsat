"""유사 중복 묶음 (PRD 4.1 [P1], 데이터 모델의 duplicate_group_id).

같은 내용인데 형식·판·이름만 다른 문서(PPTX와 PDF 변환본, 개정판, 이름만 바꾼 사본)를
한 묶음으로 둔다.
지우지 않는다 — 판마다 개정 내용이 다를 수 있어 근거 추적에 필요. 검색 화면에서 접어서 보여 준다.

판정 (2026-11-26 실측으로 정함, D-25):
- 내용 겹침 = 문서 토큰 3-gram 집합의 Jaccard (MinHash 128개로 추정)
- 같은 문서 번호(팩의 doc_code 정규식)인데 번호가 다르면 절대 묶지 않는다 (같은 양식의 다른 SOP)
- 묶음: 겹침 ≥ STRONG, 또는 겹침 ≥ WEAK 이면서 (문서 번호가 같거나 파일 이름이 NAME 이상 비슷)
- 이름(확장자 제외)이 같은 문서: 쪽 수가 같거나 낱말 겹침(순서 무시) ≥ SAME_NAME_BAG이면 묶음
  (HWP·PDF는 글 순서가 달라 3-gram 겹침이 낮다, 2026-11-27 실측)
- 사람이 "같은 문서 아님"으로 푼 쌍(dup_splits)은 묶지 않는다
- 사슬 묶음 방지: 번호가 다른 두 묶음은 합치지 않는다

저장: 서명·묶음은 암호화 DB. 로그·출력에는 문서 ID와 숫자만.
"""

from __future__ import annotations

import hashlib
import re
import zlib
from collections import Counter, defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import PureWindowsPath

import numpy as np
import sqlcipher3

SIG_VERSION = 2  # 2: AI 그림 설명 청크 제외 (대표만 설명이 붙어 다른 판과 유사도가 떨어짐)
SIG_SKIP_TYPES = ("figure",)  # 원문이 아닌 생성 청크는 서명에서 뺀다
_SKIP_MARKS = ",".join("?" * len(SIG_SKIP_TYPES))
NUM_PERM = 128
SHINGLE = 3
MIN_TOKENS = 30  # 이보다 짧은 문서(사진 한 장 등)는 묶지 않는다
STRONG = 0.7
WEAK = 0.4
NAME = 0.9
SAME_NAME_MIN = 6  # 이름 규칙은 확장자 뺀 이름이 이 글자 이상일 때만 ('감전'처럼 짧은 이름 제외)
SAME_NAME_BAG = 0.6  # 이름이 같고 쪽 수가 다를 때: 낱말(순서 무시) 겹침이 이 이상이면 묶음

SCHEMA = """
CREATE TABLE IF NOT EXISTS doc_sigs (
    sha256      TEXT PRIMARY KEY,
    version     INTEGER NOT NULL,
    tokens_hash TEXT NOT NULL,     -- 토큰이 바뀌면 다시 계산
    sig         BLOB               -- NUM_PERM개 uint64, 짧은 문서는 NULL
);
CREATE TABLE IF NOT EXISTS doc_groups (
    sha256   TEXT PRIMARY KEY,
    group_id TEXT NOT NULL          -- 묶음 안 대표 sha256 (가장 작은 값)
);
CREATE TABLE IF NOT EXISTS dup_splits (  -- 사람이 "같은 문서 아님"으로 푼 쌍 (sha_a < sha_b)
    sha_a TEXT NOT NULL,
    sha_b TEXT NOT NULL,
    PRIMARY KEY (sha_a, sha_b)
);
"""

_LIVE = "SELECT DISTINCT sha256 FROM files WHERE status='done'"
_P = np.uint64((1 << 61) - 1)
_rng = np.random.default_rng(20261126)
_A = _rng.integers(1, int(_P), NUM_PERM, dtype=np.uint64)
_B = _rng.integers(0, int(_P), NUM_PERM, dtype=np.uint64)


def ensure_schema(conn: sqlcipher3.Connection) -> None:
    conn.executescript(SCHEMA)


def signature(tokens: list[str]) -> np.ndarray | None:
    if len(tokens) < MIN_TOKENS:
        return None
    sh = {zlib.crc32(" ".join(tokens[i : i + SHINGLE]).encode()) for i in range(len(tokens) - 2)}
    arr = np.fromiter(sh, dtype=np.uint64, count=len(sh))
    return ((np.outer(arr, _A) + _B) % _P).min(axis=0)


def update_signatures(conn: sqlcipher3.Connection) -> int:
    """토큰이 바뀐(또는 새) 문서의 서명을 계산한다. 계산한 문서 수."""
    ensure_schema(conn)
    have = {
        r[0]: (r[1], r[2])
        for r in conn.execute("SELECT sha256, version, tokens_hash FROM doc_sigs")
    }
    toks: dict[str, list[str]] = defaultdict(list)
    for sha, t in conn.execute(
        f"SELECT c.sha256, t.tokens FROM chunks c JOIN chunk_tokens t ON t.chunk_id = c.id "
        f"WHERE c.sha256 IN ({_LIVE}) AND c.chunk_type NOT IN "
        f"({','.join('?' * len(SIG_SKIP_TYPES))}) ORDER BY c.sha256, c.seq",
        SIG_SKIP_TYPES,
    ):
        toks[sha].extend(t.split())
    rows = []
    for sha, words in toks.items():
        h = hashlib.sha256(" ".join(words).encode()).hexdigest()
        if have.get(sha) == (SIG_VERSION, h):
            continue
        sig = signature(words)
        rows.append((sha, SIG_VERSION, h, None if sig is None else sig.tobytes()))
    if rows:
        with conn:
            conn.executemany(
                "INSERT OR REPLACE INTO doc_sigs(sha256, version, tokens_hash, sig) "
                "VALUES (?,?,?,?)",
                rows,
            )
    return len(rows)


def _stem(name: str) -> str:
    n = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", name).lower()
    return re.sub(r"[\s_\-.()\[\]·,]+", "", n)


def doc_code(name: str, pattern: re.Pattern[str] | None) -> str | None:
    """팩이 정한 문서 번호 (예: 기관 SOP 번호). 정규식의 그룹을 이어 정규화."""
    if pattern is None:
        return None
    m = pattern.search(name)
    if not m:
        return None
    parts = [g for g in m.groups() if g] or [m.group(0)]
    return "-".join(p.upper() for p in parts)


@dataclass(frozen=True)
class GroupReport:
    docs: int
    groups: int  # 2개 이상인 묶음 수
    grouped_docs: int


def rebuild_groups(conn: sqlcipher3.Connection, code_pattern: str | None = None) -> GroupReport:
    """색인된 문서 전체로 묶음을 다시 만든다 (문서 수천 개까지는 전수 비교로 충분)."""
    ensure_schema(conn)
    pat = re.compile(code_pattern) if code_pattern else None
    names = {
        sha: PureWindowsPath(rel).name
        for sha, rel in conn.execute(
            "SELECT sha256, MIN(rel_path) FROM files WHERE status='done' GROUP BY sha256"
        )
    }
    sigs = {
        sha: np.frombuffer(b, dtype=np.uint64)
        for sha, b in conn.execute("SELECT sha256, sig FROM doc_sigs WHERE sig IS NOT NULL")
        if sha in names
    }
    docs = sorted(names)
    splits = {(a, b) for a, b in conn.execute("SELECT sha_a, sha_b FROM dup_splits")}
    codes = {d: doc_code(names[d], pat) for d in docs}
    stems = {d: _stem(names[d]) for d in docs}

    parent = {d: d for d in docs}
    group_code: dict[str, str | None] = dict(codes)  # 묶음(루트)의 문서 번호

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def blocked(a: str, b: str) -> bool:
        ca, cb = codes[a], codes[b]
        return (min(a, b), max(a, b)) in splits or bool(ca and cb and ca != cb)

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra == rb:
            return
        ga, gb = group_code[ra], group_code[rb]
        if ga and gb and ga != gb:  # 번호가 다른 두 묶음은 합치지 않는다
            return
        root, child = min(ra, rb), max(ra, rb)
        parent[child] = root
        group_code[root] = ga or gb

    sig_docs = sorted(sigs)
    if sig_docs:
        mat = np.stack([sigs[d] for d in sig_docs])
        for i, a in enumerate(sig_docs):
            sim = (mat[i + 1 :] == mat[i]).mean(axis=1)
            for j in np.nonzero(sim >= WEAK)[0]:
                b = sig_docs[i + 1 + int(j)]
                s = float(sim[j])
                if blocked(a, b):
                    continue
                same_code = bool(codes[a] and codes[a] == codes[b])
                if not (s >= STRONG or same_code or (
                        SequenceMatcher(None, stems[a], stems[b]).ratio() >= NAME)):  # fmt: skip
                    continue
                union(a, b)

    # 이름이 같은 다른 형식(HWP와 PDF 변환본 등): 글이 뽑히는 순서가 달라 3-gram 겹침이 낮게 나온다
    # (실측: 이름·쪽 수 같은 쌍 66개가 겹침 0.03~0.40). 쪽 수가 같거나 낱말 겹침이 높으면 묶는다.
    by_stem: dict[str, list[str]] = defaultdict(list)
    for d in docs:
        if len(stems[d]) >= SAME_NAME_MIN:
            by_stem[stems[d]].append(d)
    pages = dict(conn.execute("SELECT sha256, page_count FROM renditions"))
    bags: dict[str, Counter[str]] = {}

    def bag(d: str) -> Counter[str]:
        if d not in bags:
            bags[d] = Counter(
                tok
                for (t,) in conn.execute(
                    "SELECT t.tokens FROM chunks c JOIN chunk_tokens t ON t.chunk_id = c.id "
                    f"WHERE c.sha256=? AND c.chunk_type NOT IN ({_SKIP_MARKS})",
                    (d, *SIG_SKIP_TYPES),
                )
                for tok in t.split()
            )
        return bags[d]

    for same in by_stem.values():
        for i, a in enumerate(same):
            for b in same[i + 1 :]:
                if blocked(a, b):
                    continue
                if pages.get(a) and pages.get(a) == pages.get(b):
                    union(a, b)
                    continue
                ba, bb = bag(a), bag(b)
                union_n = sum((ba | bb).values())
                if union_n and sum((ba & bb).values()) / union_n >= SAME_NAME_BAG:
                    union(a, b)

    members: dict[str, list[str]] = defaultdict(list)
    for d in docs:
        members[find(d)].append(d)
    rows = [(d, min(ms)) for ms in members.values() if len(ms) > 1 for d in ms]
    with conn:
        conn.execute("DELETE FROM doc_groups")
        conn.executemany("INSERT INTO doc_groups(sha256, group_id) VALUES (?,?)", rows)
    multi = [ms for ms in members.values() if len(ms) > 1]
    return GroupReport(len(docs), len(multi), sum(len(m) for m in multi))


def load_groups(conn: sqlcipher3.Connection) -> dict[str, str]:
    """sha256 → 묶음 ID (묶인 문서만). 표가 없으면 빈 사전."""
    ensure_schema(conn)
    return dict(conn.execute("SELECT sha256, group_id FROM doc_groups"))


def split_pair(conn: sqlcipher3.Connection, a: str, b: str) -> None:
    """두 문서를 "같은 문서 아님"으로 기록한다 (다음 rebuild_groups부터 반영)."""
    ensure_schema(conn)
    with conn:
        conn.execute(
            "INSERT OR IGNORE INTO dup_splits(sha_a, sha_b) VALUES (?,?)", (min(a, b), max(a, b))
        )


def split_out(conn: sqlcipher3.Connection, sha: str) -> int:
    """문서 하나를 지금 묶음에서 뺀다 (같은 묶음의 다른 판 모두와 '같은 문서 아님'). 쌍 수."""
    groups = load_groups(conn)
    gid = groups.get(sha)
    others = [s for s, g in groups.items() if g == gid and s != sha] if gid else []
    for other in others:
        split_pair(conn, sha, other)
    return len(others)


def unsplit(conn: sqlcipher3.Connection, sha: str) -> int:
    """split_out 되돌리기: 이 문서가 든 '같은 문서 아님' 기록을 지운다. 지운 쌍 수."""
    ensure_schema(conn)
    with conn:
        return conn.execute("DELETE FROM dup_splits WHERE sha_a=? OR sha_b=?", (sha, sha)).rowcount


def list_splits(conn: sqlcipher3.Connection) -> list[tuple[str, str]]:
    ensure_schema(conn)
    return conn.execute("SELECT sha_a, sha_b FROM dup_splits ORDER BY sha_a, sha_b").fetchall()
