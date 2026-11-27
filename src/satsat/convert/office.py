"""Office 자동화 변환 (D-12): 한글(hwp·hwpx), PowerPoint(ppt·pptx), Excel(xls·xlsx).

COM 변환은 멈출 수 있으므로 하위 프로세스(`python -m satsat.convert.office`)에서 돌린다.
- 하위 프로세스는 자기가 띄운 Office 프로세스 ID를 pid 파일에 남긴다.
  시간이 초과되면 그 프로세스만 종료한다 (사용자가 열어 둔 한글·PowerPoint는 건드리지 않음).
- 결과는 stdout의 `RESULT:{json}` 한 줄. 오류는 예외 종류와 우리 코드의 메시지만 담는다.
- 매크로는 끄고(AutomationSecurity=3), 외부 링크는 갱신하지 않는다 (외부 전송 방지).
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import io
import json
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

ENGINE_EXE = {"hancom": "Hwp.exe", "powerpoint": "POWERPNT.EXE", "excel": "EXCEL.EXE"}
ENGINE_FORMATS = {
    "hancom": ("hwp", "hwpx"),
    "powerpoint": ("ppt", "pptx"),
    "excel": ("xls", "xlsx"),
}
_RESULT = "RESULT:"
_MSO_AUTOMATION_SECURITY_FORCE_DISABLE = 3
_PP_SAVE_AS_PDF = 32
_XL_TYPE_PDF = 0
# 암호가 없는 문서에서는 무시된다. 암호 문서에서 입력 창 대신 즉시 실패하게 하는 용도 (우회 아님)
_NO_PASSWORD = "satsat-no-password"


class ConvertError(RuntimeError):
    """변환기가 결과를 내지 못함 (다음 변환기로 넘어갈 수 있음)."""


class ProtectedDocumentError(ConvertError):
    """암호·DRM 문서. 다른 변환기로도 시도하지 않는다 (우회 금지)."""


@dataclass
class EngineResult:
    native_pages: int | None  # 원본 프로그램이 보고한 쪽수 (모르면 None)
    info: dict = field(default_factory=dict)  # 숫자·불리언만 (파일명·본문 금지)
    # 원본 프로그램만 아는 구조 정보 (PowerPoint: 슬라이드별 제목·노트). 본문이므로 암호화 저장만
    sidecar: dict | None = None


def sidecar_path(out: Path) -> Path:
    """하위 프로세스가 구조 정보를 남기는 위치 (작업 폴더 안, 작업 후 삭제)."""
    return out.with_name(out.stem + ".sidecar.json")


# ───────── 하위 프로세스 쪽: 실제 COM 호출 ─────────


def _pids(exe: str) -> set[int]:
    out = subprocess.run(
        ["tasklist", "/FO", "CSV", "/NH", "/FI", f"IMAGENAME eq {exe}"],
        capture_output=True,
        text=True,
        encoding="mbcs",
        errors="replace",
    ).stdout
    pids = set()
    for row in csv.reader(io.StringIO(out)):
        if len(row) >= 2 and row[0].lower() == exe.lower() and row[1].isdigit():
            pids.add(int(row[1]))
    return pids


class _PidRecorder:
    """Dispatch 전후 프로세스 목록 차이로 이번 작업이 띄운 Office 프로세스를 기록한다."""

    def __init__(self, exe: str, pidfile: Path) -> None:
        self.exe, self.pidfile = exe, pidfile
        self.before = _pids(exe)

    def record(self) -> None:
        new = sorted(_pids(self.exe) - self.before)
        self.pidfile.write_text(json.dumps(new), encoding="ascii")


HANCOM_PDF_PRINTER = "Hancom PDF"
PRINT_WAIT_SECONDS = 300


def _pdf_printer() -> str | None:
    """한컴 PDF 프린터 이름. 종이 프린터로 나가지 않게 포트까지 PDF 포트인지 확인. 없으면 None."""
    try:
        import win32print

        for p in win32print.EnumPrinters(win32print.PRINTER_ENUM_LOCAL, None, 2):
            if p["pPrinterName"] == HANCOM_PDF_PRINTER and p["pPortName"].startswith("Hancom PDF"):
                return HANCOM_PDF_PRINTER
    except Exception:  # pywin32 없음·조회 실패 → 인쇄 경로를 쓰지 않는다
        return None
    return None


def _wait_file(path: Path) -> None:
    """프린터가 파일을 다 쓸 때까지 (크기가 1초 동안 그대로면 끝)."""
    deadline = time.monotonic() + PRINT_WAIT_SECONDS
    last = -1
    while time.monotonic() < deadline:
        size = path.stat().st_size if path.exists() else -1
        if size > 0 and size == last:
            return
        last = size
        time.sleep(1.0)
    raise ConvertError("한글 PDF 인쇄 결과를 기다리다 시간 초과")


def _hancom(src: Path, out: Path, rec: _PidRecorder) -> EngineResult:
    import win32com.client as win32

    hwp = win32.gencache.EnsureDispatch("HWPFrame.HwpObject")
    rec.record()
    try:
        # 한컴 보안 모듈 (HKCU\Software\HNC\HwpAutomation\Modules 등록 필요).
        # 등록 안 됐으면 승인 창이 떠서 멈추므로 바로 실패시킨다.
        if not hwp.RegisterModule("FilePathCheckDLL", "FilePathCheckerModuleExample"):
            raise ConvertError("한글 보안 모듈 미등록")
        hwp.XHwpWindows.Item(0).Visible = False
        fmt = "HWPX" if src.suffix.lower() == ".hwpx" else "HWP"
        if not hwp.Open(str(src), fmt, "forceopen:true;suspendpassword:true;versionwarning:false"):
            raise ProtectedDocumentError("한글에서 열기 실패(암호·DRM·손상 가능)")
        native = int(hwp.PageCount)
        pr = hwp.HParameterSet.HPrint
        hwp.HAction.GetDefault("Print", pr.HSet)
        method = int(pr.PrintMethod)
        printer = _pdf_printer() if method != 0 else None
        if printer:
            # 문서에 '모아 찍기' 등 인쇄 방식이 저장돼 있으면 FileSaveAsPdf·SaveAs 모두 그 설정을
            # 따라 A4 한 면에 여러 쪽이 들어간 PDF가 된다 (쪽 번호가 원본과 달라짐, 11-27 실측).
            # → PDF 프린터로 인쇄 방식 0(기본: 한 쪽씩)으로 '인쇄'해 파일로 받는다.
            pr.PrintMethod = 0
            pr.PrinterName = printer
            pr.PrintToFile = 1
            pr.filename = str(out)
            pr.NumCopy = 1
            if not hwp.HAction.Execute("Print", pr.HSet):
                raise ConvertError("한글 PDF 인쇄 실패")
            _wait_file(out)
            return EngineResult(native, {"print_method": method, "printed_pdf": True})
        act = hwp.HParameterSet.HFileOpenSave
        hwp.HAction.GetDefault("FileSaveAsPdf", act.HSet)
        act.filename = str(out)
        act.Format = "PDF"
        hwp.HAction.Execute("FileSaveAsPdf", act.HSet)
        return EngineResult(native, {"print_method": method} if method else {})
    finally:
        try:
            hwp.Clear(1)
        finally:
            hwp.Quit()


_PP_PLACEHOLDER_BODY = 2


def _shape_text(shape) -> str:  # noqa: ANN001 - COM 객체
    try:
        if shape.HasTextFrame and shape.TextFrame.HasText:
            return str(shape.TextFrame.TextRange.Text).replace("\r", "\n").strip()
    except Exception:  # noqa: BLE001 - 도형 종류에 따라 속성이 없음
        pass
    return ""


def _slide_title(slide) -> str:  # noqa: ANN001
    try:
        if slide.Shapes.HasTitle:
            return _shape_text(slide.Shapes.Title)
    except Exception:  # noqa: BLE001
        pass
    return ""


def _slide_notes(slide) -> str:  # noqa: ANN001
    try:
        for shape in slide.NotesPage.Shapes:
            if shape.Type == 14 and shape.PlaceholderFormat.Type == _PP_PLACEHOLDER_BODY:
                return _shape_text(shape)
    except Exception:  # noqa: BLE001
        pass
    return ""


def _powerpoint(src: Path, out: Path, rec: _PidRecorder) -> EngineResult:
    import win32com.client as win32

    app = win32.DispatchEx("PowerPoint.Application")
    rec.record()
    pres = None
    try:
        app.AutomationSecurity = _MSO_AUTOMATION_SECURITY_FORCE_DISABLE
        # ReadOnly=True, Untitled=False, WithWindow=False
        pres = app.Presentations.Open(str(src), True, False, False)
        native = int(pres.Slides.Count)
        hidden = 0
        slides = []
        for s in pres.Slides:
            is_hidden = bool(s.SlideShowTransition.Hidden)
            if is_hidden:
                hidden += 1
                s.SlideShowTransition.Hidden = 0  # 메모리에서만: 숨긴 슬라이드도 검색 대상
            slides.append({"title": _slide_title(s), "notes": _slide_notes(s), "hidden": is_hidden})
        # ExportAsFixedFormat은 pywin32 late binding에서 TypeError → SaveAs(ppSaveAsPDF)
        pres.SaveAs(str(out), _PP_SAVE_AS_PDF)
        sidecar_path(out).write_text(
            json.dumps({"slides": slides}, ensure_ascii=False), encoding="utf-8"
        )
        notes = sum(bool(s["notes"]) for s in slides)
        return EngineResult(native, {"hidden_slides": hidden, "notes_slides": notes})
    finally:
        if pres is not None:
            pres.Close()
        # PowerPoint는 단일 인스턴스: 사용자가 열어 둔 발표자료가 있으면 끄지 않는다
        if app.Presentations.Count == 0:
            app.Quit()


SHEET_MAX_ROWS = 5000  # 시트당 읽을 최대 행 (큰 원자료 시트는 앞부분만)
SHEET_MAX_COLS = 40


def _cell(v: object) -> str:
    if v is None:
        return ""
    if isinstance(v, float):
        return str(int(v)) if v.is_integer() else f"{v:g}"
    if hasattr(v, "strftime"):  # pywintypes 날짜
        return v.strftime("%Y-%m-%d")  # type: ignore[attr-defined]
    return " ".join(str(v).split())


def _sheet_cells(wb: object) -> list[dict]:
    """보이는 시트마다 셀 값과 쪽 위치 (PDF 내보내기와 같은 순서·쪽).

    start_page: 이 시트의 첫 PDF 쪽(1부터), first_row: 값 표의 첫 행 번호,
    breaks: 가로 쪽 나눔이 시작되는 행 번호 — 행 → 쪽 계산용 (세로 나눔은 첫 열 묶음 기준).
    """
    out = []
    page = 1
    for ws in wb.Worksheets:  # type: ignore[attr-defined]
        if ws.Visible != -1:
            continue
        pages = int(ws.PageSetup.Pages.Count)
        if pages == 0:  # 인쇄할 내용 없는 시트는 PDF에도 없다
            continue
        used = ws.UsedRange
        vals = used.Value
        if not isinstance(vals, tuple):
            vals = ((vals,),)
        rows = [[_cell(c) for c in r[:SHEET_MAX_COLS]] for r in vals[:SHEET_MAX_ROWS]]
        breaks = []
        with contextlib.suppress(Exception):
            breaks = sorted(int(ws.HPageBreaks(i).Location.Row)
                            for i in range(1, int(ws.HPageBreaks.Count) + 1))  # fmt: skip
        out.append({"name": str(ws.Name), "start_page": page, "pages": pages,
                    "first_row": int(used.Row), "breaks": breaks, "rows": rows})  # fmt: skip
        page += pages
    return out


def _excel(src: Path, out: Path, rec: _PidRecorder) -> EngineResult:
    import pywintypes
    import win32com.client as win32

    app = win32.DispatchEx("Excel.Application")  # Excel은 항상 새 인스턴스
    rec.record()
    wb = None
    try:
        app.Visible = False
        app.DisplayAlerts = False
        app.AskToUpdateLinks = False
        app.EnableEvents = False
        app.AutomationSecurity = _MSO_AUTOMATION_SECURITY_FORCE_DISABLE
        try:
            # 위치 인자로 None을 넘기면 COM 오류 → 이름 인자만. UpdateLinks=0: 외부 링크 갱신 안 함
            wb = app.Workbooks.Open(
                Filename=str(src), UpdateLinks=0, ReadOnly=True, Password=_NO_PASSWORD,
                WriteResPassword=_NO_PASSWORD, IgnoreReadOnlyRecommended=True, AddToMru=False,
            )  # fmt: skip
        except pywintypes.com_error as e:
            raise ProtectedDocumentError("Excel에서 열기 실패(암호·손상 가능)") from e
        native = None
        with contextlib.suppress(pywintypes.com_error):  # 인쇄 영역 계산 실패: 쪽수 비교 생략
            native = sum(int(ws.PageSetup.Pages.Count) for ws in wb.Worksheets if ws.Visible == -1)
        sheets = []
        with contextlib.suppress(pywintypes.com_error):  # 셀 값 읽기 실패: 행 단위 검색만 빠짐
            sheets = _sheet_cells(wb)
        try:
            wb.ExportAsFixedFormat(_XL_TYPE_PDF, str(out))
        except pywintypes.com_error as e:
            raise ConvertError("Excel PDF 내보내기 실패(인쇄할 내용 없음 등)") from e
        sidecar_path(out).write_text(
            json.dumps({"sheets": sheets}, ensure_ascii=False), encoding="utf-8"
        )
        return EngineResult(native, {"sheets": int(wb.Worksheets.Count)})
    finally:
        if wb is not None:
            wb.Close(False)
        app.Quit()


_IMPL = {"hancom": _hancom, "powerpoint": _powerpoint, "excel": _excel}


def _child_main(argv: list[str]) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("engine", choices=list(_IMPL))
    ap.add_argument("src", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("pidfile", type=Path)
    a = ap.parse_args(argv)
    try:
        rec = _PidRecorder(ENGINE_EXE[a.engine], a.pidfile)
        r = _IMPL[a.engine](a.src, a.out, rec)
        payload = {"ok": True, "native_pages": r.native_pages, "info": r.info}
    except ProtectedDocumentError as e:
        payload = {"ok": False, "kind": "protected", "reason": str(e)}
    except ConvertError as e:
        payload = {"ok": False, "kind": "convert", "reason": str(e)}
    except Exception as e:  # noqa: BLE001 - COM 오류 메시지에 경로가 섞일 수 있어 종류만
        payload = {"ok": False, "kind": "error", "reason": type(e).__name__}
    print(_RESULT + json.dumps(payload, ensure_ascii=True), flush=True)


# ───────── 부모 쪽 ─────────


def _kill(pids: list[int]) -> None:
    for pid in pids:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True)


def run_office(engine: str, src: Path, out: Path, workdir: Path, timeout: float) -> EngineResult:
    """하위 프로세스로 COM 변환을 실행한다. 실패는 ConvertError·ProtectedDocumentError."""
    if sys.platform != "win32":
        raise ConvertError("Office 자동화는 Windows에서만 동작")
    pidfile = workdir / f"{engine}.pids"
    cmd = [sys.executable, "-m", "satsat.convert.office", engine, str(src), str(out), str(pidfile)]
    proc = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8"
    )
    try:
        stdout, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill([proc.pid])
        if pidfile.exists():
            _kill(json.loads(pidfile.read_text(encoding="ascii")))
        proc.communicate()
        raise ConvertError(f"{engine} 시간 초과({int(timeout)}초)") from None
    line = next((ln for ln in stdout.splitlines() if ln.startswith(_RESULT)), None)
    if line is None:
        raise ConvertError(f"{engine} 결과 없음(종료 코드 {proc.returncode})")
    payload = json.loads(line[len(_RESULT) :])
    if not payload["ok"]:
        if payload["kind"] == "protected":
            raise ProtectedDocumentError(payload["reason"])
        raise ConvertError(f"{engine}: {payload['reason']}")
    if not out.exists():
        raise ConvertError(f"{engine}: PDF 미생성")
    side = sidecar_path(out)
    sidecar = json.loads(side.read_text(encoding="utf-8")) if side.exists() else None
    return EngineResult(payload["native_pages"], payload["info"], sidecar)


if __name__ == "__main__":
    _child_main(sys.argv[1:])
