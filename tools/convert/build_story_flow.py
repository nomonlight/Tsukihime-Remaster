"""Build the in-game scene chart after converting the script.

Entry point: uv run python tools/project.py build
The simulator supplies the edges. Chapter markers and previews come from the
converted scenes and the rendered screenshots in tools/out/shots.
"""
import json
import os
import re
import runpy
from collections import defaultdict
from pathlib import Path

from PIL import Image, ImageOps


PROJECT = Path(os.environ["TKHM_PROJECT"])
GAME = PROJECT / "game"
CHART = GAME / "story_chart"
OUT = PROJECT / "tools" / "out"
CARD_WIDTH, CARD_HEIGHT, ROW_STEP = 80, 45, 62
COLUMN_START, COLUMN_STEP = 128, 87
RESAMPLE = getattr(Image, "Resampling", Image).LANCZOS
PHASE = re.compile(
    r"^    \$ ss\('phasetitle_a', '([^']*)'\)\n"
    r"    \$ ss\('phasetitle_b', '([^']*)'\)\n"
    r"    call phase_(?:left|right)\n", re.M
)
DIALOGUE = re.compile(r'^    ("(?:[^"\\]|\\.)*")$', re.M)
TITLES = {
    "s20": "序章",
    "s21": "直接去教室", "s22": "去看看",
    "s211": "巷子里的声响", "s234": "共通坏结局",
    "f242half": "你喜欢秋叶吗？",
    "s312": "秋叶分支", "s314": "秋叶分支坏结局",
    "s325": "秋叶线", "s303_part2": "秋叶线",
    "s360": "秋叶坏结局 · 隐瞒梦境", "s364": "秋叶坏结局 · 留在宅邸",
    "s501": "秋叶坏结局 · 为了活下去", "s376": "秋叶坏结局 · 立即追赶",
    "s379": "秋叶坏结局 · 拒听四季的话", "s382": "秋叶坏结局 · 遵守约定",
    "s509": "秋叶普通结局 · 放下短刀", "s509_part2": "秋叶普通结局 · 尾声",
    "s383": "最后的选择", "s384": "秋叶普通结局", "s385": "秋叶真结局",
    "s384_part2": "秋叶普通结局 · 尾声", "s385_part2": "秋叶真结局 · 尾声",
    "s386": "翡翠线", "s391": "是否商量", "s396": "翡翠坏结局 · 留在房间",
    "s408": "翡翠的好感", "s409": "最后的呼唤", "s410": "翡翠坏结局 · 好感不足",
    "s412": "翡翠真结局", "s413": "翡翠好结局",
    "s416": "琥珀线", "s425": "进退抉择", "s426": "琥珀坏结局 · 当场动手",
    "s427": "暂且撤退", "s428": "琥珀坏结局 · 从背后动手", "s429": "琥珀真结局",
}

# 原来流程图里的存档槽以流程块命名。这些流程块的第一个场景有同一编号。
LEGACY = {"s" + n for n in (
    "20", "211", "234", "312", "386", "416", "314", "391", "425", "396",
    "408", "426", "427", "410", "409", "428", "429", "412", "413",
)}


def dialogue(source):
    lines = []
    for match in DIALOGUE.finditer(source):
        text = json.loads(match[1])
        text = re.sub(r"\{[^}]*\}", "", text).strip()
        if text and any(c.isalnum() for c in text):
            lines.append(text)
        if len(lines) == 2:
            break
    return "\n".join(lines)[:150]


def chapter(title, date):
    if date.endswith("/pro.jpg"):
        return "序章"
    if date.endswith("/epi.jpg"):
        return "尾声"
    day = re.search(r"/day_(\d+)\.jpg$", date) or re.search(r"_(\d+)[ab]\.jpg$", title)
    return f"第 {int(day[1])} 天" if day else None


def scene_nodes(scene):
    script = (GAME / "gen" / "scenes" / f"{scene}.rpy").read_text(encoding="utf-8")
    markers = list(PHASE.finditer(script))
    before_first_marker = script[:markers[0].start()] if markers else script
    first = markers.pop(0) if markers and not DIALOGUE.search(before_first_marker) else None

    cuts = [(scene, first, first.end() if first else 0)]
    for marker in markers:
        cuts.append((f"{scene}_part{len(cuts) + 1}", marker, marker.end()))

    result = {}
    for index, (node, marker, start) in enumerate(cuts):
        stop = cuts[index + 1][1].start() if index + 1 < len(cuts) else len(script)
        excerpt = dialogue(script[start:stop])
        section = chapter(*marker.groups()) if marker else None
        result[node] = {
            "scene": scene,
            "title": TITLES.get(node) or section or "剧情场景",
            "excerpt": excerpt,
            "chapter": section,
        }
        if index:
            result[node]["phase"] = list(marker.groups())
        if node in LEGACY:
            result[node]["legacy"] = "f" + node[1:]
    return result


def lane(node):
    scene = node.split("_", 1)[0]
    number = int(re.search(r"\d+", scene)[0])
    if (scene in {"s303", "s305", "s312", "s312a", "s314", "s322", "s501", "s509"}
            or 325 <= number <= 385 or 533 <= number <= 542):
        return "akiha"
    if 416 <= number <= 429 or 543 <= number <= 545:
        return "kohaku"
    # 这一段从翡翠线的第 5 天章标题开始，前一段仍在共通剧情。
    if 386 <= number <= 414 or 528 <= number <= 531 or node == "s323_part2":
        return "hisui"
    return "common"


def collect(sim):
    scenes = sim["SCENES"] | {"f242half"}
    nodes, edges = set(), set()

    def observe(trace):
        path = [node for node in trace if node in scenes]
        nodes.update(path)
        edges.update(zip(path, path[1:]))
        return path[-1] if path else None

    first, _, _ = sim["search"](sim["INIT"], observe=observe)
    second, _, _ = sim["search"](sim["HISUI_CLEARED"], observe=observe)
    preferred = {
        node for runs, key in ((first, "ending:akiha_true"), (first, "ending:hisui_true"),
                               (second, "ending:kohaku_true"))
        for node in runs.get(key, {}).get("trace", ()) if node in scenes
    }
    return sorted(nodes), edges, preferred


def chapter_order(title):
    if title == "序章":
        return (0, 0)
    if title == "尾声":
        return (2, 0)
    return (1, int(re.search(r"\d+", title)[0]))


def layout(nodes, edges, preferred):
    parents = defaultdict(set)
    for src, dst in edges:
        parents[dst].add(src)

    # 先沿实际连线给没有标题的节点继承日期。同一天里才累加行号，
    # 不同线路共用当天的起点，下一天从最长一支结束之后开始。
    days = {}
    day_rows = {}
    pending = set(nodes)
    while pending:
        ready = sorted(node for node in pending if parents[node] <= days.keys())
        if not ready:
            raise ValueError(f"流程图存在循环：{sorted(pending)}")
        for node in ready:
            inherited = max((days[parent] for parent in parents[node]), key=chapter_order, default="序章")
            day = nodes[node]["chapter"] or inherited
            if chapter_order(day) < chapter_order(inherited):
                raise ValueError(f"流程图日期逆序：{node} 从 {inherited} 进入 {day}")
            days[node] = day
            day_rows[node] = max(
                (day_rows[parent] + 1 for parent in parents[node] if days[parent] == day),
                default=0,
            )
        pending.difference_update(ready)

    by_day = defaultdict(lambda: defaultdict(list))
    for node in days:
        by_day[days[node]][day_rows[node]].append(node)
    chapter_positions = []
    top = 20
    rank = 0
    for day in sorted(by_day, key=chapter_order):
        chapter_positions.append((top, day))
        top += 34
        for row in sorted(by_day[day]):
            row_nodes = by_day[day][row]
            occupied = set()
            row_nodes.sort(key=lambda node: (nodes[node]["lane"] == "common", node not in preferred, node))
            for node in row_nodes:
                group = nodes[node]["lane"]
                limits, spine = {
                    "common": (range(10), 4), "akiha": (range(4), 1),
                    "hisui": (range(4, 7), 5), "kohaku": (range(7, 10), 8),
                }[group]
                if node in preferred or not parents[node]:
                    desired = spine
                else:
                    incoming = sorted(nodes[parent]["column"] for parent in parents[node])
                    desired = incoming[len(incoming) // 2]
                choices = sorted(limits, key=lambda col: (abs(col - desired), col < desired, col))
                free = [col for col in choices if col not in occupied]
                if not free:
                    raise ValueError(f"流程图 {day} 第 {row + 1} 行位置不足：{row_nodes}")
                column = free[0]
                occupied.add(column)
                nodes[node].update(day=day, column=column, rank=rank,
                                   x=COLUMN_START + column * COLUMN_STEP, y=top)
            top += ROW_STEP
            rank += 1

    return top + 30, chapter_positions


def draw_links(nodes, edges):
    """Turn graph edges into line segments. Long edges run in the card gutters."""
    occupied_rows = defaultdict(set)
    for node in nodes.values():
        occupied_rows[node["column"]].add(node["rank"])
    links = []
    for src, dst in sorted(edges):
        source, target = nodes[src], nodes[dst]
        x0, y0 = source["x"] + CARD_WIDTH // 2, source["y"] + CARD_HEIGHT
        x1, y1 = target["x"] + CARD_WIDTH // 2, target["y"]
        if x0 == x1 and not occupied_rows[source["column"]].intersection(
            range(source["rank"] + 1, target["rank"])
        ):
            points = [(x0, y0), (x1, y1)]
        elif target["rank"] == source["rank"] + 1:
            mid = (y0 + y1) // 2 if source["day"] == target["day"] else y1 - 7
            points = [(x0, y0), (x0, mid), (x1, mid), (x1, y1)]
        else:
            channel = source["x"] + CARD_WIDTH + 5
            points = [(x0, y0), (x0, y0 + 6), (channel, y0 + 6),
                      (channel, y1 - 7), (x1, y1 - 7), (x1, y1)]
        segments = []
        for (x, y), (xx, yy) in zip(points, points[1:]):
            if x != xx or y != yy:
                segments.append((min(x, xx), min(y, yy), abs(x - xx) + 2, abs(y - yy) + 2))
        links.append((src, dst, segments))
    return links


def previews(nodes):
    # 把已有场景实拍图缩小后拼进图集，滚动时只需加载几张纹理。
    size = (320, 180)
    columns, rows = 6, 10
    per_sheet = columns * rows
    sheet = None
    count = 0
    shots_root = Path(os.environ.get("TKHM_SHOTS", OUT / "shots"))
    for node, data in nodes.items():
        shot = next((p for kind in ("picked", "b_tachi", "a_bg") for ext in ("png", "webp")
                     if (p := shots_root / f"{node}_{kind}.{ext}").is_file()), None)
        if not shot:
            continue
        sheet_index, slot = divmod(count, per_sheet)
        path = f"previews-{sheet_index}.webp"
        if slot == 0:
            sheet = Image.new("RGB", (columns * size[0], rows * size[1]))
        x, y = slot % columns * size[0], slot // columns * size[1]
        with Image.open(shot) as image:
            sheet.paste(ImageOps.fit(image.convert("RGB"), size, RESAMPLE), (x, y))
        data["preview"] = (path, x, y, *size)
        count += 1
        if slot == per_sheet - 1:
            sheet.save(CHART / path, quality=81, method=6)
    if count % per_sheet:
        sheet.save(CHART / path, quality=81, method=6)
    return count


def main():
    sim = runpy.run_path(str(Path(__file__).resolve().parents[2] / "tests" / "flow_sim.py"))
    scenes, original_edges, preferred_scenes = collect(sim)

    groups = {}
    nodes = {}
    edges = set()
    preferred = set()
    for scene in scenes:
        parts = scene_nodes(scene) if scene.startswith("s") else {
            scene: {"scene": scene, "title": TITLES[scene], "excerpt": "喜欢。／讨厌。／无法回答。", "chapter": None}
        }
        nodes.update(parts)
        groups[scene] = list(parts)
        edges.update(zip(groups[scene], groups[scene][1:]))
        if scene in preferred_scenes:
            preferred.update(parts)
        for node, data in parts.items():
            data["lane"] = lane(node)
    edges.update((groups[src][-1], groups[dst][0]) for src, dst in original_edges)
    height, chapters = layout(nodes, edges, preferred)
    links = draw_links(nodes, edges)

    CHART.mkdir(exist_ok=True)
    count = previews(nodes)
    data = {"height": height, "card_size": [CARD_WIDTH, CARD_HEIGHT],
            "chapters": chapters, "nodes": nodes, "links": links}
    (CHART / "chart.json").write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"剧情场景 {sum(scene.startswith('s') for scene in scenes)} 个，节点 {len(nodes)} 个，连线 {len(links)} 条，预置缩略图 {count} 张")


if __name__ == "__main__":
    main()
