"""사진 장면 지시문 (FLUX). 모든 장면에 공통 문구를 붙인다.

시험 생성에서 배운 것 (2026-11-27):
- '민방위복'을 그대로 쓰면 군복·외국 국기 견장을 그린다 → 무늬 없는 겨자색 점퍼로 풀어 쓴다.
- 홍수 장면에 야자수가 나온다 → 온대 한국 도시를 구체적으로(아파트 단지·편의점 없는 골목).
- 글자는 한자·엉터리 한글로 나와 중국 느낌이 난다 → 간판·현수막·화면 글자가 생길 장면을 피한다.
- FLUX schnell은 부정 지시를 못 알아듣고 오히려 그린다('no flags' → 깃발) → 있는 것만 묘사.
- 여럿이 앉은 단체 사진은 몸이 섞인다(남자 상체+치마) → 서 있는 4~6명, 상반신 위주.
- 'Korean'만 쓰면 중국풍 얼굴·건물이 나온다 → 서울의 현대 사무실·아파트 단지·보도사진 문체.
"""

from __future__ import annotations

# 재난 근무복: 사용자가 보여 준 보도사진의 옷 (2026-11-27). 무늬·견장·마크 없음.
JACKET = (
    "plain matte mustard-yellow long-sleeved zip-up work jackets with a stand-up collar and two "
    "plain chest pockets, completely plain fabric, worn over white shirts and dark ties"
)

COMMON = (
    "documentary press photo from Seoul, South Korea in the 2020s, ordinary South Korean people "
    "as seen in Korean news photos, natural Korean faces, neat short black hair for men, "
    "shoulder-length or tied-back hair for women, realistic skin, natural colors, sharp focus, "
    "35mm lens"
)

# 한국 공무원 평상 옷차림 (사무실·행사)
OFFICE_WEAR = (
    "typical Korean civil servant clothing: navy or charcoal suits, white or light blue shirts, "
    "knit cardigans, beige slacks, ID badge lanyards around the neck"
)

SCENES = {
    "cafe_group": (
        "smartphone snapshot of {n} young and middle-aged South Korean office workers in smart "
        "casual clothes standing side by side in a bright minimalist Seoul cafe with white walls, "
        "light wood and potted plants, upper bodies visible, smiling at the camera"
    ),
    "cafe_seated": (
        "smartphone photo taken from across the table of {n} South Korean coworkers in "
        "{office_wear}, seated in a row behind one long light-wood cafe table, waist-up view, "
        "the table hides their legs, coffee cups and desserts on the table, laughing and talking, "
        "bright minimalist Seoul cafe with white walls and plants"
    ),
    "cafe_table": (
        "overhead smartphone photo of a light wood cafe table with iced americanos, lattes, "
        "a slice of cheesecake and macarons, hands of coworkers holding cups, bright window light, "
        "minimalist Seoul cafe"
    ),
    "meeting_room": (
        "a few South Korean public officials wearing {jacket}, standing and talking beside a "
        "conference table with laptops and paper documents in a modern government situation room, "
        "large wall screens showing a satellite weather map, cool white lighting, serious mood"
    ),
    "officials_walking": (
        "four middle-aged South Korean government officials wearing {jacket}, walking together "
        "down a clean modern government building corridor with glass walls, holding folders"
    ),
    "wildfire": (
        "large forest fire on a pine-covered mountain ridge on the east coast of Korea, thick white "
        "and grey smoke, a firefighting helicopter carrying a water bucket, orange flames, view from "
        "a distant rural road with power lines"
    ),
    "wildfire_after": (
        "burned pine forest hillside after a wildfire in rural Gangwon-do Korea, blackened trunks "
        "and ash, a few modern Korean country houses with grey and blue metal roofs, overcast "
        "morning, three officials wearing {jacket} standing and inspecting the damage, seen from "
        "a distance"
    ),
    "evac_shelter": (
        "school gymnasium in Korea used as a disaster evacuation shelter, rows of tall cube-shaped "
        "indoor relief tents about two meters high, taller than the adults standing beside them, "
        "each tent a closed square room with fabric walls and a zipped door, narrow aisles between "
        "them, candid moment nobody looking at the camera: an elderly Korean couple in padded "
        "jackets sitting on a mat at the open door of their tent talking quietly, a volunteer in a "
        "vest handing out blankets further down the aisle, relief boxes and bottled water by the "
        "wall, seen from the side at a distance"
    ),
    "flood_underpass": (
        "flooded concrete road underpass in a South Korean city after torrential summer rain, "
        "muddy brown water up to car windows, high-rise apartment complex in the background, "
        "rescue workers in orange uniforms with a rubber boat, overcast, rain"
    ),
    "volunteer_cleanup": (
        "volunteers in work clothes, rubber gloves and rubber boots carrying mud-covered furniture "
        "out of flood-damaged low-rise houses in a Korean residential alley, buckets and shovels, "
        "summer"
    ),
    "site_visit_group": (
        "{n} South Korean civil servants in business casual standing in a row in front of a modern "
        "glass public building, lanyards, daytime, upper bodies visible"
    ),
    "townhall": (
        "town hall meeting in a modern auditorium, a speaker at a lectern seen from the back of the "
        "room, rows of seated employees seen from behind, large blank projection screen, wide shot"
    ),
}


def prompt(scene: str, **kw: object) -> str:
    return f"{SCENES[scene].format(jacket=JACKET, office_wear=OFFICE_WEAR, **kw)}, {COMMON}"
