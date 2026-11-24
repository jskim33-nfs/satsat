"""Q1 실험: 구형 HWP·PPT → PDF 변환기 비교.

후보: hancom(한글 자동화), powerpoint(PowerPoint 자동화), libreoffice(soffice headless).
원본은 읽기만 하고, 사본을 EFS 작업 폴더로 복사해 변환한다. 모든 산출물은 작업 폴더 안에만 둔다.
콘솔에는 샘플 ID·숫자만 출력한다 (파일명·본문 출력 금지).

사용:
  python scripts/q1_render_test.py select --source E:\\satsat-samples\\참고자료
  python scripts/q1_render_test.py convert --engine hancom
  python scripts/q1_render_test.py convert --engine powerpoint
  python scripts/q1_render_test.py convert --engine libreoffice --soffice "C:\\Program Files\\LibreOffice\\program\\soffice.exe"
  python scripts/q1_render_test.py report      # 작업 폴더에 report.html 생성
  python scripts/q1_render_test.py clean       # 작업 폴더 삭제
"""

from __future__ import annotations

import argparse
import ctypes
import json
import random
import shutil
import struct
import subprocess
import sys
import time
import zlib
from pathlib import Path

DEFAULT_WORK = Path(r"E:\satsat-data\work\q1")
KINDS = {"hwp": ".hwp", "ppt": ".ppt"}
ENGINES = {"hancom": ["hwp"], "powerpoint": ["ppt"], "libreoffice": ["hwp", "ppt"]}
PER_KIND = 15
TIMEOUT_S = 240


# ───────────────────────── 공통 ─────────────────────────


def load_json(path: Path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def save_json(path: Path, data) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def stratified_pick(files: list[Path], n: int, seed: int) -> list[Path]:
    """크기순 정렬 후 n개 구간에서 하나씩 무작위 선택 (작은·큰 파일 고루)."""
    files = sorted(files, key=lambda p: p.stat().st_size)
    if len(files) <= n:
        return files
    rng = random.Random(seed)
    picks = []
    for i in range(n):
        lo, hi = len(files) * i // n, len(files) * (i + 1) // n
        picks.append(files[rng.randrange(lo, hi)])
    return picks


# ───────────────────────── select ─────────────────────────


def cmd_select(args) -> None:
    work: Path = args.work
    src_dir = work / "src"
    src_dir.mkdir(parents=True, exist_ok=True)
    manifest = []
    for kind, ext in KINDS.items():
        files = [p for p in Path(args.source).rglob(f"*{ext}") if p.suffix.lower() == ext]
        for i, p in enumerate(stratified_pick(files, PER_KIND, args.seed), 1):
            sid = f"{kind[0]}{i:02d}"
            dst = src_dir / f"{sid}{ext}"
            shutil.copyfile(p, dst)  # 원본은 읽기만
            manifest.append(
                {
                    "id": sid,
                    "kind": kind,
                    "orig": str(p),
                    "copy": str(dst),
                    "size": p.stat().st_size,
                }
            )
        print(f"{kind}: 후보 {len(files)}개 중 {sum(m['kind'] == kind for m in manifest)}개 선택")
    save_json(work / "manifest.json", manifest)


# ───────────────────────── convert ─────────────────────────


def convert_hancom(src: Path, out: Path) -> dict:
    import win32com.client as win32

    hwp = win32.gencache.EnsureDispatch("HWPFrame.HwpObject")
    try:
        # 한컴 공식 보안 모듈 (HKCU\Software\HNC\HwpAutomation\Modules 등록 필요) → 승인 창 생략
        registered = bool(hwp.RegisterModule("FilePathCheckDLL", "FilePathCheckerModuleExample"))
        hwp.XHwpWindows.Item(0).Visible = False
        ok = hwp.Open(str(src), "HWP", "forceopen:true;suspendpassword:true;versionwarning:false")
        if not ok:
            return {"error": "열기 실패(암호·DRM·손상 가능)"}
        native = hwp.PageCount
        act = hwp.HParameterSet.HFileOpenSave
        hwp.HAction.GetDefault("FileSaveAsPdf", act.HSet)
        act.filename = str(out)
        act.Format = "PDF"
        hwp.HAction.Execute("FileSaveAsPdf", act.HSet)
        return {"native_pages": native, "security_module": registered}
    finally:
        try:
            hwp.Clear(1)
        finally:
            hwp.Quit()


def convert_powerpoint(src: Path, out: Path) -> dict:
    import win32com.client as win32

    app = win32.DispatchEx("PowerPoint.Application")
    pres = None
    try:
        # ReadOnly=True, Untitled=False, WithWindow=False
        pres = app.Presentations.Open(str(src), True, False, False)
        native = pres.Slides.Count
        hidden = 0
        for s in pres.Slides:
            if s.SlideShowTransition.Hidden:
                hidden += 1
                s.SlideShowTransition.Hidden = 0  # 메모리에서만: 숨긴 슬라이드도 PDF에 포함
        # ExportAsFixedFormat은 pywin32 late binding에서 인자 변환 오류 → SaveAs(ppSaveAsPDF=32)
        pres.SaveAs(str(out), 32)
        return {"native_pages": native, "hidden_slides": hidden}
    finally:
        if pres is not None:
            pres.Close()
        app.Quit()


def convert_libreoffice(src: Path, out: Path, soffice: str, work: Path) -> dict:
    profile = (work / "lo-profile").resolve().as_uri()
    tmp_out = out.parent / "_lo_tmp"
    tmp_out.mkdir(exist_ok=True)
    proc = subprocess.run(
        [
            soffice,
            f"-env:UserInstallation={profile}",
            "--headless",
            "--norestore",
            "--convert-to",
            "pdf",
            "--outdir",
            str(tmp_out),
            str(src),
        ],
        capture_output=True,
        timeout=TIMEOUT_S,
    )
    produced = tmp_out / (src.stem + ".pdf")
    if not produced.exists():
        return {"error": f"변환 실패(코드 {proc.returncode})"}
    produced.replace(out)
    return {}


def run_one(args) -> None:
    """하위 프로세스에서 파일 하나 변환 (멈춤 대비). 결과 JSON을 stdout으로."""
    src, out = Path(args.src), Path(args.out)
    t0 = time.perf_counter()
    try:
        if args.engine == "hancom":
            info = convert_hancom(src, out)
        elif args.engine == "powerpoint":
            info = convert_powerpoint(src, out)
        else:
            info = convert_libreoffice(src, out, args.soffice, args.work)
    except Exception as e:  # noqa: BLE001 - 실험 스크립트: 실패 사유만 기록
        info = {"error": f"{type(e).__name__}"}
    info["seconds"] = round(time.perf_counter() - t0, 1)
    if "error" not in info and not out.exists():
        info["error"] = "PDF 미생성"
    print("RESULT:" + json.dumps(info, ensure_ascii=False))


KILL = {
    "hancom": ["Hwp.exe"],
    "powerpoint": ["POWERPNT.EXE"],
    "libreoffice": ["soffice.bin", "soffice.exe"],
}


def cmd_convert(args) -> None:
    work: Path = args.work
    manifest = load_json(work / "manifest.json", [])
    results = load_json(work / "results.json", {})
    out_dir = work / "out" / args.engine
    out_dir.mkdir(parents=True, exist_ok=True)
    eng_res = results.setdefault(args.engine, {})
    for m in manifest:
        if m["kind"] not in ENGINES[args.engine]:
            continue
        if m["id"] in eng_res and not args.redo:
            continue
        out = out_dir / f"{m['id']}.pdf"
        cmd = [
            sys.executable,
            __file__,
            "_one",
            "--engine",
            args.engine,
            "--src",
            m["copy"],
            "--out",
            str(out),
            "--work",
            str(work),
        ]
        if args.soffice:
            cmd += ["--soffice", args.soffice]
        try:
            proc = subprocess.run(
                cmd, capture_output=True, text=True, encoding="utf-8", timeout=TIMEOUT_S + 30
            )
            line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("RESULT:")), None)
            info = json.loads(line[7:]) if line else {"error": "결과 없음"}
        except subprocess.TimeoutExpired:
            for exe in KILL[args.engine]:
                subprocess.run(["taskkill", "/F", "/IM", exe], capture_output=True)
            info = {"error": f"시간 초과({TIMEOUT_S}s)"}
        eng_res[m["id"]] = info
        save_json(work / "results.json", results)
        status = info.get("error") or f"{info.get('native_pages', '?')}p"
        print(f"[{args.engine}] {m['id']}: {status} ({info.get('seconds', '-')}s)")


# ───────────────────────── report ─────────────────────────


def write_png(path: Path, width: int, height: int, stride: int, buf: bytes) -> None:
    """RGB 버퍼 → PNG (표준 라이브러리만 사용)."""
    raw = b"".join(b"\x00" + buf[y * stride : y * stride + width * 3] for y in range(height))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw, 6))
        + chunk(b"IEND", b"")
    )


def pdf_fonts(pdf, max_pages: int = 5) -> list[str]:
    """PDF 앞쪽 페이지의 텍스트 글꼴 이름 (임베딩 안 된 글꼴은 * 표시)."""
    import pypdfium2.raw as raw

    names: set[str] = set()
    for i in range(min(len(pdf), max_pages)):
        page = pdf[i]
        for j in range(raw.FPDFPage_CountObjects(page.raw)):
            obj = raw.FPDFPage_GetObject(page.raw, j)
            if raw.FPDFPageObj_GetType(obj) != raw.FPDF_PAGEOBJ_TEXT:
                continue
            font = raw.FPDFTextObj_GetFont(obj)
            buf = ctypes.create_string_buffer(256)
            getter = getattr(raw, "FPDFFont_GetBaseFontName", None) or raw.FPDFFont_GetFamilyName
            n = getter(font, buf, 256)
            name = buf.raw[: max(n - 1, 0)].decode("utf-8", "replace")
            if "+" in name[:7]:
                name = name.split("+", 1)[1]
            embedded = raw.FPDFFont_GetIsEmbedded(font)
            names.add(name + ("" if embedded else "*"))
    return sorted(names)


def render_thumbs(pdf, dst_dir: Path, sid: str, dpi: int = 80) -> list[str]:
    pages = sorted({0, len(pdf) // 2}) if len(pdf) else []
    out = []
    for p in pages:
        bmp = pdf[p].render(scale=dpi / 72, rev_byteorder=True)
        path = dst_dir / f"{sid}_p{p + 1}.png"
        write_png(path, bmp.width, bmp.height, bmp.stride, bytes(bmp.buffer))
        out.append(path.name)
    return out


def cmd_report(args) -> None:
    import html

    import pypdfium2 as pdfium

    work: Path = args.work
    manifest = load_json(work / "manifest.json", [])
    results = load_json(work / "results.json", {})
    stats: dict[str, dict[str, int]] = {}
    rows_html = []
    for m in manifest:
        sid = m["id"]
        native = None
        for eng in ("hancom", "powerpoint"):
            native = native or results.get(eng, {}).get(sid, {}).get("native_pages")
        cells = []
        for eng in ENGINES:
            if m["kind"] not in ENGINES[eng]:
                continue
            info = results.get(eng, {}).get(sid)
            st = stats.setdefault(
                f"{eng}/{m['kind']}", {"시도": 0, "성공": 0, "페이지일치": 0, "초": 0}
            )
            if info is None:
                cells.append(f"<td><b>{eng}</b><br>미실행</td>")
                continue
            st["시도"] += 1
            st["초"] += info.get("seconds", 0)
            pdf_path = work / "out" / eng / f"{sid}.pdf"
            if "error" in info or not pdf_path.exists():
                cells.append(f"<td><b>{eng}</b><br>❌ {html.escape(info.get('error', ''))}</td>")
                continue
            st["성공"] += 1
            pdf = pdfium.PdfDocument(str(pdf_path))
            n = len(pdf)
            match = native is not None and n == native
            st["페이지일치"] += int(match)
            img_dir = work / "img" / eng
            img_dir.mkdir(parents=True, exist_ok=True)
            thumbs = render_thumbs(pdf, img_dir, sid)
            fonts = pdf_fonts(pdf)
            pdf.close()
            imgs = "".join(f'<img src="img/{eng}/{t}" loading="lazy">' for t in thumbs)
            mark = "✅" if match else "⚠️"
            cells.append(
                f"<td><b>{eng}</b> {mark} {n}p · {info.get('seconds')}s<br>"
                f"<small>{html.escape(', '.join(fonts))}</small><br>{imgs}</td>"
            )
        hidden = results.get("powerpoint", {}).get(sid, {}).get("hidden_slides")
        extra = f" (숨김 {hidden})" if hidden else ""
        rows_html.append(
            f"<tr><td><b>{sid}</b><br>원본 {native if native is not None else '?'}p{extra}<br>"
            f"<small>{html.escape(Path(m['orig']).name)}<br>{m['size'] // 1024:,}KB</small></td>"
            + "".join(cells)
            + "</tr>"
        )

    summary = "".join(
        f"<tr><td>{k}</td><td>{v['시도']}</td><td>{v['성공']}</td><td>{v['페이지일치']}</td>"
        f"<td>{v['초'] / max(v['시도'], 1):.1f}</td></tr>"
        for k, v in sorted(stats.items())
    )
    page = f"""<!doctype html><meta charset="utf-8"><title>Q1 렌더링 비교</title>
<style>body{{font-family:'Malgun Gothic',sans-serif;margin:16px}}table{{border-collapse:collapse}}
td,th{{border:1px solid #ccc;padding:6px;vertical-align:top}}img{{height:260px;margin:2px;border:1px solid #999}}
small{{color:#555}}</style>
<h1>Q1 구형 HWP·PPT 렌더링 비교</h1>
<p>원본 페이지 수는 한글/PowerPoint가 보고한 값. 글꼴 뒤 * = PDF에 임베딩 안 됨. 썸네일: 첫 페이지·중간 페이지.</p>
<h2>요약</h2><table><tr><th>엔진/형식</th><th>시도</th><th>성공</th><th>페이지 일치</th><th>평균 초</th></tr>{summary}</table>
<h2>상세</h2><table>{"".join(rows_html)}</table>"""
    (work / "report.html").write_text(page, encoding="utf-8")
    for k, v in sorted(stats.items()):
        print(
            f"{k}: 시도 {v['시도']} · 성공 {v['성공']} · 페이지일치 {v['페이지일치']} · 평균 {v['초'] / max(v['시도'], 1):.1f}s"
        )
    print(f"보고서: {work / 'report.html'}")


def cmd_clean(args) -> None:
    shutil.rmtree(args.work, ignore_errors=True)
    print("작업 폴더 삭제 완료")


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--work", type=Path, default=DEFAULT_WORK)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("select")
    s.add_argument("--source", required=True)
    s.add_argument("--seed", type=int, default=20261124)
    c = sub.add_parser("convert")
    c.add_argument("--engine", choices=list(ENGINES), required=True)
    c.add_argument("--soffice", default="")
    c.add_argument("--redo", action="store_true")
    o = sub.add_parser("_one")
    o.add_argument("--engine", required=True)
    o.add_argument("--src", required=True)
    o.add_argument("--out", required=True)
    o.add_argument("--soffice", default="")
    sub.add_parser("report")
    sub.add_parser("clean")
    args, rest = ap.parse_known_args()
    if args.cmd == "_one":
        args.work = Path(rest[rest.index("--work") + 1]) if "--work" in rest else args.work
    {
        "select": cmd_select,
        "convert": cmd_convert,
        "_one": run_one,
        "report": cmd_report,
        "clean": cmd_clean,
    }[args.cmd](args)


if __name__ == "__main__":
    main()
