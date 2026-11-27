"""표기 변형(외래어 표기 흔들림) 처리: 메세지/메시지, 쥬스/주스, 캐릭터/커릭터 ….

- 규칙은 분야와 무관한 한국어 표기 규칙(자모 단위 짝)이다. 분야 용어는 넣지 않는다.
- 질의의 3음절 이상 낱말에서 한 음절만 규칙대로 바꾼 표기가 **자료에 있는 낱말**이면 변형으로 본다.
  (2음절은 '세기/새기'처럼 둘 다 다른 뜻의 낱말인 경우가 많아 제외)
- 자료 낱말 목록은 청크 글에서 한글 덩어리를 뽑고 흔한 조사를 떼어 만든다 (메모리에만 둠).
- 사전 후보 뽑기(variant_pairs)도 같은 규칙을 쓴다 → 사람이 확인해 용어 사전에 넣는다.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator

import sqlcipher3

MIN_SYLLABLES = 3
MIN_RATIO = 0.05  # 다른 표기가 질의 표기 횟수의 이 비율 이상 나와야 넣음 (오타 거르기)
_HANGUL_RUN = re.compile(r"[가-힣]{2,}")
# 낱말 끝에서 떼는 조사 (긴 것부터)
_JOSA = (
    "으로써", "으로서", "에서는", "에서도", "으로", "에서", "에게", "까지", "부터", "처럼",
    "보다", "이나", "이라", "에는", "과는", "와는", "은", "는", "이", "가", "을", "를", "의",
    "에", "와", "과", "로", "도", "만",
)  # fmt: skip

_BASE, _JUNG_N, _JONG_N = 0xAC00, 21, 28
# 중성 번호: ㅏ0 ㅐ1 ㅑ2 ㅒ3 ㅓ4 ㅔ5 ㅕ6 ㅖ7 ㅗ8 ㅘ9 ㅙ10 ㅚ11 ㅛ12 ㅜ13 ㅝ14
#            ㅞ15 ㅟ16 ㅠ17 ㅡ18 ㅢ19 ㅣ20
# 초성 번호: ㄱ0 ㄲ1 ㄴ2 ㄷ3 ㄸ4 ㄹ5 ㅁ6 ㅂ7 ㅃ8 ㅅ9 ㅆ10 ㅇ11 ㅈ12 ㅉ13 ㅊ14 ㅋ15 ㅌ16 ㅍ17 ㅎ18
_ANY = None
# (초성 조건, 중성 a, 중성 b): 초성이 조건에 맞으면 중성 a ↔ b
_VOWEL_PAIRS: tuple[tuple[frozenset[int] | None, int, int], ...] = (
    (_ANY, 1, 5),  # ㅐ ↔ ㅔ  (메세지/메새지, 레이더/래이더)
    (_ANY, 3, 7),  # ㅒ ↔ ㅖ
    (_ANY, 10, 15),  # ㅙ ↔ ㅞ  (소프트왜어/소프트웨어)
    (frozenset({9, 10}), 16, 20),  # 쉬 ↔ 시  (리프레쉬/리프레시)
    (frozenset({9, 10}), 15, 5),  # 쉐 ↔ 세
    (frozenset({9, 10}), 5, 20),  # 세 ↔ 시  (메세지/메시지)
    (frozenset({9, 10, 12, 14}), 17, 13),  # 슈·쥬·츄 ↔ 수·주·추
    (frozenset({9, 10, 12, 14}), 12, 8),  # 쇼·죠·쵸 ↔ 소·조·초
    (frozenset({12, 14}), 6, 4),  # 져·쳐 ↔ 저·처
    (frozenset({12, 14}), 2, 0),  # 쟈·챠 ↔ 자·차
    (frozenset({15}), 1, 4),  # 캐 ↔ 커  (캐릭터/커릭터)
)
_CONSONANT_PAIRS = ((9, 10),)  # ㅅ ↔ ㅆ  (서비스/써비스)


def _split(ch: str) -> tuple[int, int, int] | None:
    code = ord(ch) - _BASE
    if not 0 <= code < 11172:
        return None
    return code // (_JUNG_N * _JONG_N), (code // _JONG_N) % _JUNG_N, code % _JONG_N


def _join(cho: int, jung: int, jong: int) -> str:
    return chr(_BASE + (cho * _JUNG_N + jung) * _JONG_N + jong)


def syllable_alternatives(ch: str) -> list[str]:
    parts = _split(ch)
    if parts is None:
        return []
    cho, jung, jong = parts
    out = []
    for cond, a, b in _VOWEL_PAIRS:
        if cond is not None and cho not in cond:
            continue
        if jung == a:
            out.append(_join(cho, b, jong))
        elif jung == b:
            out.append(_join(cho, a, jong))
    for a, b in _CONSONANT_PAIRS:
        if cho == a:
            out.append(_join(b, jung, jong))
        elif cho == b:
            out.append(_join(a, jung, jong))
    return out


def spellings(word: str) -> Iterator[str]:
    """한 음절만 바꾼 표기들 (원래 낱말 제외)."""
    for i, ch in enumerate(word):
        for alt in syllable_alternatives(ch):
            yield word[:i] + alt + word[i + 1 :]


def words_in(text: str) -> Iterator[str]:
    """한글 덩어리와, 조사를 뗀 형태."""
    for run in _HANGUL_RUN.findall(text):
        yield run
        for j in _JOSA:
            if run.endswith(j) and len(run) - len(j) >= 2:
                yield run[: -len(j)]
                break


def corpus_words(conn: sqlcipher3.Connection) -> Counter[str]:
    """자료(살아 있는 문서의 청크)에 나오는 낱말과 횟수."""
    counts: Counter[str] = Counter()
    for (text,) in conn.execute(
        "SELECT c.text FROM chunks c WHERE c.sha256 IN "
        "(SELECT sha256 FROM files WHERE status='done')"
    ):
        counts.update(words_in(text))
    return counts


def query_variants(query: str, vocab: Counter[str]) -> list[tuple[str, str]]:
    """질의 낱말 → 자료에 있는 다른 표기 [(질의 표기, 자료 표기)].

    질의 표기가 자료에서 흔하고 다른 표기는 드물면(MIN_RATIO 미만) 오타일 가능성이 커서 넣지 않는다
    (예: 흔한 표기 264회 ↔ 오타 2회)."""
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for w in dict.fromkeys(words_in(query)):
        if len(w) < MIN_SYLLABLES:
            continue
        n = vocab.get(w, 0)
        for v in spellings(w):
            m = vocab.get(v, 0)
            if m and m >= n * MIN_RATIO and v not in seen:
                seen.add(v)
                out.append((w, v))
    return out


def variant_pairs(vocab: Counter[str], min_count: int = 2) -> list[tuple[str, int, str, int]]:
    """자료 안에서 규칙으로 짝이 되는 낱말 [(a, a 횟수, b, b 횟수)] — 사전 후보 (많이 나온 순)."""
    pairs: dict[tuple[str, str], tuple[str, int, str, int]] = {}
    for w, n in vocab.items():
        if len(w) < MIN_SYLLABLES or n < min_count:
            continue
        for v in spellings(w):
            m = vocab.get(v, 0)
            if m >= min_count:
                key = (min(w, v), max(w, v))
                pairs.setdefault(key, (w, n, v, m) if n >= m else (v, m, w, n))
    return sorted(pairs.values(), key=lambda p: -(p[1] + p[3]))
