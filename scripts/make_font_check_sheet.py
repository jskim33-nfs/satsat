"""PRD 완료 기준 2 — 구형 HWP·PPT 글꼴 깨짐 육안 점검표 (엑셀).

  .venv\\Scripts\\python scripts\\make_font_check_sheet.py [--hwp 10] [--ppt 10] [--out 경로]

- 구형 .hwp·.ppt에서 표본을 고른다: 폴더를 돌아가며(한 폴더에 몰리지 않게), 3쪽 이상, 고정된 순서
  (다시 만들어도 같은 표본).
- 칸: 파일·원본 경로·원본/변환 쪽 수·변환 방식·원본 보기 링크(웹 서버)·깨짐(선택)·깨진 쪽·메모.
- 맨 위에 깨짐 비율과 판정(10% 이하 통과)이 수식으로 계산된다.
- 기본 저장 위치: 팩의 eval 폴더 '글꼴점검표.xlsx' (*.xlsx는 git 제외 — 실제 파일 경로가 들어감).
- Excel 자동화로 만든다 (새 의존성 없음).
"""

from __future__ import annotations

import argparse
import os
import random
import sys
from collections import defaultdict
from pathlib import Path, PureWindowsPath

import win32com.client

from satsat.cli import open_storage
from satsat.config import load_settings
from satsat.domain import load_pack

SEED = 20261127
HEADERS = ["번호", "형식", "파일", "원본 경로", "원본 쪽", "변환 쪽", "변환 방식", "원본 보기",
           "깨짐", "깨진 쪽", "메모"]  # fmt: skip
CHOICES = "깨짐 없음,깨짐 있음"
ENGINES = {"hancom": "한글 자동화", "powerpoint": "PowerPoint 자동화", "libreoffice": "LibreOffice"}


def pick(rows: list[tuple], n: int, rng: random.Random) -> list[tuple]:
    """폴더를 돌아가며 n개 (rows: sha, rel_path, root, pages, native, engine)."""
    by_dir: dict[str, list[tuple]] = defaultdict(list)
    for r in rows:
        by_dir[str(PureWindowsPath(r[1]).parent)].append(r)
    dirs = sorted(by_dir)
    rng.shuffle(dirs)
    for d in dirs:
        rng.shuffle(by_dir[d])
    out: list[tuple] = []
    names: set[str] = set()  # 같은 이름 파일(다른 판·사본)은 한 번만
    while len(out) < n and any(by_dir[d] for d in dirs):
        for d in dirs:
            while by_dir[d] and len(out) < n:
                r = by_dir[d].pop()
                name = PureWindowsPath(r[1]).name.lower()
                if name not in names:
                    names.add(name)
                    out.append(r)
                    break
    return out


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="구형 HWP·PPT 글꼴 점검표")
    ap.add_argument("--hwp", type=int, default=10)
    ap.add_argument("--ppt", type=int, default=10)
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--out", type=Path)
    args = ap.parse_args(argv)

    settings = load_settings(dict(os.environ))
    pack = load_pack(settings.domains_dir, settings.domain_pack)
    out = (args.out or pack.root / "eval" / "글꼴점검표.xlsx").resolve()
    if out.exists():
        sys.exit(f"이미 있습니다 (덮어쓰지 않음): {out}")
    conn = open_storage(settings).connect()
    rng = random.Random(SEED)
    chosen: list[tuple[str, tuple]] = []
    for fmt, n in (("hwp", args.hwp), ("ppt", args.ppt)):
        rows = conn.execute(
            "SELECT f.sha256, MIN(f.rel_path), MIN(f.source_root), r.page_count, r.native_pages, "
            "r.engine FROM files f JOIN renditions r ON r.sha256 = f.sha256 "
            "WHERE f.status='done' AND f.format=? AND r.page_count >= 3 "
            "GROUP BY f.sha256 ORDER BY f.sha256",
            (fmt,),
        ).fetchall()
        chosen += [(fmt, r) for r in pick(rows, n, rng)]
    conn.close()

    table = [HEADERS]
    links = []
    for i, (fmt, (sha, rel, root, pages, native, engine)) in enumerate(chosen, 1):
        path = str(PureWindowsPath(root) / PureWindowsPath(rel))
        table.append([i, fmt.upper(), PureWindowsPath(rel).name, path,
                      native if native is not None else "확인 못 함", pages,
                      ENGINES.get(engine, engine), "보기", "", "", ""])  # fmt: skip
        links.append(f"{args.base_url}/view?doc={sha}&page=1")
    first = 4  # 1~2행: 판정 요약, 3행: 머리글
    last = first + len(chosen) - 1
    guide = [
        "PRD 완료 기준 2: 구형 .hwp·.ppt를 렌더링했을 때 쪽 수가 원본과 같고, 글꼴 깨짐이 육안 점검에서 10% 이하.",
        "1. '원본 경로'의 파일을 한글/PowerPoint에서 연다.",
        "2. '보기'를 눌러 샅샅 원본 보기 화면(쪽 이미지)을 연다 — 웹 서버가 켜져 있고 로그인돼 있어야 한다.",
        "3. 두 화면을 나란히 놓고 2~3쪽 이상 비교한다 (특히 제목·표·한자·특수문자·도형 안 글자).",
        "4. '깨짐' 칸에서 고른다. 깨짐 있음: 글자가 □·이상한 기호로 나옴, 한자·특수문자 빠짐, 글꼴이 바뀌어 줄이 밀리거나 겹침.",
        "   쪽 수가 다른 문서도 '깨짐 있음'으로 보고 메모에 적는다. 깨진 쪽 번호는 '깨진 쪽' 칸에.",
        "5. 맨 위의 판정이 자동으로 계산된다 (깨짐 있음 비율 10% 이하 = 통과).",
        "표본은 폴더를 돌아가며 3쪽 이상 문서에서 고정된 순서로 골랐다 (scripts/make_font_check_sheet.py).",
    ]
    xl = win32com.client.DispatchEx("Excel.Application")
    xl.Visible = False
    xl.DisplayAlerts = False
    try:
        wb = xl.Workbooks.Add()
        ws = wb.Worksheets(1)
        ws.Name = "점검표"
        ws.Cells(1, 1).Value = "판정"
        ws.Cells(1, 2).Formula = (
            f'=IF(COUNTA(I{first}:I{last})<ROWS(I{first}:I{last}),"점검 중 ("&COUNTA(I{first}:I{last})'
            f'&"/"&ROWS(I{first}:I{last})&")",IF(COUNTIF(I{first}:I{last},"깨짐 있음")'
            f'/ROWS(I{first}:I{last})<=0.1,"통과","미달"))'
        )
        ws.Cells(2, 1).Value = "깨짐 비율"
        ws.Cells(2, 2).Formula = f'=COUNTIF(I{first}:I{last},"깨짐 있음")/ROWS(I{first}:I{last})'
        ws.Cells(2, 2).NumberFormat = "0%"
        ws.Range("A1:A2").Font.Bold = True
        ws.Range("B1").Font.Bold = True
        ws.Range(ws.Cells(3, 1), ws.Cells(last, len(HEADERS))).Value = table
        head = ws.Range(ws.Cells(3, 1), ws.Cells(3, len(HEADERS)))
        head.Font.Bold = True
        head.Font.Color = 0xFFFFFF
        head.Interior.Color = 0x8A4C1E  # BGR (#1E4C8A)
        for i, url in enumerate(links):
            ws.Hyperlinks.Add(Anchor=ws.Cells(first + i, 8), Address=url, TextToDisplay="보기")
        pick_col = ws.Range(ws.Cells(first, 9), ws.Cells(last, 9))
        pick_col.Interior.Color = 0xC2F6FF  # BGR (#FFF6C2)
        pick_col.Validation.Add(Type=3, AlertStyle=1, Operator=1, Formula1=CHOICES)
        for col, width in enumerate((5, 6, 40, 60, 8, 8, 16, 8, 12, 10, 30), 1):
            ws.Columns(col).ColumnWidth = width
        ws.Range(ws.Cells(first, 4), ws.Cells(last, 4)).Font.Name = "Consolas"
        ws.Activate()
        xl.ActiveWindow.SplitRow = 3
        xl.ActiveWindow.FreezePanes = True
        gs = wb.Worksheets.Add(After=ws)
        gs.Name = "안내"
        gs.Range(gs.Cells(1, 1), gs.Cells(len(guide), 1)).Value = [[g] for g in guide]
        gs.Columns(1).ColumnWidth = 120
        ws.Activate()
        wb.SaveAs(str(out), 51)
        wb.Close(SaveChanges=False)
        del head, pick_col, ws, gs, wb
    finally:
        xl.Quit()
        del xl
    print(
        f"HWP {sum(f == 'hwp' for f, _ in chosen)}건 · PPT {sum(f == 'ppt' for f, _ in chosen)}건 → {out}"
    )


if __name__ == "__main__":
    main()
