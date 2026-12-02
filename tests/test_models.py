"""모델 어댑터 테스트: Ollama(가짜 서버), 루프백 제한, 외부 어댑터 비활성 (PRD 완료 기준 11)."""

from __future__ import annotations

import numpy as np
import pytest
from tests.fakes import FakeOllama

from satsat.config import Settings
from satsat.models import (
    ExternalModelsDisabledError,
    ModelError,
    OllamaChat,
    OllamaClient,
    OllamaEmbedder,
    make_chat,
    make_embedder,
)


@pytest.fixture
def ollama():
    with FakeOllama(("bge-m3:latest", "qwen3-embedding:4b")) as srv:
        yield srv


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(data_dir=tmp_path / "data")


@pytest.mark.parametrize(
    "url",
    ["http://10.0.0.5:11434", "http://example.com:11434", "https://127.0.0.1:11434", "ftp://x"],
)
def test_client_only_allows_loopback_http(url: str) -> None:
    with pytest.raises(ModelError, match="이 PC"):
        OllamaClient(url)


def test_embedder_normalizes_batches_and_records_version(ollama) -> None:
    emb = OllamaEmbedder("bge-m3", client=OllamaClient(ollama.url), batch_size=2)
    assert emb.version == "0123456789ab" and emb.dim == 3 and emb.model_id == "ollama:bge-m3"
    ollama.requests.clear()
    m = emb.embed_documents(["가", "나다", "라마바"])
    assert m.shape == (3, 3) and m.dtype == np.float32
    assert np.allclose(np.linalg.norm(m, axis=1), 1.0)
    assert [len(b["input"]) for _, b in ollama.requests] == [2, 1]
    assert all(b["truncate"] for _, b in ollama.requests)
    assert emb.embed_documents([]).shape == (0, 3)


def test_query_prompt_only_on_queries(ollama) -> None:
    emb = make_embedder("qwen3-embedding-4b", OllamaClient(ollama.url))
    ollama.requests.clear()
    emb.embed_query("질의")
    emb.embed_documents(["문서"])
    (_, q), (_, d) = ollama.requests
    assert q["input"][0].startswith("Instruct:") and q["input"][0].endswith("Query:질의")
    assert d["input"] == ["문서"]


def test_query_on_cpu_only_for_queries(ollama) -> None:
    """웹 서버: 질문 한 줄만 CPU(num_gpu 0) — 색인의 문서 임베딩은 GPU를 명시해 요청한다.
    명시하지 않으면 웹 서버가 CPU에 올려 둔 모델을 그대로 써 수십 배 느려진다 (2026-12-02)."""
    emb = make_embedder("qwen3-embedding-4b", OllamaClient(ollama.url))
    emb.query_on_cpu = True
    ollama.requests.clear()
    emb.embed_query("질의")
    emb.embed_documents(["문서"])
    (_, q), (_, d) = ollama.requests
    assert q["options"] == {"num_gpu": 0}
    assert d["options"]["num_gpu"] > 0


def test_missing_model_and_errors_hide_input(ollama) -> None:
    client = OllamaClient(ollama.url)
    with pytest.raises(ModelError, match="ollama pull"):
        OllamaEmbedder("없는모델", client=client)
    emb = OllamaEmbedder("bge-m3", client=client)
    ollama.fail_with = 500
    with pytest.raises(ModelError) as e:
        emb.embed_documents(["비밀문장qxz"])
    assert "비밀문장qxz" not in str(e.value) and "500" in str(e.value)


def test_unreachable_server() -> None:
    with pytest.raises(ModelError, match="연결할 수 없습니다"):
        OllamaClient("http://127.0.0.1:9", timeout=2).model_digest("bge-m3")


def test_proxy_env_ignored(ollama, monkeypatch) -> None:
    monkeypatch.setenv("HTTP_PROXY", "http://10.255.255.1:3128")
    monkeypatch.setenv("http_proxy", "http://10.255.255.1:3128")
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    assert OllamaEmbedder("bge-m3", client=OllamaClient(ollama.url, timeout=5)).dim == 3


def test_chat_passes_images_and_schema(ollama, settings) -> None:
    chat = make_chat(settings, "ollama:gemma3:4b", OllamaClient(ollama.url))
    assert isinstance(chat, OllamaChat) and not chat.is_external
    res = chat.generate([{"role": "user", "content": "질문"}], images=[b"img"], schema={"a": 1})
    assert res.text == "답변" and res.usage == {"prompt_eval_count": 5, "eval_count": 2}
    _, body = ollama.requests[-1]
    assert body["messages"][-1]["images"] == ["aW1n"] and body["format"] == {"a": 1}
    assert body["stream"] is False and body["options"]["temperature"] == 0.0


def test_chat_stream_sends_same_settings(ollama, settings) -> None:
    chat = make_chat(settings, "ollama:gemma3:4b", OllamaClient(ollama.url))
    assert (
        "".join(chat.generate_stream([{"role": "user", "content": "질문"}], schema={"a": 1}))
        == "답변"
    )
    _, body = ollama.requests[-1]
    assert body["stream"] is True and body["format"] == {"a": 1}
    assert body["options"] == {"temperature": 0.0, "num_ctx": 16384} and body["think"] is False


@pytest.mark.parametrize("name", ["openai:gpt-x", "anthropic:claude-x"])
def test_external_adapters_disabled_by_default(settings, name: str) -> None:
    assert settings.external_models_enabled is False
    with pytest.raises(ExternalModelsDisabledError):
        make_chat(settings, name)


def test_external_adapters_not_implemented_even_if_enabled(tmp_path) -> None:
    on = Settings(data_dir=tmp_path / "d", external_models_enabled=True)
    chat = make_chat(on, "openai:gpt-x")
    assert chat.is_external
    with pytest.raises(NotImplementedError):
        chat.generate([{"role": "user", "content": "x"}])


def test_bad_names(settings) -> None:
    with pytest.raises(ValueError):
        make_chat(settings, "gemma")
    with pytest.raises(ValueError):
        make_chat(settings, "unknown:model")
    with pytest.raises(KeyError):
        make_embedder("없는키")


def test_keep_alive_sent_to_ollama(ollama) -> None:
    """관리 화면의 AI 모델 대기 시간이 Ollama 요청에 실린다 ('계속'은 -1)."""
    chat = OllamaChat("gemma3:4b", client=OllamaClient(ollama.url))
    chat.generate([{"role": "user", "content": "질문"}])
    assert "keep_alive" not in ollama.requests[-1][1]
    chat.keep_alive = "-1"
    chat.generate([{"role": "user", "content": "질문"}])
    assert ollama.requests[-1][1]["keep_alive"] == -1  # '계속'은 숫자 -1로
    chat.keep_alive = "30m"
    list(chat.generate_stream([{"role": "user", "content": "질문"}]))
    assert ollama.requests[-1][1]["keep_alive"] == "30m"
