"""설정 보안 기본값 테스트."""

from pathlib import Path

import pytest

from satsat.config import REPO_ROOT, ConfigError, Settings, load_settings


def test_external_models_disabled_by_default(tmp_path: Path) -> None:
    settings = load_settings({"SATSAT_DATA_DIR": str(tmp_path)})
    assert settings.external_models_enabled is False


def test_external_models_enabled_only_explicitly(tmp_path: Path) -> None:
    env = {"SATSAT_DATA_DIR": str(tmp_path), "SATSAT_EXTERNAL_MODELS_ENABLED": "true"}
    assert load_settings(env).external_models_enabled is True


def test_invalid_bool_rejected(tmp_path: Path) -> None:
    env = {"SATSAT_DATA_DIR": str(tmp_path), "SATSAT_EXTERNAL_MODELS_ENABLED": "maybe"}
    with pytest.raises(ConfigError):
        load_settings(env)


def test_data_dir_required() -> None:
    with pytest.raises(ConfigError):
        load_settings({})


def test_data_dir_inside_repo_rejected() -> None:
    with pytest.raises(ConfigError):
        Settings(data_dir=REPO_ROOT / "data")


def test_data_dir_overlapping_source_rejected(tmp_path: Path) -> None:
    src = tmp_path / "원본"
    with pytest.raises(ConfigError):
        Settings(data_dir=src / "index", source_dirs=(src,))
    with pytest.raises(ConfigError):
        Settings(data_dir=tmp_path, source_dirs=(src,))


@pytest.mark.parametrize("pack", ["", "../x", "a/b", "C:evil"])
def test_bad_domain_pack_rejected(tmp_path: Path, pack: str) -> None:
    with pytest.raises(ConfigError):
        Settings(data_dir=tmp_path, domain_pack=pack)


def test_default_domain_pack_is_neutral(tmp_path: Path) -> None:
    assert load_settings({"SATSAT_DATA_DIR": str(tmp_path)}).domain_pack == "_template"


def test_reranker_on_by_default_and_can_be_turned_off(tmp_path: Path) -> None:
    base = {"SATSAT_DATA_DIR": str(tmp_path)}
    assert load_settings(base).reranker == "bge-reranker"
    assert load_settings({**base, "SATSAT_RERANKER": ""}).reranker == ""
    assert load_settings({**base, "SATSAT_RERANKER": "off"}).reranker == "off"


def test_query_embed_cpu_on_by_default(tmp_path: Path) -> None:
    base = {"SATSAT_DATA_DIR": str(tmp_path)}
    assert load_settings(base).query_embed_cpu is True
    assert load_settings({**base, "SATSAT_QUERY_EMBED_CPU": "false"}).query_embed_cpu is False
