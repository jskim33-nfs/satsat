"""AI 글의 수식 표기(LaTeX) → 일반 글자."""

from __future__ import annotations

import pytest

from satsat.extract.textfix import latex_to_text


@pytest.mark.parametrize(
    ("raw", "want"),
    [
        (
            "'발화' $\\rightarrow$ '연소확대' $\\rightarrow$ '피해발생'",
            "'발화' → '연소확대' → '피해발생'",
        ),
        ("두께 $50 \\mu m$ 단면", "두께 50 μm 단면"),
        ("온도 $25^\\circ C$ 와 $300^{\\circ}\\text{C}$", "온도 25°C 와 300°C"),
        ("저항 $10\\,\\Omega$", "저항 10Ω"),
        ("$\\text{CO}_2$ 농도와 $\\text{H}_{2}\\text{O}$", "CO₂ 농도와 H₂O"),
        ("면적 $m^2$, $10^{-3}$", "면적 m², 10⁻³"),
        ("비율 $\\frac{1}{2}$", "비율 1/2"),
        ("$3 \\times 4$ 배열", "3 × 4 배열"),
        ("$\\theta$ 각도", "θ 각도"),
        ("표시 $\\bigcirc$ 와 $\\square$", "표시 ○ 와 □"),
        ("발화 \\rightarrow 연소", "발화 → 연소"),  # $ 없이 쓴 명령
        ("단가 $5와 $10", "단가 $5와 $10"),  # 금액 $는 그대로
        ("전압 $V$와 전류 $I(t)$, 좌표 $(x, y)$", "전압 V와 전류 I(t), 좌표 (x, y)"),
        ("수식 없는 글", "수식 없는 글"),
        ("$\\alpha$-선", "α-선"),
        ("\\(V = IR\\)", "V = IR"),
    ],
)
def test_latex_to_text(raw: str, want: str) -> None:
    assert latex_to_text(raw) == want


def test_no_backslash_left_for_known_commands() -> None:
    s = latex_to_text("$\\mu$ $\\Omega$ $\\rightarrow$ $\\times$ $\\text{mm}$ $\\circ$")
    assert "\\" not in s and "$" not in s and "₩" not in s
