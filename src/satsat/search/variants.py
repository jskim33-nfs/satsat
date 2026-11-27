"""표기 변형(외래어 표기 흔들림) 처리: 리프레쉬/리프레시, 쥬스/주스, 캐릭터/커릭터 ….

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
    "으로써", "으로서", "에서는", "에서도", "로써", "로서", "으로", "에서", "에게", "까지", "부터",
    "처럼",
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
    (_ANY, 1, 5),  # ㅐ ↔ ㅔ  (레이더/래이더)
    (_ANY, 3, 7),  # ㅒ ↔ ㅖ
    (_ANY, 10, 15),  # ㅙ ↔ ㅞ  (소프트왜어/소프트웨어)
    (frozenset({9, 10}), 16, 20),  # 쉬 ↔ 시  (리프레쉬/리프레시)
    (frozenset({9, 10}), 15, 5),  # 쉐 ↔ 세
    # 세 ↔ 시는 넣지 않음: 세트/시트, 세가지/시가지처럼 다른 낱말이 많다 (메세지 등은 사전으로)
    (frozenset({9, 10, 12, 14}), 17, 13),  # 슈·쥬·츄 ↔ 수·주·추
    (frozenset({9, 10, 12, 14}), 12, 8),  # 쇼·죠·쵸 ↔ 소·조·초
    (frozenset({12, 14}), 6, 4),  # 져·쳐 ↔ 저·처
    (frozenset({12, 14}), 2, 0),  # 쟈·챠 ↔ 자·차
    (frozenset({15}), 1, 4),  # 캐 ↔ 커  (캐릭터/커릭터)
)
_CONSONANT_PAIRS = ((9, 10),)  # ㅅ ↔ ㅆ  (서비스/써비스)
# ㅐ/ㅔ 규칙에서 빼는 음절(받침 없을 때): 한자어에서 뜻이 갈린다 (강제/강재, 게시/개시, 새로/세로)
_AE_E_EXCLUDED = frozenset("재제개게새세")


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
        if (a, b) == (1, 5) and jong == 0 and ch in _AE_E_EXCLUDED:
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


def _stem(run: str) -> str | None:
    for j in _JOSA:
        if run.endswith(j) and len(run) - len(j) >= 2:
            return run[: -len(j)]
    return None


def words_in(text: str) -> Iterator[str]:
    """한글 덩어리와, 조사를 뗀 형태 (자료 낱말 목록용 — 두 형태 다 센다)."""
    for run in _HANGUL_RUN.findall(text):
        yield run
        stem = _stem(run)
        if stem:
            yield stem


def base_words(text: str) -> Iterator[str]:
    """변형을 찾을 낱말: 조사가 붙었으면 뗀 형태만 (음절 수도 이것으로 센다 — '시트의'는 2음절)."""
    for run in _HANGUL_RUN.findall(text):
        yield _stem(run) or run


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
    for w in dict.fromkeys(base_words(query)):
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
        if len(w) < MIN_SYLLABLES or n < min_count or _stem(w) or w.endswith(("로서", "로써")):
            continue  # 조사가 붙은 형태는 뗀 형태로 이미 셈 (로서/로써는 표기가 아니라 문법)
        for v in spellings(w):
            m = vocab.get(v, 0)
            if m >= min_count:
                key = (min(w, v), max(w, v))
                pairs.setdefault(key, (w, n, v, m) if n >= m else (v, m, w, n))
    return sorted(pairs.values(), key=lambda p: -(p[1] + p[3]))
