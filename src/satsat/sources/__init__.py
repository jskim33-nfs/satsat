"""외부 자료(ExternalSource) 연계. 구현(커넥터)은 도메인 팩이 제공한다 (ARCHITECTURE 7·8절, D-06).

- 커넥터는 팩의 `sources/<이름>.py`에 두고 모듈 변수 `SOURCE`로 내놓는다.
- 엔진은 커넥터로 레코드를 **주기적으로 받아** 암호화 DB에 넣고(`store`), 검색할 때는 로컬만
  조회한다(`match`). 사용자의 질의어는 밖으로 나가지 않는다.
- 엔진은 분야를 모른다: 레코드는 화면에 보일 항목(fields)과 질의와 맞춰 볼 표기(keys)만 가진다.
"""

from __future__ import annotations

import importlib.util
import os
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Protocol, runtime_checkable

# 저장소 루트의 .env (git 제외). 키는 환경 변수가 먼저다
_DOTENV = Path(__file__).resolve().parents[3] / ".env"


class SourceError(RuntimeError):
    """동기화 실패 (사유는 화면·기록에 남길 수 있는 짧은 문장, 키·원문 없음)."""


@dataclass(frozen=True)
class ExternalRecord:
    source: str  # 커넥터 이름
    record_id: str  # 출처의 레코드 ID (같은 ID는 덮어씀)
    title: str  # 카드 제목 (예: 제품명)
    published: str = ""  # 공표일 YYYY-MM-DD (모르면 "")
    fields: tuple[tuple[str, str], ...] = ()  # 화면에 보일 (이름, 값) — 순서대로
    keys: tuple[tuple[str, float], ...] = ()  # 질의에 이 표기가 있으면 맞음 (표기, 가중치)
    url: str = ""  # 출처의 원문 페이지


@runtime_checkable
class ExternalSource(Protocol):
    name: str  # 커넥터 이름 (pack.yaml sources 값과 같음)
    label: str  # 화면 패널 이름 (예: "리콜 정보")
    agency: str  # 출처 기관
    notice: str  # 한계 안내 (패널 아래)
    secret_name: str  # 필요한 키 이름 (.env), 없으면 ""

    def sync(self, since: datetime | None, secret: str | None) -> Iterable[ExternalRecord]: ...


@dataclass
class SourceInfo:
    """웹·관리 화면용 커넥터 설명 (커넥터를 못 불러와도 이름은 남김)."""

    name: str
    label: str = ""
    agency: str = ""
    notice: str = ""
    source: ExternalSource | None = None
    error: str = ""
    extra: dict = field(default_factory=dict)


def load_source(pack_root: Path, name: str) -> ExternalSource:
    """팩의 sources/<name>.py를 불러 SOURCE를 돌려준다 (이름 검사는 팩 로더가 이미 함)."""
    path = pack_root / "sources" / f"{name}.py"
    if not path.is_file():
        raise SourceError(f"커넥터 파일이 없습니다: sources/{name}.py")
    spec = importlib.util.spec_from_file_location(f"satsat_pack_source_{name}", path)
    if spec is None or spec.loader is None:
        raise SourceError(f"커넥터 파일을 읽을 수 없습니다: sources/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    src = getattr(module, "SOURCE", None)
    if not isinstance(src, ExternalSource) or src.name != name:
        raise SourceError(f"sources/{name}.py에 SOURCE(name='{name}')가 없습니다.")
    return src


def load_sources(pack_root: Path, names: Iterable[str]) -> list[SourceInfo]:
    out = []
    for n in names:
        try:
            s = load_source(pack_root, n)
            out.append(SourceInfo(n, s.label, s.agency, s.notice, s))
        except Exception as e:  # 커넥터 하나가 깨져도 검색은 돈다
            out.append(SourceInfo(n, error=f"{type(e).__name__}: {str(e)[:120]}"))
    return out


def read_secret(name: str, dotenv: Path = _DOTENV) -> str | None:
    """키 읽기: 환경 변수 → 저장소 루트 .env. 값은 출력·기록하지 않는다."""
    if not name:
        return None
    v = os.environ.get(name, "").strip()
    if v:
        return v
    try:
        lines = dotenv.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return None
    for line in lines:
        k, sep, val = line.partition("=")
        if sep and k.strip() == name:
            val = val.strip().strip('"').strip("'")
            return val or None
    return None


SecretReader = Callable[[str], str | None]
