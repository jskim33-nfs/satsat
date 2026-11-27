"""AI가 쓴 글(그림 설명·OCR 판독)의 수식 표기(LaTeX)를 일반 글자로.

모델이 화살표·단위를 `$\\rightarrow$`, `\\mu m`, `25^\\circ C`, `\\text{mm}`처럼 쓰는 경우가 있다.
- 화면: 맑은 고딕은 역슬래시를 ₩로 그려 `$₩rightarrow$`처럼 보인다.
- 검색: 'μm'·'°C'·'→' 같은 낱말이 원문과 맞지 않는다.
→ 알려진 명령은 기호로, 모르는 명령은 역슬래시만 떼고, 수식 구간의 $ 표시를 없앤다.
"""

from __future__ import annotations

import re

SYMBOLS = {
    # 화살표·관계
    "rightarrow": "→", "to": "→", "leftarrow": "←", "leftrightarrow": "↔",
    "Rightarrow": "⇒", "Leftarrow": "⇐", "Leftrightarrow": "⇔", "uparrow": "↑",
    "downarrow": "↓", "longrightarrow": "→", "mapsto": "→",
    "times": "×", "cdot": "·", "div": "÷", "pm": "±", "mp": "∓",
    "le": "≤", "leq": "≤", "ge": "≥", "geq": "≥", "neq": "≠", "ne": "≠",
    "approx": "≈", "sim": "~", "simeq": "≃", "equiv": "≡", "propto": "∝",
    "infty": "∞", "degree": "°", "circ": "°", "bigcirc": "○", "square": "□",
    "triangle": "△", "bullet": "•", "star": "★", "checkmark": "✓",
    "sum": "Σ", "prod": "Π", "int": "∫", "partial": "∂", "nabla": "∇", "sqrt": "√",
    "percent": "%", "%": "%", "$": "$", "&": "&", "#": "#", "_": "_",
    # 그리스 문자
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε",
    "varepsilon": "ε", "zeta": "ζ", "eta": "η", "theta": "θ", "iota": "ι",
    "kappa": "κ", "lambda": "λ", "mu": "μ", "nu": "ν", "xi": "ξ", "pi": "π",
    "rho": "ρ", "sigma": "σ", "tau": "τ", "upsilon": "υ", "phi": "φ",
    "varphi": "φ", "chi": "χ", "psi": "ψ", "omega": "ω",
    "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ", "Pi": "Π",
    "Sigma": "Σ", "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
}  # fmt: skip
# 내용만 남기는 명령: \text{mm} → mm
_UNWRAP = (
    "text", "textrm", "textbf", "textit", "mathrm", "mathbf", "mathit", "mathsf",
    "operatorname", "hat", "bar", "vec", "tilde", "overline", "underline", "mbox",
)  # fmt: skip
_DROP = ("left", "right", "big", "Big", "bigl", "bigr", "displaystyle", ",", ";", "!", " ", "quad")
_SUP = str.maketrans("0123456789+-", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻")
_SUB = str.maketrans("0123456789+-", "₀₁₂₃₄₅₆₇₈₉₊₋")

_UNWRAP_RE = re.compile(r"\\(?:" + "|".join(_UNWRAP) + r")\s*\{([^{}]*)\}")
_FRAC_RE = re.compile(r"\\[dt]?frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}")
_SQRT_RE = re.compile(r"\\sqrt\s*\{([^{}]*)\}")
_DEG_RE = re.compile(r"\^\s*\{?\s*\\circ\s*\}?")
_SCRIPT_RE = re.compile(r"([\^_])\s*(\{([^{}]*)\}|([0-9+\-]))")
_CMD_RE = re.compile(r"\\([A-Za-z]+|[%$&#_,;! ])( ?)")  # 명령 뒤 공백 하나는 명령의 끝 표시
# 앞뒤를 띄워 쓰는 연산·관계 기호 (명령 뒤 공백을 살린다). 나머지(μ·Ω·° 등)는 붙여 쓴다: \mu m → μm
_SPACED = {
    "rightarrow", "to", "leftarrow", "leftrightarrow", "Rightarrow", "Leftarrow",
    "Leftrightarrow", "longrightarrow", "mapsto", "times", "cdot", "div", "pm", "mp",
    "le", "leq", "ge", "geq", "neq", "ne", "approx", "sim", "simeq", "equiv", "propto",
}  # fmt: skip
_MATH_RE = re.compile(r"\$\$?([^$\n]{1,300}?)\$\$?")
_VARIABLE_RE = re.compile(r"[A-Za-z0-9().,\[\]+\-/= ]{1,40}")  # 한글 없는 짧은 변수·식
_PAREN_RE = re.compile(r"\\\((.{1,300}?)\\\)|\\\[(.{1,300}?)\\\]")


def _script(m: re.Match) -> str:
    body = m.group(3) if m.group(3) is not None else m.group(4)
    table = _SUP if m.group(1) == "^" else _SUB
    if re.fullmatch(r"[0-9+\-]+", body):
        return body.translate(table)
    return body  # 글자 위·아래 첨자는 그냥 이어 쓴다 (예: E_{a} → Ea)


def _convert(s: str) -> str:
    for _ in range(3):  # 중첩된 {…}을 바깥까지
        s = _UNWRAP_RE.sub(r"\1", s)
        s = _FRAC_RE.sub(r"\1/\2", s)
        s = _SQRT_RE.sub(r"√\1", s)
    s = _DEG_RE.sub("°", s)
    s = _SCRIPT_RE.sub(_script, s)

    def cmd(m: re.Match) -> str:
        name, space = m.group(1), m.group(2)
        if name in _DROP:
            return " " if name in (" ", "quad") else ""
        sym = SYMBOLS.get(name, name)  # 모르는 명령은 역슬래시만 뗀다
        return sym + (space if name in _SPACED else "")

    s = _CMD_RE.sub(cmd, s)
    return s.replace("{", "").replace("}", "") if "\\" not in s else s


def latex_to_text(text: str) -> str:
    """수식 구간($…$, \\(…\\), \\[…\\])과 맨 글 속 수식 명령을 일반 글자로."""
    if "\\" not in text and "$" not in text:
        return text

    def math(m: re.Match) -> str:
        inner = m.group(1)
        if re.search(r"[\\^_{}]", inner):
            return _convert(inner).strip()
        if _VARIABLE_RE.fullmatch(inner) and re.search(r"[A-Za-z]", inner):
            return inner.strip()  # $V$, $I(t)$, $x, y$ 같은 변수 표기
        return m.group(0)  # 수식이 아닌 $ (예: 금액 '$5와 $10')는 그대로

    text = _MATH_RE.sub(math, text)
    text = _PAREN_RE.sub(lambda m: _convert(m.group(1) or m.group(2)).strip(), text)
    if "\\" in text:  # $ 없이 쓴 명령 (예: 발화 \rightarrow 연소)
        text = _UNWRAP_RE.sub(r"\1", text)
        text = _DEG_RE.sub("°", text)
        text = re.sub(
            r"\\([A-Za-z]+)",
            lambda m: SYMBOLS.get(m.group(1), m.group(0)) if m.group(1) in SYMBOLS else m.group(0),
            text,
        )
    return re.sub(r"[ \t]{2,}", " ", text)
