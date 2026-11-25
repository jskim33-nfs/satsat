"""운영 명령(cli): 탐색 → 처리 → 상태, 출력에 파일명·원문이 없는지."""

from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image
from tests.pdfmaker import FONT_PATH, make_text_pdf

from satsat import cli
from satsat.security.keys import InMemoryKeyProvider
from satsat.store.storage import Storage

_KEY = InMemoryKeyProvider()


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    data, src = tmp_path / "data", tmp_path / "원본"
    src.mkdir()
    monkeypatch.setattr(
        cli,
        "open_storage",
        lambda s: Storage(s.data_dir, _KEY, require_encrypted_workdir=False),
    )
    return data, src


@pytest.mark.skipif(FONT_PATH is None, reason="한글 글꼴 없음")
def test_index_then_status_prints_numbers_only(env, capsys) -> None:
    data, src = env
    make_text_pdf(
        src / "비밀제목qxz.pdf",
        [[(12, "합성 문장 zqxw 본문입니다. 검색 시험용으로 충분히 긴 줄을 둡니다.")]],
    )
    Image.new("RGB", (64, 64), "white").save(src / "그림.png")
    (src / "깨진.pdf").write_bytes(b"%PDF-1.4\ngarbage")
    args = ["--data-dir", str(data), "--source", str(src)]

    cli.main([*args, "index"])
    out = capsys.readouterr().out
    assert "신규 3" in out
    assert "끝: 완료 2 · 실패 1" in out

    cli.main([*args, "status"])
    out += capsys.readouterr().out
    assert "done 2" in out and "failed 1" in out
    for secret in ("비밀제목qxz", "zqxw", "깨진"):
        assert secret not in out

    cli.main([*args, "status", "--paths"])
    assert "깨진.pdf" in capsys.readouterr().out  # 경로는 요청할 때만

    # 다시 실행하면 처리할 것이 없다 (증분)
    cli.main([*args, "index"])
    assert "처리 대상 0건" in capsys.readouterr().out
