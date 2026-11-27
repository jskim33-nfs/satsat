"""실제 환경 평문 점검 (SECURITY.md 7절, PRD 완료 기준 12).

색인된 실제 문서에서 문장 조각을 무작위로 뽑아, 데이터 폴더와 OS 임시 폴더의 파일을 바이트로 훑는다.
조각이 (UTF-8·UTF-16·CP949 중 어느 인코딩으로든) 보이는 파일 = 평문이 새어 나간 곳.
- 원본 폴더는 원래 평문이므로 제외한다.
- 뽑은 조각은 메모리에만 두고 출력하지 않는다. 출력은 숫자와 '평문이 보인 파일 경로'뿐 (화면 전용).
- 한글·PowerPoint 자동화가 임시 폴더에 남기는 파일처럼 합성 자료 테스트로는 못 잡는 경로를 본다.
"""

from __future__ import annotations

import contextlib
import os
import random
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import sqlcipher3

PHRASE_CHARS = 16  # 뽑는 조각 길이 (글자)
MIN_HANGUL = 10  # 조각 안 한글 최소 개수 (숫자·기호뿐인 흔한 조각 제외)
ENCODINGS = ("utf-8", "utf-16-le", "cp949")
READ_BLOCK = 64 * 1024 * 1024
_HANGUL = re.compile(r"[가-힣]")
_SPACES = re.compile(r"\s+")


def sample_phrases(
    conn: sqlcipher3.Connection, n: int = 20, rng: random.Random | None = None
) -> list[str]:
    """원문 청크에서 조각 n개 (한 줄 안의 연속 글자, 한글이 충분한 것만). 메모리에만."""
    rng = rng or random.SystemRandom()
    rows = conn.execute(
        "SELECT text FROM chunks WHERE chunk_type IN ('body', 'notes', 'ocr', 'caption') "
        "AND length(text) >= 40 AND sha256 IN (SELECT sha256 FROM files WHERE status='done')"
    ).fetchall()
    rng.shuffle(rows)
    out: list[str] = []
    for (text,) in rows:
        lines = [ln for ln in (_SPACES.sub(" ", x).strip() for x in text.splitlines())
                 if len(ln) >= PHRASE_CHARS]  # fmt: skip
        if not lines:
            continue
        line = rng.choice(lines)
        starts = list(range(0, len(line) - PHRASE_CHARS + 1))
        rng.shuffle(starts)
        for start in starts:  # 한글이 충분한 자리가 나올 때까지
            piece = line[start : start + PHRASE_CHARS]
            if len(_HANGUL.findall(piece)) >= MIN_HANGUL and piece not in out:
                out.append(piece)
                break
        if len(out) >= n:
            break
    return out


def patterns(phrases: Iterable[str]) -> list[bytes]:
    out = []
    for p in phrases:
        for enc in ENCODINGS:
            with contextlib.suppress(UnicodeEncodeError):  # CP949에 없는 글자
                out.append(p.encode(enc))
    return out


_FILE_ATTRIBUTE_ENCRYPTED = 0x4000  # Windows EFS


@dataclass
class ScanReport:
    files: int = 0
    bytes: int = 0
    unreadable: int = 0  # 다른 프로그램이 잡고 있어 못 읽은 파일
    hits: list[str] = field(default_factory=list)
    efs: set[str] = field(default_factory=set)  # hits 중 EFS로 암호화된 파일 (디스크에는 암호문)


def _file_has(path: Path, pats: Sequence[bytes], overlap: int) -> bool:
    with open(path, "rb") as f:
        tail = b""
        while True:
            block = f.read(READ_BLOCK)
            if not block:
                return False
            data = tail + block
            if any(p in data for p in pats):
                return True
            tail = data[-overlap:]


def scan(
    roots: Iterable[Path],
    pats: Sequence[bytes],
    *,
    skip: Iterable[Path] = (),
    on_file: Callable[[int, int], None] | None = None,
) -> ScanReport:
    """roots 아래 파일에서 pats 중 하나라도 보이면 hits에 경로를 넣는다 (skip 아래는 건너뜀)."""
    skips = [Path(s).resolve() for s in skip]
    overlap = max((len(p) for p in pats), default=1)
    rep = ScanReport()
    seen: set[Path] = set()
    for root in roots:
        root = Path(root).resolve()
        if not root.exists():
            continue
        for dirpath, dirs, files in os.walk(root):
            d = Path(dirpath)
            if any(d == s or s in d.parents for s in skips):
                dirs[:] = []
                continue
            for name in files:
                p = d / name
                if p in seen:
                    continue
                seen.add(p)
                try:
                    st = p.stat()
                    hit = _file_has(p, pats, overlap)
                except OSError:
                    rep.unreadable += 1
                    continue
                rep.files += 1
                rep.bytes += st.st_size
                if hit:
                    rep.hits.append(str(p))
                    # EFS: 같은 계정으로 읽으면 평문이지만 디스크에는 암호문 (그래도 남으면 안 되는 파일)
                    if getattr(st, "st_file_attributes", 0) & _FILE_ATTRIBUTE_ENCRYPTED:
                        rep.efs.add(str(p))
                if on_file:
                    on_file(rep.files, rep.bytes)
    return rep
