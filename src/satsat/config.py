"""실행 설정.

환경 변수(`SATSAT_*`)에서 읽는다. 보안 기본값을 강제한다:
- 외부 LLM 어댑터는 명시적으로 켜지 않는 한 꺼져 있다.
- 데이터 폴더(색인·캐시·로그)는 저장소와 원본 폴더 밖에 있어야 한다.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off", ""}


class ConfigError(ValueError):
    """설정 값이 잘못되었거나 보안 조건을 어길 때."""


def _is_within(child: Path, parent: Path) -> bool:
    return child == parent or parent in child.parents


def _parse_bool(name: str, raw: str) -> bool:
    value = raw.strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    raise ConfigError(f"{name} 값은 true/false 중 하나여야 합니다.")


DEFAULT_ANSWER_MODEL = (
    "ollama:gemma4:31b"  # 로컬 (외부 모델은 external_models_enabled가 켜져야 생성됨)
)
DEFAULT_UPDATE_TIME = "02:00"  # 매일 자동 갱신 시각 (D-29)
DEFAULT_RERANKER = "bge-reranker"  # 검색 화면 재정렬 기본값 (D-35)


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    source_dirs: tuple[Path, ...] = field(default_factory=tuple)
    domain_pack: str = "_template"
    external_models_enabled: bool = False
    domains_dir: Path = REPO_ROOT / "domains"
    embedder: str = ""  # 벡터 검색에 쓸 임베딩 키 (비우면 키워드 검색만)
    answer_model: str = DEFAULT_ANSWER_MODEL  # 답변 모델 "<제공자>:<모델>", "off"면 답변 끔
    # 매일 자동 갱신 시각 (작업 스케줄러 등록 스크립트와 같은 값, 관리 화면 표시용). D-29
    update_time: str = DEFAULT_UPDATE_TIME
    watermark: bool = True  # 쪽 이미지에 열람자·시각 워터마크 (PRD 4.7 [P1])
    # 재정렬 모델 (D-35): bge-reranker / qwen3-reranker, 비우면 끔. 모델 파일이 없으면 자동으로 끔
    reranker: str = DEFAULT_RERANKER
    # 웹 검색 질문 임베딩을 CPU에서 (답변 모델이 GPU에서 밀려나지 않게, 2026-11-30)
    query_embed_cpu: bool = True
    # 검색창 마이크 음성 인식 (D-39): whisper 또는 빈 값·off(끔). 모델 파일이 없으면 자동으로 끔
    stt: str = "whisper"

    def __post_init__(self) -> None:
        data_dir = self.data_dir.resolve()
        source_dirs = tuple(p.resolve() for p in self.source_dirs)
        object.__setattr__(self, "data_dir", data_dir)
        object.__setattr__(self, "source_dirs", source_dirs)

        if _is_within(data_dir, REPO_ROOT):
            raise ConfigError("데이터 폴더는 저장소 밖에 있어야 합니다.")
        for src in source_dirs:
            if _is_within(data_dir, src) or _is_within(src, data_dir):
                raise ConfigError("데이터 폴더와 원본 폴더는 서로 겹칠 수 없습니다.")
        if not self.domain_pack or any(c in self.domain_pack for c in r"/\.:"):
            raise ConfigError("도메인 팩 이름이 올바르지 않습니다.")
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", self.update_time):
            raise ConfigError("자동 갱신 시각은 HH:MM 형식이어야 합니다 (예: 02:00).")


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    """환경 변수에서 설정을 읽는다."""
    env = os.environ if env is None else env

    data_dir_raw = env.get("SATSAT_DATA_DIR", "").strip()
    if not data_dir_raw:
        raise ConfigError("SATSAT_DATA_DIR(데이터 폴더)를 지정해야 합니다.")

    sources_raw = env.get("SATSAT_SOURCE_DIRS", "")
    source_dirs = tuple(Path(p) for p in sources_raw.split(os.pathsep) if p.strip())

    return Settings(
        data_dir=Path(data_dir_raw),
        source_dirs=source_dirs,
        domain_pack=env.get("SATSAT_DOMAIN_PACK", "_template").strip(),
        external_models_enabled=_parse_bool(
            "SATSAT_EXTERNAL_MODELS_ENABLED",
            env.get("SATSAT_EXTERNAL_MODELS_ENABLED", "false"),
        ),
        domains_dir=Path(env.get("SATSAT_DOMAINS_DIR") or REPO_ROOT / "domains"),
        embedder=env.get("SATSAT_EMBEDDER", "").strip(),
        answer_model=env.get("SATSAT_ANSWER_MODEL", "").strip() or DEFAULT_ANSWER_MODEL,
        update_time=env.get("SATSAT_UPDATE_TIME", "").strip() or DEFAULT_UPDATE_TIME,
        watermark=_parse_bool("SATSAT_WATERMARK", env.get("SATSAT_WATERMARK", "true")),
        # 설정이 없으면 bge 재정렬을 켠다. 빈 값이나 off를 주면 끈다
        reranker=env.get("SATSAT_RERANKER", DEFAULT_RERANKER).strip(),
        stt=env.get("SATSAT_STT", "whisper").strip(),
        query_embed_cpu=_parse_bool(
            "SATSAT_QUERY_EMBED_CPU", env.get("SATSAT_QUERY_EMBED_CPU", "true")
        ),
    )
