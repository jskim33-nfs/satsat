"""저장소 골격 확인: 패키지 import, .gitignore 보안 규칙."""

import importlib
import subprocess

import pytest

from satsat.config import REPO_ROOT

SUBPACKAGES = [
    "ingest",
    "convert",
    "extract",
    "enrich",
    "index",
    "store",
    "search",
    "answer",
    "models",
    "sources",
    "domain",
    "web",
    "security",
]


@pytest.mark.parametrize("name", SUBPACKAGES)
def test_subpackage_importable(name: str) -> None:
    importlib.import_module(f"satsat.{name}")


def _git_ignored(path: str) -> bool:
    result = subprocess.run(
        ["git", "check-ignore", "-q", "--no-index", path],
        cwd=REPO_ROOT,
        capture_output=True,
    )
    if result.returncode == 128:
        pytest.skip("git 저장소가 아님")
    return result.returncode == 0


@pytest.mark.parametrize(
    "path",
    [
        ".env",
        ".env.local",
        "secrets/master.key",
        "data/meta.db",
        "samples/보고서.hwp",
        "some/where/slide.pptx",
        "domains/fire-investigation/eval/questions.jsonl",
        "logs/app.log",
    ],
)
def test_sensitive_paths_ignored(path: str) -> None:
    assert _git_ignored(path)


@pytest.mark.parametrize(
    "path",
    [".env.example", "src/satsat/config.py", "src/satsat/web/static/logo.png"],
)
def test_project_files_not_ignored(path: str) -> None:
    assert not _git_ignored(path)
