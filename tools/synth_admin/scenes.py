"""사진 장면 지시문 (FLUX). 모든 장면에 공통 규칙을 붙인다.

시험 생성에서 배운 것 (2026-11-27):
- '민방위복'을 그대로 쓰면 군복·외국 국기 견장을 그린다 → 양복·노란 안전 점퍼, 군복·국기 금지를 명시.
- 홍수 장면에 야자수가 나온다 → 온대 한국 도시, 야자수 금지.
- 현수막·상자 글자는 엉터리로 나온다 → 글자가 중요한 사진은 문서에서 글자를 따로 얹는다.
"""

from __future__ import annotations

# 재난 근무복: 사용자가 보여 준 보도사진의 옷 (2026-11-27). 형광 연두·반사띠 조끼가 아니다.
JACKET = (
    "identical long-sleeved waist-length blouson-style work jackets in a muted, slightly dull mustard yellow "
    "(like faded khaki-yellow cotton), stand-up collar, front zipper, two chest flap pockets, "
    "worn over white shirts and ties, everyone wearing the same jacket, not bright yellow, "
    "not neon, no reflective stripes, no vests, no long coats, no patches"
)

COMMON = (
    "realistic photograph taken in South Korea, natural colors, Korean people, "
    "no military uniforms, no national flags, no shoulder patches, no readable text"
)

SCENES = {
    "cafe_group": (
        "candid smartphone group photo of about {n} Korean government office workers in business "
        "casual posing together inside a cozy cafe, wooden tables with coffee cups and desserts, "
        "warm afternoon light through large windows, smiling, some making V signs"
    ),
    "meeting_room": (
        "Korean public officials wearing {jacket}, seated around a large conference table with "
        "microphones, nameplates, documents and laptops, wall of monitors showing a regional map "
        "and weather radar, bright office lighting, serious mood"
    ),
    "officials_walking": (
        "group of middle-aged Korean government officials wearing {jacket}, walking together down "
        "a government building corridor holding documents, press photo"
    ),
    "wildfire": (
        "large forest wildfire on a pine-covered mountain ridge, thick smoke, a firefighting "
        "helicopter with a water bucket, orange flames, documentary news photo taken from a distance"
    ),
    "wildfire_after": (
        "burned pine forest hillside after a wildfire, blackened trunks, ash, a few rural houses "
        "with burned roofs, overcast morning, a few officials wearing {jacket} inspecting damage"
    ),
    "evac_shelter": (
        "school gymnasium used as a disaster evacuation shelter, rows of small blue privacy tents, "
        "blankets, boxes of relief supplies and bottled water, elderly residents, volunteers in vests"
    ),
    "flood_underpass": (
        "flooded concrete road underpass in a temperate Korean city after torrential summer rain, "
        "muddy water reaching car roofs, rescue workers in orange uniforms and a rescue boat, "
        "apartment buildings, no palm trees, overcast, rain"
    ),
    "volunteer_cleanup": (
        "volunteers in work clothes and rubber boots removing mud and washing furniture in front of "
        "flood-damaged houses in a Korean neighborhood, buckets and shovels, summer"
    ),
    "site_visit_group": (
        "group photo of about {n} Korean civil servants in business casual standing in front of a "
        "modern public institution building, lanyards, daytime"
    ),
    "townhall": (
        "town hall meeting in a government auditorium, a speaker on stage with a microphone, "
        "about a hundred Korean employees seated, screen showing slides, wide shot"
    ),
}


def prompt(scene: str, **kw: object) -> str:
    return f"{SCENES[scene].format(jacket=JACKET, **kw)}, {COMMON}"
