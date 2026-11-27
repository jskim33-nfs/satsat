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
        for i, sh in enumerate(sheets):
            ws = (
                wb.Worksheets(1)
                if i == 0
                else wb.Worksheets.Add(After=wb.Worksheets(wb.Worksheets.Count))
            )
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
            ws.Columns.AutoFit()
            del hdr, ws
        wb.Worksheets(1).Activate()
        wb.SaveAs(str(path), 51 if path.suffix.lower() == ".xlsx" else 56)
        wb.Close(SaveChanges=False)
        del wb
    finally:
        xl.Quit()
        del xl


# ───────── PowerPoint ─────────


def write_pptx(path: Path, slides: list[dict], img_dir: Path) -> None:
    """slides: [{"title", "bullets": [...], "image": scene_id | None, "table": {header, rows}}]"""
    import win32com.client as win32

    path.parent.mkdir(parents=True, exist_ok=True)
    pp = win32.DispatchEx("PowerPoint.Application")
    try:
        pres = pp.Presentations.Add(WithWindow=False)
        pres.PageSetup.SlideWidth, pres.PageSetup.SlideHeight = 960, 540
        layout = pres.SlideMaster.CustomLayouts(2)  # 제목 + 내용
        for i, s in enumerate(slides, 1):
            sl = pres.Slides.AddSlide(i, layout)
            sl.Shapes(1).TextFrame.TextRange.Text = s["title"]
            body = sl.Shapes(2)
            body.TextFrame.TextRange.Text = "\r".join(s.get("bullets", [])) or " "
            body.TextFrame.TextRange.Font.Size = 18
            if s.get("image") or s.get("table"):
                body.Width = 430
            if s.get("image"):
                sl.Shapes.AddPicture(
                    str(img_dir / f"{s['image']}.jpg"), False, True, 500, 120, 420, 290
                )
            if s.get("table"):
                t = s["table"]
                rows, cols = len(t["rows"]) + 1, len(t["header"])
                tb = sl.Shapes.AddTable(rows, cols, 500, 120, 420, 30 * rows).Table
                for c, v in enumerate(t["header"], 1):
                    tb.Cell(1, c).Shape.TextFrame.TextRange.Text = str(v)
                for r, row in enumerate(t["rows"], 2):
                    for c, v in enumerate(row, 1):
                        tb.Cell(r, c).Shape.TextFrame.TextRange.Text = str(v)
                        tb.Cell(r, c).Shape.TextFrame.TextRange.Font.Size = 12
            foot = sl.Shapes.AddTextbox(1, 20, 510, 600, 20)
            foot.TextFrame.TextRange.Text = "[합성 문서] 가상 기관 — 실제와 무관"
            foot.TextFrame.TextRange.Font.Size = 9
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
