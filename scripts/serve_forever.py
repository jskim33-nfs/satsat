"""웹 서버 지킴이: `cli serve`를 띄우고, 죽으면 잠시 뒤 다시 띄운다 (작업 스케줄러에서 pythonw로).

  pythonw scripts\\serve_forever.py --data-dir E:\\satsat-data --pack fire-investigation \\
      --embedder qwen3-embedding-4b --port 8000

- PC를 켜고 로그인하면 `scripts/register_web_task.ps1`이 등록한 작업이 이것을 실행한다.
- Ollama가 늦게 뜨면 서버가 시작하다 실패한다 → 다시 띄우기를 되풀이하다 Ollama가 뜨면 붙는다.
- 화면·파일에 아무것도 쓰지 않는다 (서버 자체도 콘솔에 질의어·원문을 안 찍음). 상태는 웹 화면으로.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
RETRY_SECONDS = 10  # 죽은 뒤 다시 띄우기까지
MAX_RETRY_SECONDS = 120  # 계속 바로 죽으면 간격을 늘린다


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--pack", required=True)
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--embedder", default="")
    args = ap.parse_args()

    python = Path(sys.executable).with_name(
        "python.exe"
    )  # pythonw로 떠도 서버는 콘솔 없는 python으로
    cmd = [str(python), "-m", "satsat.cli", "--data-dir", args.data_dir, "serve",
           "--pack", args.pack, "--port", str(args.port)]  # fmt: skip
    if args.embedder:
        cmd += ["--embedder", args.embedder]
    no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    wait = RETRY_SECONDS
    while True:
        started = time.monotonic()
        subprocess.run(cmd, cwd=REPO, creationflags=no_window,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # fmt: skip
        # 오래 잘 돌다 죽었으면 바로, 시작하자마자 죽으면(Ollama 대기 등) 간격을 늘려 가며
        wait = (
            RETRY_SECONDS if time.monotonic() - started > 300 else min(wait * 2, MAX_RETRY_SECONDS)
        )
        time.sleep(wait)


if __name__ == "__main__":
    main()
