"""웹 서버 지킴이: `cli serve`를 띄우고, 죽으면 잠시 뒤 다시 띄운다 (작업 스케줄러에서 pythonw로).

  pythonw scripts\\serve_forever.py --data-dir E:\\satsat-data --pack fire-investigation \\
      --embedder qwen3-embedding-4b --port 8000

- PC를 켜고 로그인하면 `scripts/register_web_task.ps1`이 등록한 작업이 이것을 실행한다.
- Ollama가 늦게 뜨면 서버가 시작하다 실패한다 → 다시 띄우기를 되풀이하다 Ollama가 뜨면 붙는다.
- Ollama도 지켜본다: 1분마다 살아 있는지 묻고(요청 하나, 몇 ms), 두 번 연속 대답이 없고
  Ollama·설치 프로그램이 둘 다 안 돌고 있으면 Ollama 앱을 켠다. Ollama가 자동 업데이트한 뒤
  다시 안 켜져 답변이 멈춘 일이 있었다 (2026-11-30). 업데이트 중에는 건드리지 않는다.
- 화면·파일에 아무것도 쓰지 않는다 (서버 자체도 콘솔에 질의어·원문을 안 찍음). 상태는 웹 화면으로.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
RETRY_SECONDS = 10  # 죽은 뒤 다시 띄우기까지
MAX_RETRY_SECONDS = 120  # 계속 바로 죽으면 간격을 늘린다
OLLAMA_URL = "http://127.0.0.1:11434/api/version"
OLLAMA_CHECK_SECONDS = 60
OLLAMA_APP = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama app.exe"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _ollama_alive() -> bool:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # 프록시 무시 (루프백)
    try:
        with opener.open(OLLAMA_URL, timeout=3) as r:
            return r.status == 200
    except OSError:
        return False


def _process_names() -> set[str]:
    """실행 중인 프로세스 이름(소문자). 창·콘솔을 띄우지 않으려고 Windows API로 직접 (ctypes)."""
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.windll.kernel32
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS

    class Entry(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_void_p),
                    ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
                    ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]  # fmt: skip

    names: set[str] = set()
    e = Entry()
    e.dwSize = ctypes.sizeof(Entry)
    try:
        ok = k32.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            names.add(e.szExeFile.lower())
            ok = k32.Process32NextW(snap, ctypes.byref(e))
    finally:
        k32.CloseHandle(snap)
    return names


def _watch_ollama() -> None:
    misses = 0
    while True:
        time.sleep(OLLAMA_CHECK_SECONDS)
        if _ollama_alive():
            misses = 0
            continue
        misses += 1
        if misses < 2 or not OLLAMA_APP.is_file():
            continue
        names = _process_names()
        updating = any(n.startswith("ollamasetup") or n.endswith(".tmp") for n in names)
        running = "ollama.exe" in names or "ollama app.exe" in names
        if not updating and not running:  # 두 지킴이(화재·행정)가 함께 봐도 하나만 켜진다
            subprocess.Popen([str(OLLAMA_APP)], creationflags=NO_WINDOW)
            misses = 0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--pack", required=True)
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--embedder", default="")
    args = ap.parse_args()

    if os.name == "nt":
        threading.Thread(target=_watch_ollama, daemon=True).start()
    python = Path(sys.executable).with_name("python.exe")  # 서버는 콘솔 없는 python으로
    cmd = [str(python), "-m", "satsat.cli", "--data-dir", args.data_dir, "serve",
           "--pack", args.pack, "--port", str(args.port)]  # fmt: skip
    if args.embedder:
        cmd += ["--embedder", args.embedder]
    wait = RETRY_SECONDS
    while True:
        started = time.monotonic()
        subprocess.run(cmd, cwd=REPO, creationflags=NO_WINDOW,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # fmt: skip
        # 오래 잘 돌다 죽었으면 바로, 시작하자마자 죽으면(Ollama 대기 등) 간격을 늘려 가며
        long_run = time.monotonic() - started > 300
        wait = RETRY_SECONDS if long_run else min(wait * 2, MAX_RETRY_SECONDS)
        time.sleep(wait)


if __name__ == "__main__":
    main()
