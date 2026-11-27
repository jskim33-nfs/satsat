"""합성 문서 파일 만들기: 한글(HTML → HWP/HWPX/PDF), Excel, PowerPoint 자동화, 스캔·휴대폰 촬영 효과.

입력은 생성기가 만든 사양(dict)과 본문 글. 모두 가상 자료이며 [합성 문서] 표시를 단다.
Office·한글 자동화는 이 PC에 이미 쓰는 것(샅샅 변환기와 같은 방식, 새 의존성 없음).
"""

from __future__ import annotations

import html
import random
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONT = r"C:\Windows\Fonts\malgun.ttf"

# ───────── HTML (한글이 열어 HWP로 저장) ─────────

CSS = (
    "body{font-family:'맑은 고딕';font-size:11pt;}"
    "p{margin:2pt 0;text-align:left;}"
    ".t{font-size:17pt;font-weight:bold;text-align:center;margin:8pt 0 10pt 0;}"
    ".h{font-weight:bold;margin-top:8pt;}"
    ".meta{text-align:right;font-size:10pt;}"
    "table{border-collapse:collapse;width:100%;}"
    "td,th{border:1px solid #000;padding:3pt;font-size:10pt;}"
    "th{background:#e8e8e8;}"
    ".cap{text-align:center;font-size:10pt;}"
    ".mark{font-size:8pt;color:#888;text-align:center;}"
)


def _table_html(t: dict) -> str:
    rows = ["<table>"]
    for hr in t.get("header_rows", [t.get("header", [])]):
        rows.append("<tr>" + "".join(f"<th>{html.escape(str(c))}</th>" for c in hr) + "</tr>")
    for r in t["rows"]:
        rows.append("<tr>" + "".join(f"<td>{html.escape(str(c))}</td>" for c in r) + "</tr>")
    rows.append("</table>")
    if t.get("caption"):
        rows.append(f'<p class="cap">{html.escape(t["caption"])}</p>')
    return "".join(rows)


def doc_html(spec: dict, sections: list[tuple[str, list[str]]], img_dir: Path) -> str:
    """사양 + 절별 본문 → HTML. 표·사진은 사양의 after(절 제목) 뒤에 넣는다."""
    # 한글은 meta charset을 무시하고 시스템 코드 페이지(CP949)로 읽는다 → 파일도 CP949로 쓴다 (make_slice)
    out = [
        '<html><head><meta http-equiv="Content-Type" content="text/html; charset=euc-kr">'
        f"<style>{CSS}</style></head><body>"
    ]
    out.append('<p class="mark">[합성 문서] 가상 기관·인물·지명 — 실제와 무관</p>')
    if spec.get("doc_no"):
        out.append(f'<p class="meta">{html.escape(spec["doc_no"])}</p>')
    out.append(f'<p class="t">{html.escape(spec["title"])}</p>')
    out.append(f'<p class="meta">{html.escape(spec.get("byline", ""))}</p>')
    tables = spec.get("tables", [])
    images = spec.get("images", [])
    for heading, lines in sections:
        out.append(f'<p class="h">□ {html.escape(heading)}</p>')
        for ln in lines:
            sub = ln.startswith((" ", "-", "※"))  # 세부 항목은 들여 쓴다
            style = ' style="margin-left:18pt"' if sub else ""
            out.append(f"<p{style}>{html.escape(ln.strip())}</p>")
        for t in tables:
            if t.get("after") == heading:
                out.append(_table_html(t))
        for im in images:
            if im.get("after") == heading:
                src = (img_dir / f"{im['scene_id']}.jpg").as_uri()
                out.append(f'<p class="cap"><img src="{src}" width="{im.get("width", 420)}"></p>')
                out.append(f'<p class="cap">{html.escape(im.get("caption", ""))}</p>')
    out.append("</body></html>")
    return "".join(out)


class Hangul:
    """한글 자동화 하나로 여러 문서를 연다·저장한다 (실행 비용 절약)."""

    def __enter__(self) -> Hangul:
        import win32com.client as win32

        self.hwp = win32.gencache.EnsureDispatch("HWPFrame.HwpObject")
        self.hwp.RegisterModule("FilePathCheckDLL", "FilePathCheckerModuleExample")
        self.hwp.XHwpWindows.Item(0).Visible = False
        return self

    def html_to(self, html_path: Path, outs: dict[str, Path]) -> None:
        """outs: {"HWP": 경로, "HWPX": 경로, "PDF": 경로} 중 필요한 것."""
        if not self.hwp.Open(str(html_path), "HTML", "forceopen:true"):
            raise RuntimeError("한글에서 HTML 열기 실패")
        for fmt, path in outs.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            self.hwp.SaveAs(str(path), fmt, "")
        self.hwp.Clear(1)

    def __exit__(self, *exc: object) -> None:
        try:
            self.hwp.Quit()
        finally:
            del self.hwp


# ───────── Excel ─────────


def write_xlsx(path: Path, sheets: list[dict]) -> None:
    """sheets: [{"name", "title", "header_rows": [[...], [...]], "merges": ["A2:A3", ...],
    "rows": [[...]], "total_row": [...] | None, "col_widths": [..]}]"""
    import win32com.client as win32

    path.parent.mkdir(parents=True, exist_ok=True)
    xl = win32.DispatchEx("Excel.Application")
    xl.Visible = False
    xl.DisplayAlerts = False
    try:
        wb = xl.Workbooks.Add()
        while wb.Worksheets.Count > 1:
            wb.Worksheets(wb.Worksheets.Count).Delete()
        # Add(After=…) 이름 인자는 pywin32에서 무시되어 시트가 거꾸로 쌓인다 → 뒤에서부터 만들고
        # 인자 없는 Add()(맨 앞에 삽입)로 쌓으면 원래 순서가 된다
        for i, sh in enumerate(reversed(sheets)):
            ws = wb.Worksheets(1) if i == 0 else wb.Worksheets.Add()
            ws.Name = sh["name"][:31]
            r = 1
            ws.Cells(r, 1).Value = f"[합성 문서] {sh.get('title', '')}"
            ws.Cells(r, 1).Font.Bold = True
            r = 2
            ncol = max(len(x) for x in [*sh["header_rows"], *sh["rows"]])
            data = [list(x) + [""] * (ncol - len(x)) for x in sh["header_rows"] + sh["rows"]]
            if sh.get("total_row"):
                data.append(list(sh["total_row"]) + [""] * (ncol - len(sh["total_row"])))
            ws.Range(ws.Cells(r, 1), ws.Cells(r + len(data) - 1, ncol)).Value = data
            hdr = ws.Range(ws.Cells(r, 1), ws.Cells(r + len(sh["header_rows"]) - 1, ncol))
            hdr.Font.Bold = True
            hdr.Interior.Color = 0xE8E8E8
            for m in sh.get("merges", []):
                ws.Range(m).Merge()
                ws.Range(m).HorizontalAlignment = -4108  # 가운데
            ws.Range(ws.Cells(r, 1), ws.Cells(r + len(data) - 1, ncol)).Borders.LineStyle = 1
            if sh.get("total_row"):
                ws.Rows(r + len(data) - 1).Font.Bold = True
            # 제목 행(1행)은 빼고 맞춘다 — 넣으면 첫 열이 제목 길이만큼 넓어져 표가 두 쪽으로 갈라진다
            ws.Range(ws.Cells(r, 1), ws.Cells(r + len(data) - 1, ncol)).Columns.AutoFit()
            del hdr, ws
        wb.Worksheets(1).Activate()
        wb.SaveAs(str(path), 51 if path.suffix.lower() == ".xlsx" else 56)
        wb.Close(SaveChanges=False)
        del wb
    finally:
        xl.Quit()
        del xl


# ───────── PowerPoint ─────────


def _rgb(hex_: str) -> int:
    r, g, b = (int(hex_[i : i + 2], 16) for i in (0, 2, 4))
    return r + g * 256 + b * 65536  # COM 색은 BGR 순서 정수


NAVY, SKY, PALE, GRAY, ORANGE = "1F3864", "2E75B6", "DEEBF7", "595959", "C55A11"
ROMAN = "ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ"


def _box(sl, x, y, w, h, fill: str | None = None, line: str | None = None):  # noqa: ANN001, ANN202
    s = sl.Shapes.AddShape(1, x, y, w, h)  # 1 = 사각형
    if fill:
        s.Fill.ForeColor.RGB = _rgb(fill)
    else:
        s.Fill.Visible = False
    if line:
        s.Line.ForeColor.RGB = _rgb(line)
        s.Line.Weight = 1
    else:
        s.Line.Visible = False
    return s


def _text(sl, x, y, w, h, text: str, size: float, color: str = "000000", bold: bool = False,  # noqa: ANN001, ANN202
          align: int = 1):  # fmt: skip
    tb = sl.Shapes.AddTextbox(1, x, y, w, h)
    tr = tb.TextFrame.TextRange
    tr.Text = text
    tr.Font.Name, tr.Font.Size, tr.Font.Bold = "맑은 고딕", size, bold
    tr.Font.Color.RGB = _rgb(color)
    tr.ParagraphFormat.Alignment = align
    tb.TextFrame.WordWrap = True
    return tb


def write_pptx(path: Path, slides: list[dict], img_dir: Path, meta: dict | None = None) -> None:
    """정부 회의자료풍 슬라이드. meta: {title, date, dept} → 표지·목차를 붙인다.

    slides: [{"title", "key": 핵심 메시지, "bullets": [...('-'로 시작하면 세부)],
              "stats": [(이름, 값)], "image": scene_id, "table": {header, rows}}]
    """
    import win32com.client as win32

    path.parent.mkdir(parents=True, exist_ok=True)
    pp = win32.DispatchEx("PowerPoint.Application")
    W, H = 960, 540  # noqa: N806
    try:
        pres = pp.Presentations.Add(WithWindow=False)
        pres.PageSetup.SlideWidth, pres.PageSetup.SlideHeight = W, H
        n = 0
        if meta:  # 표지
            n += 1
            sl = pres.Slides.Add(n, 12)  # 12 = 빈 슬라이드
            _box(sl, 0, 0, W, H, fill=NAVY)
            _box(sl, 60, 250, 840, 3, fill="FFFFFF")
            _text(sl, 60, 150, 840, 90, meta["title"], 34, "FFFFFF", bold=True)
            _text(sl, 60, 270, 840, 30, meta.get("sub", ""), 18, "DEEBF7")
            _text(sl, 60, 420, 840, 60, f"{meta['date']}\n{meta['dept']}", 16, "FFFFFF")
            n += 1  # 목차
            sl = pres.Slides.Add(n, 12)
            _box(sl, 0, 0, W, 64, fill=NAVY)
            _text(sl, 30, 14, 600, 40, "목  차", 24, "FFFFFF", bold=True)
            for i, s in enumerate(slides):
                y = 100 + i * 48
                _box(sl, 120, y, 44, 36, fill=SKY)
                _text(sl, 120, y + 4, 44, 30, ROMAN[i], 16, "FFFFFF", bold=True, align=2)
                _text(sl, 180, y + 4, 600, 30, s["title"], 18, "000000")
                _box(sl, 180, y + 38, 600, 1, fill="BFBFBF")
        for i, s in enumerate(slides):
            n += 1
            sl = pres.Slides.Add(n, 12)
            _box(sl, 0, 0, W, 64, fill=NAVY)
            _box(sl, 0, 64, W, 4, fill=SKY)
            _text(sl, 24, 14, 60, 40, ROMAN[i] + ".", 24, "FFFFFF", bold=True)
            _text(sl, 80, 14, 840, 40, s["title"], 24, "FFFFFF", bold=True)
            y = 84
            if s.get("key"):  # 핵심 메시지
                _box(sl, 30, y, W - 60, 44, fill=PALE, line=SKY)
                _text(sl, 44, y + 8, W - 90, 30, s["key"], 15, NAVY, bold=True)
                y += 58
            if s.get("stats"):  # 숫자 카드
                k = len(s["stats"])
                cw = (W - 60 - (k - 1) * 14) / k
                for j, (label, val) in enumerate(s["stats"]):
                    x = 30 + j * (cw + 14)
                    _box(sl, x, y, cw, 70, fill="FFFFFF", line=SKY)
                    _text(sl, x, y + 6, cw, 24, label, 12, GRAY, align=2)
                    _text(sl, x, y + 28, cw, 36, str(val), 22, ORANGE, bold=True, align=2)
                y += 84
            side = bool(s.get("image") or s.get("table"))
            bw = 450 if side else W - 60
            lines = []
            for b in s.get("bullets", []):
                lines.append(("   " + b) if b.startswith("-") else "□ " + b)
            if lines:
                tb = _text(sl, 30, y, bw, H - y - 40, "\r".join(lines), 15, "000000")
                tb.TextFrame.TextRange.ParagraphFormat.SpaceAfter = 6
                for p in range(1, len(lines) + 1):
                    if lines[p - 1].startswith("   "):
                        tb.TextFrame.TextRange.Paragraphs(p).Font.Size = 13
                        tb.TextFrame.TextRange.Paragraphs(p).Font.Color.RGB = _rgb(GRAY)
            rx, rw = 500, 430
            if s.get("image"):  # 남은 높이(바닥글·설명 자리 빼고)에 맞춘다
                ph = min(rw * 832 / 1216, H - 28 - 26 - y)
                pw = ph * 1216 / 832
                pic = sl.Shapes.AddPicture(str(img_dir / f"{s['image']}.jpg"), False, True,
                                           rx + (rw - pw) / 2, y, pw, ph)  # fmt: skip
                pic.Line.ForeColor.RGB = _rgb("BFBFBF")
                y_img = y + pic.Height + 8
                if s.get("caption"):
                    _text(sl, rx, y_img, rw, 20, s["caption"], 11, GRAY, align=2)
            if s.get("table"):
                t = s["table"]
                rows, cols = len(t["rows"]) + 1, len(t["header"])
                ty = y + (rw * 832 / 1216 + 40 if s.get("image") else 0)
                tb = sl.Shapes.AddTable(rows, cols, rx, ty, rw, 26 * rows).Table
                for c, v in enumerate(t["header"], 1):
                    cell = tb.Cell(1, c).Shape
                    cell.Fill.ForeColor.RGB = _rgb(NAVY)
                    cell.TextFrame.TextRange.Text = str(v)
                    cell.TextFrame.TextRange.Font.Size = 12
                    cell.TextFrame.TextRange.Font.Bold = True
                for r, row in enumerate(t["rows"], 2):
                    for c, v in enumerate(row, 1):
                        cell = tb.Cell(r, c).Shape
                        cell.Fill.ForeColor.RGB = _rgb("FFFFFF" if r % 2 else "F2F2F2")
                        cell.TextFrame.TextRange.Text = f"{v:,}" if isinstance(v, int) else str(v)
                        cell.TextFrame.TextRange.Font.Size = 12
                        cell.TextFrame.TextRange.Font.Color.RGB = _rgb("000000")
            _box(sl, 0, H - 28, W, 1, fill="BFBFBF")
            dept = meta["dept"] if meta else ""
            _text(sl, 20, H - 26, 600, 20, f"[합성 문서] 가상 기관 — 실제와 무관   {dept}", 9, GRAY)
            _text(sl, W - 80, H - 26, 60, 20, str(n), 10, GRAY, align=3)
        pres.SaveAs(str(path), 24 if path.suffix.lower() == ".pptx" else 1)
        pres.Close()
        del pres
    finally:
        pp.Quit()
        del pp


# ───────── 스캔·휴대폰 촬영 효과 ─────────


def _stamp(img: Image.Image, rng: random.Random) -> None:
    d = ImageDraw.Draw(img)
    w, h = img.size
    x, y = int(w * rng.uniform(0.6, 0.8)), int(h * rng.uniform(0.75, 0.88))
    r = int(w * 0.045)
    d.ellipse((x - r, y - r, x + r, y + r), outline=(200, 30, 30), width=4)
    d.text((x - r // 2, y - r // 3), "인", fill=(200, 30, 30), font=ImageFont.truetype(FONT, r))


def scan_pdf(src_pdf: Path, out_pdf: Path, seed: int = 0, dpi: int = 110) -> None:
    """글자 레이어 없는 '스캔본' PDF: 회색조·기울어짐·잡티·도장 (OCR 대상이 된다)."""
    rng = random.Random(seed)
    doc = pdfium.PdfDocument(str(src_pdf))
    pages = []
    for i in range(len(doc)):
        img = doc[i].render(scale=dpi / 72).to_pil().convert("RGB")
        if i == 0:
            _stamp(img, rng)
        img = img.convert("L").rotate(rng.uniform(-1.6, 1.6), fillcolor=255, expand=False)
        noise = Image.effect_noise(img.size, rng.uniform(8, 18)).convert("L")
        img = Image.blend(img, noise, 0.06).filter(ImageFilter.GaussianBlur(0.4))
        pages.append(img.convert("RGB"))
    doc.close()
    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    pages[0].save(out_pdf, "PDF", save_all=True, append_images=pages[1:], resolution=dpi)


def phone_photo(src_pdf: Path, out_jpg: Path, page: int = 0, seed: int = 0) -> None:
    """종이 문서를 휴대폰으로 찍은 듯한 사진: 원근 왜곡·그림자·책상 배경."""
    rng = random.Random(seed)
    doc = pdfium.PdfDocument(str(src_pdf))
    paper = doc[page].render(scale=1.6).to_pil().convert("RGB")
    doc.close()
    pw, ph = paper.size
    W, H = int(pw * 1.25), int(ph * 1.15)
    bg = Image.new("RGB", (W, H), (rng.randint(90, 140), rng.randint(70, 110), rng.randint(50, 80)))
    j = lambda a: int(a * rng.uniform(0.02, 0.07))  # noqa: E731
    quad = (j(pw), j(ph), j(pw), ph - j(ph), pw - j(pw), ph - j(ph), pw - j(pw), j(ph))
    warped = paper.transform(paper.size, Image.Transform.QUAD, quad, Image.Resampling.BICUBIC)
    bg.paste(warped, ((W - pw) // 2, (H - ph) // 2))
    shade = Image.linear_gradient("L").resize((W, H)).point(lambda v: int(v * 0.35))
    bg = Image.composite(Image.new("RGB", (W, H), (0, 0, 0)), bg, shade)
    out_jpg.parent.mkdir(parents=True, exist_ok=True)
    bg.rotate(rng.uniform(-4, 4), expand=True, fillcolor=(60, 50, 40)).save(out_jpg, quality=80)
