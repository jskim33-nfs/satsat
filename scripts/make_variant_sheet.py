"""표기 변형 사전 후보 → 엑셀 검토 양식 (사용자가 '같은 말' 여부를 고른다).

  .venv\\Scripts\\python scripts\\make_variant_sheet.py [--out 경로] [--min-count 2]

- 자료 안에서 표기 규칙으로 짝이 되는 낱말과 횟수만 담는다 (문장·문서 내용 없음).
- 기본 저장 위치: 팩의 glossary 폴더 '표기변형_후보.xlsx' (*.xlsx는 git 제외).
- 검토가 끝나면 같은 말로 고른 짝을 용어 사전에 반영한다.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import win32com.client

from satsat.cli import open_storage
from satsat.config import load_settings
from satsat.domain import load_pack
from satsat.domain.models import normalize_surface
from satsat.search.variants import corpus_words, variant_pairs

HEADERS = [
    "번호",
    "표기 A",
    "A 횟수",
    "표기 B",
    "B 횟수",
    "판단",
    "대표 표기",
    "메모",
    "사전에 있는 표기",
]
CHOICES = "같은 말,다른 말,모름"


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="표기 변형 후보 검토 양식")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--min-count", type=int, default=2)
    args = ap.parse_args(argv)

    settings = load_settings(dict(os.environ))
    pack = load_pack(settings.domains_dir, settings.domain_pack)
    canon: dict[str, str] = {}
    for t in pack.glossary.terms:
        for s in t.surfaces():
            canon[normalize_surface(s)] = t.canonical
    conn = open_storage(settings).connect()
    pairs = variant_pairs(corpus_words(conn), min_count=args.min_count)
    conn.close()

    rows = []
    for a, n, b, m in pairs:
        ca, cb = canon.get(normalize_surface(a)), canon.get(normalize_surface(b))
        if ca and ca == cb:
            continue  # 이미 사전에서 같은 용어
        known = ", ".join(f"{w}→{c}" for w, c in ((a, ca), (b, cb)) if c)
        rows.append((a, n, b, m, known))

    out = (args.out or pack.root / "glossary" / "표기변형_후보.xlsx").resolve()
    if out.exists():
        sys.exit(f"이미 있습니다 (덮어쓰지 않음): {out}")
    table = [HEADERS] + [
        [i, a, n, b, m, "", a if n >= m else b, "", known]
        for i, (a, n, b, m, known) in enumerate(rows, 1)
    ]
    guide = [
        "자료 안에서 표기 규칙(ㅐ/ㅔ, 쉬/시, 세/시, 캐/커, ㅅ/ㅆ 등)으로 짝이 되는 낱말입니다.",
        "판단(노란 칸): 같은 말 / 다른 말 / 모름 중 선택.",
        "같은 말이면 '대표 표기'에 사전에 올릴 표기를 적어 주세요 (기본: 더 많이 나온 쪽).",
        "횟수는 자료 전체(청크 글)에서 그 표기가 나온 횟수입니다. 조사를 뗀 형태도 따로 셉니다.",
        "검색은 이미 이런 짝을 자동으로 함께 찾습니다(D-27). 사전에 넣으면 더 확실해지고,",
        "'다른 말'로 고른 짝은 자동 처리에서 빼도록 반영합니다.",
    ]
    last = len(table)
    xl = win32com.client.DispatchEx("Excel.Application")
    xl.Visible = False
    xl.DisplayAlerts = False
    try:
        wb = xl.Workbooks.Add()
        ws = wb.Worksheets(1)
        ws.Name = "후보"
        ws.Range(ws.Cells(1, 1), ws.Cells(last, len(HEADERS))).Value = table
        head = ws.Range(ws.Cells(1, 1), ws.Cells(1, len(HEADERS)))
        head.Font.Bold = True
        head.Font.Color = 0xFFFFFF
        head.Interior.Color = 0x8A4C1E  # BGR (#1E4C8A)
        if last > 1:
            pick = ws.Range(ws.Cells(2, 6), ws.Cells(last, 6))
            pick.Interior.Color = 0xC2F6FF  # BGR (#FFF6C2)
            pick.Validation.Add(Type=3, AlertStyle=1, Operator=1, Formula1=CHOICES)
        for col, width in enumerate((6, 18, 8, 18, 8, 10, 18, 30, 24), 1):
            ws.Columns(col).ColumnWidth = width
        ws.Activate()
        xl.ActiveWindow.SplitRow = 1
        xl.ActiveWindow.FreezePanes = True
        gs = wb.Worksheets.Add(After=ws)
        gs.Name = "안내"
        gs.Range(gs.Cells(1, 1), gs.Cells(len(guide), 1)).Value = [[g] for g in guide]
        gs.Columns(1).ColumnWidth = 100
        ws.Activate()
        wb.SaveAs(str(out), 51)  # xlOpenXMLWorkbook
        wb.Close(SaveChanges=False)
        del head, ws, gs, wb
    finally:
        xl.Quit()
        del xl
    print(f"{len(rows)}쌍 → {out}")


if __name__ == "__main__":
    main()
