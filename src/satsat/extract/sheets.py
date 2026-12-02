"""엑셀 시트 → 행 단위 검색 청크 (PRD 4.1 [P1]: 시트·표 영역 단위, 행마다 머리글).

인쇄 PDF만으로는 열이 쪽마다 갈리고(이름은 1쪽, 값은 2쪽), 쪽마다 반복되는 머리글 행이
머리말로 지워져 행 하나를 묻는 질의가 묻힌다 → 변환 때 받은 셀 값(sidecar "sheets")으로
"시트 > 표 제목" 아래 "머리글: 값 · 머리글: 값" 형태의 청크를 따로 만든다.
숫자만 있는 표(월별 통계 등)는 행 조각이 질의와 이어지지 않아 시트마다 표 요약 조각을 하나 더 둔다.
쪽 번호는 가로 쪽 나눔으로 계산한 그 행이 인쇄되는 쪽 (근거 = 문서 + 쪽 번호 유지).
표가 넓어 열이 옆 쪽으로 넘어가면 그 행 값이 가장 많이 찍힌 쪽 (이름만 있는 쪽을 열지 않게).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

from satsat.extract.structure import PATH_SEP, Chunk

CHUNK_TYPE = "sheet_row"
SUMMARY_TYPE = "sheet_table"  # 시트마다 한 개: 파일 이름·시트·열 이름·행 이름 (무슨 표인지)
ROWS_PER_CHUNK = 1  # 한 행 = 한 청크 (여러 행을 묶으면 행 하나를 묻는 질의가 희석됨, 실측)
MAX_CHUNK_CHARS = 500
HEADER_SCAN = 10  # 머리글을 찾을 앞쪽 행 수
_NUM = re.compile(r"^[\d\s.,%:+\-/()℃]+$")


def _filled(row: Sequence[str]) -> list[int]:
    return [i for i, v in enumerate(row) if v]


def find_header(rows: Sequence[Sequence[str]]) -> int | None:
    """머리글 행: 앞쪽에서 값이 2칸 이상이고 대부분 숫자가 아닌 첫 행."""
    for i, row in enumerate(rows[:HEADER_SCAN]):
        cells = [row[j] for j in _filled(row)]
        if len(cells) >= 2 and sum(not _NUM.match(c) for c in cells) >= max(2, len(cells) * 0.7):
            return i
    return None


def _page_of(sheet: dict, row_index: int) -> int:
    absolute = int(sheet.get("first_row", 1)) + row_index
    within = sum(1 for b in sheet.get("breaks", []) if b <= absolute)
    return int(sheet.get("start_page", 1)) + min(within, max(int(sheet.get("pages", 1)) - 1, 0))


def _column_pages(sheet: dict, base: int) -> list[int]:
    """열이 옆 쪽으로 넘어갈 때 같은 행이 찍힐 수 있는 쪽들. 인쇄 순서(아래 먼저·옆 먼저)를
    모르므로 둘 다 후보로. 쪽 수가 가로 묶음 수 이하면 열 나눔이 없다."""
    start, pages = int(sheet.get("start_page", 1)), int(sheet.get("pages", 1))
    n_rows = len(sheet.get("breaks", [])) + 1
    if pages <= n_rows:
        return [base]
    r, n_cols = base - start, -(-pages // n_rows)
    cand = {start + c * n_rows + r for c in range(n_cols)}
    cand |= {start + r * n_cols + c for c in range(n_cols)}
    return sorted(p for p in cand if start <= p < start + pages)


def _best_page(
    sheet: dict, base: int, values: Sequence[str], page_tokens: Mapping[int, set[str]]
) -> int:
    cands = _column_pages(sheet, base)
    if len(cands) == 1 or not page_tokens:
        return base
    toks = {t for v in values for t in v.split()}
    # 값이 가장 많이 찍힌 쪽, 같으면 원래 계산한 쪽
    return max(cands, key=lambda p: (len(toks & page_tokens.get(p, set())), p == base))


def _row_lines(
    sheet: dict, page_tokens: Mapping[int, set[str]] | None = None
) -> tuple[str, list[tuple[int, str]]]:
    """(제목 경로, [(쪽, "머리글: 값 · …")]) — 머리글을 못 찾으면 빈 목록."""
    rows: list[list[str]] = sheet.get("rows") or []
    h = find_header(rows)
    if h is None:
        return "", []
    header = rows[h]
    cols = _filled(header)
    title = next((r[_filled(r)[0]] for r in rows[:h] if len(_filled(r)) == 1), "")
    path = PATH_SEP.join(p for p in (str(sheet.get("name", "")), title) if p)
    lines = []
    for i in range(h + 1, len(rows)):
        row = rows[i]
        pairs = [f"{header[j]}: {row[j]}" for j in cols if j < len(row) and row[j]]
        extra = [row[j] for j in _filled(row) if j not in cols]  # 머리글 없는 칸 값
        if pairs or extra:
            values = [row[j] for j in _filled(row)]
            page = _best_page(sheet, _page_of(sheet, i), values, page_tokens or {})
            lines.append((page, " · ".join(pairs + extra)[:MAX_CHUNK_CHARS]))
    return path, lines


def _summary(sheet: dict, title: str) -> str | None:
    """표 요약 조각: 숫자만 가득한 표(월별 통계 등)도 '무슨 표인지'로 찾게.
    '파일 이름 · 시트 / 열: 머리글들 / 행: 첫 칸 값들'. 머리글이 없으면 만들지 않는다."""
    rows: list[list[str]] = sheet.get("rows") or []
    h = find_header(rows)
    if h is None:
        return None
    header = [rows[h][j] for j in _filled(rows[h])]
    first = _filled(rows[h])[0]
    labels = [
        r[first] for r in rows[h + 1 :] if first < len(r) and r[first] and not _NUM.match(r[first])
    ]
    head = " · ".join(p for p in (title, f"시트 {sheet.get('name', '')}") if p)
    parts = [f"{head} 표", f"열: {', '.join(header)}"]
    if labels:
        parts.append(f"행 {len(labels)}개: {', '.join(labels)}")
    return "\n".join(parts)[:MAX_CHUNK_CHARS]


def sheet_chunks(
    sheets: Sequence[dict],
    start_seq: int = 0,
    title: str = "",
    page_texts: Mapping[int, str] | None = None,
) -> list[Chunk]:
    """page_texts: 인쇄 PDF의 쪽 글 (쪽 번호 → 글). 주면 열이 넘어간 표의 행을 값이 있는 쪽에."""
    page_tokens = {p: set(t.split()) for p, t in (page_texts or {}).items()}
    out: list[Chunk] = []
    for sheet in sheets:
        summary = _summary(sheet, title)
        if summary:
            out.append(
                Chunk(
                    int(sheet.get("start_page", 1)),
                    start_seq + len(out),
                    PATH_SEP.join(p for p in (str(sheet.get("name", "")),) if p),
                    summary,
                    SUMMARY_TYPE,
                )
            )
        path, lines = _row_lines(sheet, page_tokens)
        groups: list[tuple[int, list[str]]] = []
        for page, line in lines:
            last = groups[-1] if groups else None
            if (last is None or last[0] != page or len(last[1]) >= ROWS_PER_CHUNK
                    or sum(len(x) + 1 for x in last[1]) + len(line) > MAX_CHUNK_CHARS):  # fmt: skip
                groups.append((page, [line]))
            else:
                last[1].append(line)
        for page, buf in groups:
            out.append(Chunk(page, start_seq + len(out), path, "\n".join(buf), CHUNK_TYPE))
    return out
