"""LibreOffice headless 변환 (D-12의 대체 경로).

- hwp·hwpx는 H2Orestart 확장이 있어야 한다. 없으면 오류 없이 바이너리를 글자로 찍은
  수천 쪽 PDF를 만들기 때문에(Q1) 확장 없는 프로필로는 아예 변환하지 않는다.
- 확장을 설치한 프로필 템플릿을 EFS 작업 폴더에 두고, 작업마다 작업 폴더로 복사해 쓴다.
  (문서 내용은 템플릿에 남지 않는다. 이름이 `job-`으로 시작하지 않아 자동 정리 대상이 아니다.)
- LibreOffice의 임시 파일도 작업 폴더 안에 쓰도록 TEMP·TMP를 바꾼다 (OS 임시 폴더에 평문 금지).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from satsat.convert.office import ConvertError, EngineResult

DEFAULT_SOFFICE = Path(r"C:\Program Files\LibreOffice\program\soffice.exe")
PROFILE_TEMPLATE_NAME = "lo-profile-template"
HWP_FORMATS = ("hwp", "hwpx")


def find_soffice(env: dict[str, str] | None = None) -> Path | None:
    env = os.environ if env is None else env
    explicit = env.get("SATSAT_SOFFICE", "").strip()
    if explicit:
        return Path(explicit) if Path(explicit).is_file() else None
    return DEFAULT_SOFFICE if DEFAULT_SOFFICE.is_file() else None


def has_h2orestart(profile: Path) -> bool:
    packages = profile / "user" / "uno_packages" / "cache" / "uno_packages"
    return packages.is_dir() and any(packages.glob("*/H2Orestart*.oxt"))


def provision_profile(soffice: Path, oxt: Path, template: Path, timeout: float = 300) -> None:
    """H2Orestart를 설치한 프로필 템플릿을 만든다 (설치 시 1회). 실패하면 ConvertError."""
    unopkg = soffice.with_name("unopkg.com")
    if template.exists():
        shutil.rmtree(template)
    template.mkdir(parents=True)
    proc = subprocess.run(
        [
            str(unopkg), "add", "--suppress-license",
            f"-env:UserInstallation={template.resolve().as_uri()}", str(oxt),
        ],
        capture_output=True,
        timeout=timeout,
    )  # fmt: skip
    if proc.returncode != 0 or not has_h2orestart(template):
        raise ConvertError(f"H2Orestart 설치 실패(종료 코드 {proc.returncode})")


def _kill_tree(pid: int) -> None:
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True)


def run_libreoffice(
    src: Path,
    out: Path,
    workdir: Path,
    timeout: float,
    *,
    soffice: Path | None,
    template: Path,
) -> EngineResult:
    if soffice is None:
        raise ConvertError("LibreOffice 없음")
    fmt = src.suffix.lower().lstrip(".")
    profile = workdir / "lo-profile"
    if template.is_dir():
        shutil.copytree(template, profile)
    elif fmt in HWP_FORMATS:
        raise ConvertError("LibreOffice 프로필 템플릿 없음(H2Orestart 미설치)")
    if fmt in HWP_FORMATS and not has_h2orestart(profile):
        raise ConvertError("H2Orestart 미설치: hwp를 LibreOffice로 변환하지 않음")

    lo_out = workdir / "lo-out"
    tmp = workdir / "lo-tmp"
    lo_out.mkdir()
    tmp.mkdir()
    env = {**os.environ, "TEMP": str(tmp), "TMP": str(tmp)}
    cmd = [
        str(soffice), f"-env:UserInstallation={profile.resolve().as_uri()}",
        "--headless", "--norestore", "--nolockcheck",
        "--convert-to", "pdf", "--outdir", str(lo_out), str(src),
    ]  # fmt: skip
    proc = subprocess.Popen(
        cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env, cwd=workdir
    )
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(proc.pid)
        proc.wait()
        raise ConvertError(f"libreoffice 시간 초과({int(timeout)}초)") from None
    produced = lo_out / (src.stem + ".pdf")
    if not produced.exists():
        raise ConvertError(f"libreoffice 변환 실패(종료 코드 {proc.returncode})")
    produced.replace(out)
    return EngineResult(None)  # 원본 쪽수를 알 수 없음 → 품질 검사에서 표시
