"""사진 장면 지시문 (FLUX). 모든 장면에 공통 문구를 붙인다.

시험 생성에서 배운 것 (2026-11-27):
- '민방위복'을 그대로 쓰면 군복·외국 국기 견장을 그린다 → 무늬 없는 겨자색 점퍼로 풀어 쓴다.
- 홍수 장면에 야자수가 나온다 → 온대 한국 도시를 구체적으로(아파트 단지·편의점 없는 골목).
- 글자는 한자·엉터리 한글로 나와 중국 느낌이 난다 → 간판·현수막·화면 글자가 생길 장면을 피한다.
- FLUX schnell은 부정 지시를 못 알아듣고 오히려 그린다('no flags' → 깃발) → 있는 것만 묘사.
- 여럿이 앉은 단체 사진은 몸이 섞인다(남자 상체+치마) → 서 있는 4~6명, 상반신 위주.
- 'Korean'만 쓰면 중국풍 얼굴·건물이 나온다 → 서울의 현대 사무실·아파트 단지·보도사진 문체.
- 민방위복은 연한 노란색·상아색. 'mustard'는 너무 진하다. 옷을 주어로 쓰면 사람 없는 점퍼가 서 있다.
- 노점·골목 축제는 등롱·한자 간판(중국풍) → 간판 없는 한강 공원·지하철 출구로.
"""

from __future__ import annotations

# 재난 근무복: 사용자가 보여 준 보도사진의 옷 (2026-11-27). 무늬·견장·마크 없음.
# 색: 한국 민방위복은 연한 노란색·상아색 (사용자 확인 2026-11-27). 겨자색·진한 노랑이면 다르다.
# 점퍼만 사람 없이 서 있는 그림이 잦다 → '사람마다 입고 있다'로 쓰고 머리·얼굴을 함께 묘사
JACKET = (
    "a plain long-sleeved zip-up work jacket in a very pale soft yellow, a light cream-ivory "
    "yellow like butter or vanilla, low saturation pastel tone, with a stand-up collar and two "
    "plain chest pockets, over a white shirt and dark tie; every jacket is worn by a real person "
    "with a visible head and face"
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
    # 분기 차담회: 카페마다 분위기·계절 옷차림이 달라야 한다 (2026-11-30). 서 있는 단체 + 탁자 위
    "cafe_river_group": (
        "smartphone snapshot of {n} South Korean office workers in summer short-sleeved shirts and "
        "light blouses standing side by side in front of a huge glass window of a modern riverside "
        "cafe in Seoul, the Han River and a long bridge visible outside, upper bodies visible, "
        "smiling at the camera, bright summer afternoon"
    ),
    "cafe_river_table": (
        "overhead smartphone photo of a white marble cafe table with two bowls of Korean patbingsu "
        "shaved ice topped with red beans and mango, iced americanos, hands of coworkers holding "
        "spoons, summer daylight from a big window"
    ),
    "cafe_book_group": (
        "smartphone snapshot of {n} South Korean office workers in autumn knit cardigans and trench "
        "coats standing in a row in a cozy book cafe, tall dark wooden bookshelves behind them full "
        "of books with plain solid-colored spines, warm yellow pendant lights, upper bodies visible, "
        "smiling at the camera"
    ),
    "cafe_book_table": (
        "overhead smartphone photo of a dark wooden cafe table with hot lattes with latte art, "
        "slices of castella sponge cake, a few closed hardcover books with plain covers, hands of "
        "coworkers holding mugs, warm lamp light, autumn"
    ),
    "cafe_bakery_group": (
        "smartphone snapshot of {n} South Korean office workers in winter padded coats, wool coats "
        "and scarves standing side by side in a bright bakery cafe with exposed grey concrete walls "
        "and tall windows, wooden trays of bread on a counter behind them, upper bodies visible, "
        "smiling at the camera, winter daylight"
    ),
    "cafe_bakery_table": (
        "overhead smartphone photo of a grey concrete cafe table with hot americanos in white mugs, "
        "croissants and salt butter rolls on a wooden board, hands of coworkers in knit sleeves, "
        "soft winter window light"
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
    "wildfire_far": (  # 전체판용: 앞쪽에 사람 얼굴이 끼어드는 것을 막음
        "large forest fire on a pine-covered mountain ridge in Korea, thick white and grey smoke, "
        "a firefighting helicopter carrying a water bucket, orange flames, landscape photo taken "
        "from across a wide empty valley, nobody in the frame"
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
    "typhoon_coast": (
        "huge storm waves crashing over a seawall in a small Korean fishing harbor during a typhoon, "
        "fishing boats tied up, dark sky, heavy rain, wind-bent trees, landscape photo from a hill "
        "above the harbor, nobody in the frame"
    ),
    "typhoon_damage": (
        "aftermath of a typhoon in a Korean coastal town, fallen roadside trees, torn metal roofs, "
        "workers in work clothes and helmets clearing debris, utility crew repairing power lines, "
        "overcast"
    ),
    "snow_village": (
        "rural Korean mountain village buried in deep snow, low houses with snow-covered roofs, "
        "a snowplow truck clearing a narrow road, workers with shovels, grey winter sky"
    ),
    "snow_greenhouse": (
        "collapsed plastic greenhouses under heavy snow in a Korean farming area, bent metal frames, "
        "farmers in winter jackets checking the damage, winter morning"
    ),
    "heat_shelter": (
        "community cooling center inside a Korean neighborhood senior center, elderly residents "
        "sitting on floor cushions and chairs, electric fans and an air conditioner, water bottles, "
        "summer afternoon, candid"
    ),
    "heat_street": (
        "scorching summer day on a Seoul street crosswalk, shade tent by the crosswalk, pedestrians "
        "with parasols and hand fans, heat haze over asphalt, a water-spraying truck"
    ),
    "quake_damage": (
        "cracked exterior wall and fallen roof tiles of an older low-rise building in a Korean town "
        "after a moderate earthquake, debris on the sidewalk, safety tape"
    ),
    "quake_inspection": (
        "Korean building safety inspectors in work jackets and helmets examining cracks in a school "
        "building wall with a flashlight and tablet, daytime"
    ),
    "chem_response": (
        "hazmat responders in full yellow chemical protective suits and gas masks at a large "
        "industrial complex in Korea, fire trucks and a decontamination tent, white vapor, seen "
        "from a distance"
    ),
    "chem_decon": (
        "decontamination station with an inflatable shower tent, responders in protective suits "
        "spraying water, emergency vehicles, industrial tanks in the background"
    ),
    # 축제 장면: 노점·골목은 등롱·한자 간판을 그려 중국풍이 된다 → 간판 없는 한강 공원·지하철 출구
    "crowd_festival": (
        "huge crowd sitting on picnic mats on the grass of a Han River park in Seoul at dusk "
        "waiting for a fireworks festival, modern high-rise apartments across the river, safety "
        "staff in reflective vests walking along a cleared path, wide shot from high above"
    ),
    "crowd_control": (
        "police officers in reflective vests guiding a dense crowd up the wide stairs of a modern "
        "Seoul subway station exit at night after a fireworks festival, metal barriers forming "
        "one-way lanes, plain concrete and glass surroundings"
    ),
    "award_ceremony": (
        "award ceremony in a large government auditorium, a South Korean official in a navy suit "
        "receiving a plaque on stage, applauding audience seen from behind, stage lights"
    ),
    "small_meeting": (
        "about ten South Korean civil servants in {office_wear} seated around a meeting table in a "
        "small conference room, one person presenting slides on a wall screen showing a bar chart, "
        "candid, seen from the side"
    ),
    "townhall": (
        "town hall meeting in a modern auditorium, a speaker at a lectern seen from the back of the "
        "room, rows of seated employees seen from behind, large blank projection screen, wide shot"
    ),
}


def prompt(scene: str, **kw: object) -> str:
    return f"{SCENES[scene].format(jacket=JACKET, office_wear=OFFICE_WEAR, **kw)}, {COMMON}"
