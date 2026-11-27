"""본문 쓰기: 로컬 gemma4가 사실(facts)만 보고 행정 보고서 문체로 절을 쓴다. 결과는 캐시(JSON).

외부 전송 없음 (샅샅의 Ollama 어댑터 = 루프백만). 가상 기관·지역이라 실제 정보가 섞이지 않게
사실에 없는 숫자·고유명사를 만들지 말라고 지시한다.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

SYSTEM = (
    "너는 정부 부처 재난상황관리과의 주무관이다. 내부 행정 문서를 쓴다.\n"
    "- 개조식으로 쓴다: 각 줄을 '○ ' 또는 '  - '로 시작하고 '~함', '~임', '~할 예정' 같은 끝맺음.\n"
    "- 숫자·날짜·사람·지명·기관은 주어진 사실에 있는 것만 쓴다. 새로 지어내지 않는다.\n"
    "- 숫자가 없는 일반적인 행정 흐름(상황판단회의, 관계기관 협조, 현장 확인, 주민 안내 등)은 "
    "실무자답게 자연스럽게 덧붙여도 된다.\n"
    "- 사실을 한 줄씩 나열만 하지 말고 경위·원인·조치·의미를 풀어 쓴다. 같은 숫자를 두 줄 이상 되풀이하지 않는다.\n"
    "- 줄마다 문장 구조와 끝맺음을 다양하게 한다. '  - '로 세부 내용을 달아도 된다.\n"
    "- 가상 기관·가상 지역이다. 실제 지명·기관명을 쓰지 않는다.\n"
    "- 제목·절 제목·머리표(□)는 쓰지 않는다. 본문 줄만 쓴다. 마크다운·수식 기호 금지.\n"
    "- 큰 항목(○) 아래에 세부 항목('  - ')을 2~3개씩 달고, 필요하면 '  ※ ' 참고 줄을 둔다.\n"
    "\n형식 예시 (구조만 참고. 예시의 ○○ 자리 내용·숫자를 가져다 쓰지 말 것):\n"
    "○ ○○ 일대 확산 우려에 따라 관계기관 상황판단회의를 열어 대응 수준 상향을 결정함\n"
    "  - 참석: 소방·경찰·지자체 등 관계기관 / 주관: 상황팀장\n"
    "  - 주요 논의: 야간 확산 대비 인력 재배치, 주민 대피 안내 강화\n"
    "○ 주민 대피 안내는 마을 방송·재난문자·현장 방문을 병행하여 누락이 없도록 함\n"
    "  - 거동이 불편한 주민은 읍면 담당 공무원이 1:1로 이동을 지원\n"
    "  ※ 대피 거부 가구는 사유를 기록하고 2시간 간격으로 재확인\n"
)


class Writer:
    def __init__(self, cache_path: Path, model: str = "gemma4:31b") -> None:
        import sys

        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
        from satsat.models.ollama import OllamaChat

        self.chat = OllamaChat(model, temperature=0.7)
        self.cache_path = cache_path
        self.cache: dict[str, list[str]] = (
            json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}
        )

    def section(self, doc_kind: str, title: str, heading: str, facts: dict, lines: int = 5,
                must: list[str] | None = None) -> list[str]:  # fmt: skip
        """한 절의 본문 줄들. must: 글자 그대로 들어가야 하는 문장 (평가 정답 문구)."""
        req = {"kind": doc_kind, "title": title, "heading": heading, "facts": facts,
               "lines": lines, "must": must or []}  # fmt: skip
        key = hashlib.sha256(
            json.dumps(req, ensure_ascii=False, sort_keys=True).encode()
        ).hexdigest()
        if key in self.cache:
            return self.cache[key]
        user = (
            f"문서 종류: {doc_kind}\n문서 제목: {title}\n이 절의 제목: {heading}\n"
            f"사실: {json.dumps(facts, ensure_ascii=False)}\n"
            f"세부 항목까지 합쳐 {lines}줄 이상으로 이 절의 본문만 써라."
        )
        if must:
            user += "\n다음 문장은 글자 그대로 한 줄로 넣어라: " + " / ".join(must)
        out = self.chat.generate([{"role": "system", "content": SYSTEM},
                                  {"role": "user", "content": user}]).text  # fmt: skip
        got = [re.sub(r"^[#*`\s]+", "", ln).rstrip() for ln in out.splitlines()]
        got = [
            ln if ln.startswith(("○", "-", "  -", "※")) else f"○ {ln}" for ln in got if ln.strip()
        ]
        for m in must or []:  # 모델이 빠뜨리거나 바꾸면 그대로 붙인다 (정답 문구 보장)
            if not any(m in ln for ln in got):
                got.append(f"○ {m}")
        self.cache[key] = got
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.cache_path.write_text(
            json.dumps(self.cache, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        return got
