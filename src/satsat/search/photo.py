"""사진으로 검색 (D-44): 사진 한 장 → 로컬 VLM이 검색어 한 줄로 → 평소 검색.

- 사진은 메모리에서만 다룬다(디스크·로그에 남기지 않음). 받은 사진은 다시 인코딩해 크기를 줄이고
  위치정보 등 메타데이터(EXIF)를 버린 뒤 모델에 넘긴다.
- 검색어를 만드는 것까지만 한다. 검색은 그 글로 평소처럼(키워드·의미·재정렬) —
  그림 설명 조각(D-26)과 사진 속 글자가 맞물린다.
  사용자는 만든 검색어를 보고 고쳐서 다시 찾을 수 있다.
- 분야 안내(무엇을 어떤 말로 부를지)는 도메인 팩 prompts/photo.md. 엔진은 분야를 모른다.
- 외부 모델로는 사진을 보내지 않는다.
"""

from __future__ import annotations

import io
import json
import time
from dataclasses import dataclass

from PIL import Image, ImageOps, UnidentifiedImageError

from satsat.extract.textfix import latex_to_text
from satsat.models.base import ChatModel, ModelError

MAX_EDGE = 1600  # 모델에 넘길 긴 변 (그림 설명과 같은 크기)
MAX_PIXELS = 60_000_000  # 이보다 큰 그림은 열지 않음 (압축 폭탄 방지)
QUERY_MAX = 120  # 만든 검색어 최대 글자 수 (검색창 한도 300 안)
KINDS = ("문서", "장면")

PROMPT = (
    "이 사진을 자료 검색에 쓸 검색어로 바꾸세요. 검색 대상은 "
    "보고서·지침·발표자료·통계표 같은 문서의 쪽들이고, 쪽 안의 글자와 그림 설명으로 찾습니다.\n"
    "- 문서·화면·표·공문을 찍은 사진이면(kind '문서'): 그 문서를 특정할 글자 — 제목, 문서 이름, "
    "기관, 날짜, 차수, 표 제목 — 를 사진에 적힌 그대로 query에 쓰세요.\n"
    "- 물건·현장·현상을 찍은 사진이면(kind '장면'): 무엇이(대상) 어떤 상태인지(모양·손상·현상)를 "
    "명사 중심의 짧은 구로 쓰세요. 사진에 보이는 라벨·표시 글자가 있으면 함께.\n"
    "- 보이지 않는 것, 원인·판정은 추측하지 마세요. 사람 이름·얼굴 특징·전화번호·차량번호 같은 "
    "개인정보는 쓰지 마세요.\n"
    f"- query는 한국어 한 줄, {QUERY_MAX // 2}자 안팎. text에는 사진에서 읽은 중요한 글자"
    "(없으면 빈 문자열).\n"
    'JSON으로만 답하세요: {"kind": "문서" 또는 "장면", "text": "...", "query": "..."}'
)

SCHEMA = {
    "type": "object",
    "properties": {
        "kind": {"type": "string", "enum": list(KINDS)},
        "text": {"type": "string"},
        "query": {"type": "string"},
    },
    "required": ["kind", "query"],
}


class PhotoError(ValueError):
    """사진으로 읽을 수 없는 입력 (화면에 그대로 보여도 되는 문구)."""


@dataclass(frozen=True)
class PhotoQuery:
    query: str
    kind: str  # "문서" | "장면"
    seconds: float


def normalize_photo(data: bytes, *, max_edge: int = MAX_EDGE) -> bytes:
    """받은 사진 → 방향 바로잡고 긴 변 max_edge 이하 JPEG (메타데이터 없음). 메모리에서만."""
    try:
        with Image.open(io.BytesIO(data)) as im:
            if im.width * im.height > MAX_PIXELS:
                raise PhotoError("사진이 너무 큽니다.")
            im = ImageOps.exif_transpose(im)  # 휴대폰 사진의 회전 정보 반영 (그 뒤 정보는 버림)
            im = im.convert("RGB")
            im.thumbnail((max_edge, max_edge))
            out = io.BytesIO()
            im.save(out, "JPEG", quality=90)  # exif를 넘기지 않으므로 위치정보 등은 남지 않는다
            return out.getvalue()
    except PhotoError:
        raise
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as e:
        raise PhotoError("사진을 읽을 수 없습니다.") from e


def _parse(text: str) -> tuple[str, str]:
    """모델 답 → (kind, query). JSON이 깨졌으면 첫 줄을 검색어로."""
    kind, query = "장면", ""
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            query = str(obj.get("query") or "").strip()
            if not query:
                query = str(obj.get("text") or "").strip()
            if obj.get("kind") in KINDS:
                kind = obj["kind"]
    except json.JSONDecodeError:
        query = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    query = " ".join(latex_to_text(query).replace('"', " ").split())
    return kind, query[:QUERY_MAX]


def photo_query(chat: ChatModel, image: bytes, *, pack_hint: str = "") -> PhotoQuery:
    """정리된 사진(normalize_photo) → 검색어. 모델 오류는 ModelError."""
    if chat.is_external:
        raise ModelError("외부 모델로 사진을 보내지 않습니다.")
    prompt = PROMPT + (f"\n\n분야 안내:\n{pack_hint.strip()}" if pack_hint.strip() else "")
    t0 = time.monotonic()
    out = chat.generate([{"role": "user", "content": prompt}], images=[image], schema=SCHEMA)
    kind, query = _parse(out.text)
    if not query:
        raise ModelError("사진에서 검색어를 만들지 못했습니다.")
    return PhotoQuery(query=query, kind=kind, seconds=time.monotonic() - t0)
