"""把老版《月姬》中文剧本按线路转成 Ren'Py：流程（跳转、选项、变量）、场景正文、素材替换、配音、配乐。

用法（在仓库根目录运行）：
  uv run python tools/project.py build

收录范围：从第 1 天（*f20）出发、能走到 --endings 里任一结局的流程块，加上从这些块分出去、只会走到坏结局或结束的分支。
分去其他线路的选项跳到 route_unavailable（core.rpy 里手写），提示「本线路尚未收录」。
以后加线路，只要在 --endings 里加上那条线的结局。结局名见 tools/out/report.json 的 endings。

规范见 docs/build.md。写出：
  game/gen/flow.rpy                流程块（*fNN 和 *skipNN），原样保留跳转和变量
  game/gen/scenes/<sNN>.rpy        每个场景一个文件
  game/gen/helpers.rpy             场景里调用的子程序（目前只有片尾 *ending）
  game/gen/images_auto.rpy         用到的每张图的 image 定义，和老图路径 → 图片名的表 OLD2IMG
  game/gen/audio_auto.rpy          配乐、音效的 define
  game/img/、game/bgm/、game/se/   素材文件
  tools/out/voices.txt             用到的配音 qid（定稿位置见文档第 5 步）
  tools/out/assets.tsv             每张老图的替换结果
  tools/out/report.json            范围、统计、未转换的指令、配音对齐情况
素材替换、立绘对齐和配乐规则见 docs/build.md。
配乐按 data/mappings/bgm_mapping.json 换成重制版；表里空缺的继续用老版。音效一律用老版。
"""
import argparse
import collections
import filecmp
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image

try:
    import pillow_avif  # noqa: F401
except ImportError:
    pass

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from inputs import classic_bgm_ogg, classic_bgm_wav, mapped_asset_path, script_path, se_path, voice_manifest_path

PROJ = os.environ["TKHM_PROJECT"]
ROOT = os.environ["TKHM_INPUTS"]
GAME = os.path.join(PROJ, "game")
GEN = os.path.join(GAME, "gen")
OUT = os.path.join(PROJ, "tools", "out")
ALIGN = os.environ["TKHM_ALIGN"]
CACHE = os.path.join(OUT, "sprite_png")

ap = argparse.ArgumentParser()
ap.add_argument("--endings", required=True)
ap.add_argument("--keep-old", nargs="*", default=[], choices=["bg", "event", "r18", "tachi", "word"])
args = ap.parse_args()
TARGET = args.endings.split(",")

Z = script_path(ROOT, "nscript.zh-CN.txt").read_text(encoding="utf-8").split("\n")
J = script_path(ROOT, "nscript.txt").read_text(encoding="utf-8").split("\n")
# s374 中文把志贵这句的后半截提前了 13 行。保留原行号，让整段字幕和 q12717 一起播放。
def matches(line, digest):
    return hashlib.sha256(line.encode("utf-8")).hexdigest() == digest


if len(Z) >= 117606 and matches(Z[117592], "bc4fe06e8b65247976d538c03d26eb325c786f716f58c9cad04b30e9df4cedbb") and matches(Z[117605], "853aa6cb6435091eba4752d90bf1d0fb7f985c1774340f88847494d685d2e417"):
    Z[117605] += Z[117592].strip()
    Z[117592] = ""
mapping = {e["old"]: e for e in json.load(open(f"{os.environ['TKHM_MAPPINGS']}/mapping.json", encoding="utf-8"))}
bgm_mapping = {e["track"]: e for e in json.load(open(f"{os.environ['TKHM_MAPPINGS']}/bgm_mapping.json", encoding="utf-8"))}
manifest = {}
for l in voice_manifest_path(ROOT).open(encoding="utf-8"):
    r = json.loads(l)
    if not r.get("col"):  # 有 col 的是补配的「同一行里靠后的那句」，行号和前一句相同，只能在 overrides 里按 qid 指定
        manifest[r["line"]] = r["qid"]


def label_ranges(lines):
    labs = [(m.group(1), i) for i, l in enumerate(lines) for m in [re.match(r"^\*(\w+)", l)] if m]
    return {n: (s, labs[k + 1][1] if k + 1 < len(labs) else len(lines)) for k, (n, s) in enumerate(labs)}, [n for n, _ in labs]


ZR, ZORDER = label_ranges(Z)
# 两处中文配乐与日文原版不同。只替换现有行，配音和流程使用的行号才不会变。
# s319 大厅遇到翡翠时原作沿用此前的音乐状态；s425 第十天夜里应在志贵再次开口前停乐。
if "s319" in ZR:
    Z[Z.index("mp3loop m3", *ZR["s319"])] = ""
if "s425" in ZR:
    start, stop = ZR["s425"]
    positions = [i + 1 for i in range(start, stop) if matches(Z[i], "b50d08fa97b0c5a7ecf794f46c05022ac2ec20cb8d40755665b257670b4c19bf")]
    if len(positions) != 1 or Z[positions[0]].strip():
        raise ValueError("s425 音频校正位置已变，请核对输入版本")
    Z[positions[0]] = "playstop"

NUMALIAS = {}
for l in Z[:ZR["start"][0] if "start" in ZR else 600]:
    m = re.match(r"numalias (\w+),(\d+)", l.strip())
    if m:
        NUMALIAS[m.group(1)] = int(m.group(2))


# ---------- 1. 收录范围：流程图 ----------

def strip_comment(t):
    """去掉 ; 注释（引号里的 ; 不算，例如 ":a;image\\..."）。"""
    q = False
    for i, ch in enumerate(t):
        if ch == '"':
            q = not q
        elif ch == ";" and not q:
            return t[:i].rstrip()
    return t


def block_of(lab):
    m = re.match(r"skip(\w+)$", lab)
    return "f" + m.group(1) if m and ("f" + m.group(1)) in ZR else lab


SINK = {"endofplay", "title", "title_tochu", "title2", "gamestart_menu"}
edges = collections.defaultdict(set)
for k, lab in enumerate(ZORDER):
    if lab in SINK or not re.match(r"(f|skip)\w+$", lab):
        continue
    a, b = ZR[lab]
    last = ""
    for i in range(a + 1, b):
        t = strip_comment(Z[i].strip())
        if not t:
            continue
        for m in re.finditer(r"\*(\w+)", t):
            tgt = m.group(1)
            if tgt in ZR and not re.match(r"s\d", tgt) and tgt != "regard_update" and block_of(tgt) != block_of(lab):
                edges[block_of(lab)].add(block_of(tgt))
        last = t
    if last and not re.match(r'^(goto|return|select|")', last) and k + 1 < len(ZORDER):
        nxt = ZORDER[k + 1]
        if block_of(nxt) != block_of(lab):
            edges[block_of(lab)].add(block_of(nxt))

ENDING = {}
for i, l in enumerate(Z):
    m = re.match(r"inc %clear_(\w+_(?:true|good))$", l.strip())
    if m:
        owner = max((ZR[n][0], n) for n in ZORDER if ZR[n][0] <= i)[1]
        ENDING[block_of(owner)] = m.group(1)


def reach(src, E):
    seen, st = set(), list(src)
    while st:
        x = st.pop()
        if x not in seen:
            seen.add(x)
            st += E.get(x, [])
    return seen


rev = collections.defaultdict(set)
for a, bs in edges.items():
    for b in bs:
        rev[b].add(a)
MAIN = {x for x in reach(["f20"], edges) & reach([b for b, e in ENDING.items() if e in TARGET], rev) if re.match(r"f\w+$", x)}
BRANCH = set()
for blk in MAIN:
    for t in edges.get(blk, []):
        if t in MAIN or t in SINK:
            continue
        r = reach([t], edges)
        if not any(x in ENDING for x in r):  # 只会走到坏结局或结束
            BRANCH |= {x for x in r if re.match(r"f\w+$", x)}
BLOCKS = MAIN | BRANCH
FLOW_LABELS = [n for n in ZORDER if re.match(r"(f|skip)\w+$", n) and block_of(n) in BLOCKS]


def calls_in(labs):
    out = []
    for lab in labs:
        a, b = ZR[lab]
        for i in range(a + 1, b):
            t = strip_comment(Z[i].strip())
            for m in re.finditer(r"\*(s\d\w*)\b", t):
                if m.group(1) in ZR and m.group(1) not in out:
                    out.append(m.group(1))
    return out


SCENES = calls_in(FLOW_LABELS)
HELPERS = ["ending"]
HANDWRITTEN = {"left_phase": "phase_left", "right_phase": "phase_right", "endofplay": "endofplay",
               "title": "title_return", "title_tochu": "title_return", "regard_update": None}
EMITTED = set(FLOW_LABELS) | set(SCENES) | set(HELPERS)


# ---------- 2. 配音：中文台词行 → 日文行 → qid ----------

auto_pairs = json.load(open(f"{ALIGN}/auto_pairs.json"))
overrides = {}
for f in sorted(os.listdir(ALIGN)):
    if re.match(r"overrides_\w+\.json$", f):
        for s, mp in json.load(open(f"{ALIGN}/{f}")).items():
            overrides.setdefault(s, {}).update(mp)
VOICE = {}  # 中文行号 → qid
align_stats = collections.Counter()
for s in SCENES:
    pairs = {int(k): v for k, v in auto_pairs.get(s, {}).items()}
    for k, v in overrides.get(s, {}).items():
        pairs[int(k)] = v
    for z, j in pairs.items():
        qid = j if isinstance(j, str) else manifest.get(j)  # overrides 的值是日文行号，或直接写 qid（一行里有几句时）
        if qid:
            VOICE[z] = qid
            align_stats["voiced"] += 1
        else:
            align_stats["no_voice"] += 1
# 一段配音对应好几次点击的台词：sustain.json 写「第一行: 最后一行」，中间每次交互前加 voice sustain，否则一点击就被掐断
SUSTAIN = set()
with open(f"{ALIGN}/within_line.json", encoding="utf-8") as fh:
    WITHIN_LINE = {int(line): record for line, record in json.load(fh).items()}
for mp in json.load(open(f"{ALIGN}/sustain.json")).values():
    for a, b in mp.items():
        SUSTAIN.update(range(int(a) + 1, b + 1))


def looks_spoken(t):
    """像是说出口的台词：以引号开头或以」结尾，而且不只是省略号、破折号。"""
    return bool((t.startswith(("「", "『")) or t.endswith("」")) and re.sub(r"[―ー…‥・、。，．！？!?「」『』\s　〜～—─.\\-]", "", t))


# 原文缺右引号，但配音在本行结束。后面的换立绘应在玩家点击后、下一句开始前执行。
# s329 秋叶回应有彦，s347 秋叶反驳，s535 小剧场第一次连喊三声。
SINGLE_LINE_QUOTES = {56567, 67342, 101310}


# ---------- 3. 素材 ----------

assets = {}
SLOT_X = {"l": 0.25, "c": 0.5, "r": 0.75}


def as_png(path):
    if path.lower().endswith(".png"):
        return path
    os.makedirs(CACHE, exist_ok=True)
    out = os.path.join(CACHE, os.path.basename(path) + ".png")
    if not os.path.exists(out):
        try:
            with Image.open(path) as image:
                image.save(out)
        except Exception:
            if path.lower().endswith(".avif") and shutil.which("sips"):
                subprocess.run(["sips", "-s", "format", "png", path, "--out", out], check=True, capture_output=True)
            else:
                raise
    return out


def head_xanchor(png):
    a = np.array(Image.open(png).convert("RGBA"))[:, :, 3]
    h, w = a.shape
    top = np.where(a.max(1) > 128)[0][0]
    cols = np.where(a[top + int(h * 0.04):top + int(h * 0.10)].max(0) > 128)[0]
    return round((cols[0] + cols[-1]) / 2 / w, 4)


def split_alpha(old_file, out):
    """老版 ":a;" 图：左半彩色 + 右半遮罩（黑色不透明），拆成带透明通道的 PNG。"""
    im = Image.open(old_file).convert("RGB")
    half = im.width // 2
    mask = Image.eval(im.crop((half, 0, half * 2, im.height)).convert("L"), lambda v: 255 - v)
    rgba = im.crop((0, 0, half, im.height)).convert("RGBA")
    rgba.putalpha(mask)
    rgba.save(out)


def norm_path(p):
    return p.replace("\\", "/")


def resolve(old):
    """old 形如 image/bg/bg_06c.jpg，返回 Ren'Py 图片名。"""
    if old in assets:
        return assets[old]["name"]
    parts = old.split("/")
    cat, stem = parts[1], os.path.splitext(parts[-1])[0]
    e = mapping.get(old)
    if e is None:
        raise SystemExit(f"mapping.json 里没有 {old}")
    st = e["status"]
    a = {"old": old, "status": st, "category": cat}
    if cat == "tachi":
        tag, _, attr = stem.partition("_")
        a["name"] = f"{tag} {attr}".strip()
    else:
        a["name"] = f"{ {'event': 'cg'}.get(cat, cat)} {stem}"
    solid = None
    if st == "not_needed":
        m = re.search(r"Solid\('(#[0-9a-fA-F]+)'\)", e.get("why") or "")
        solid = m.group(1) if m else ("#000" if "纯黑" in (e.get("content") or "") else None)
    usable = st in ("mapped", "generated") or (st == "approximate" and cat != "word")  # 文字图的 approximate 要裁精灵图，先用老图
    is_r18 = cat == "event" and "_h" in stem
    keep_old = (cat in args.keep_old and st != "generated") or ("r18" in args.keep_old and is_r18)
    if solid:
        a.update(source="纯色", file=solid)
    elif usable and e.get("remake_files") and not keep_old:
        a.update(source="generated" if st == "generated" else "remake", file=e["remake_files"][0])
    else:
        a.update(source="old", file=e["old_file"])
    for k in ("xalign", "yalign"):
        if k in e:
            a[k] = e[k]
    if len(e.get("remake_files") or []) > 1 and a["source"] in ("remake", "generated"):
        a["note"] = "mapping 给了多张叠加图，只用了第一张"
    assets[old] = a
    return a["name"]


def materialize():
    os.makedirs(f"{GAME}/img", exist_ok=True)
    lines = ["## 由 tools/convert.py 按 asset-mapping/mapping.json 生成，不要手改。", "",
             "init python:",
             "    def tachi(path, xanchor, zoom=0.5, yanchor=0.0, ypos=40):",
             "        return Transform(path, zoom=zoom, xanchor=xanchor, xpos=0.5, yanchor=yanchor, ypos=ypos)",
             "    def fullscreen_old(path):",
             "        return Fixed(Solid('#000'), Transform(path, xysize=(1920, 1080), fit='contain', xalign=0.5, yalign=0.5))",
             ""]
    old2img = {}
    geom = {}  # 立绘名 → [缩放后的宽度（像素）, xanchor]，core.rpy 的 slot() 用来防止左右两侧的立绘超出屏幕
    for old, a in sorted(assets.items(), key=lambda kv: kv[1]["name"]):
        label = f"# {old.split('/', 1)[1]} {a['status']} → {a['source']}"
        old2img[old] = a["name"]
        if a["source"] == "纯色":
            lines.append(f'image {a["name"]} = Solid("{a["file"]}")  {label}')
            continue
        src = str(mapped_asset_path(ROOT, a["file"]))
        alpha_old = a["source"] == "old" and (a["category"] == "tachi" or (a["category"] == "word" and Image.open(src).height < 400))
        if alpha_old:
            dst_name = os.path.splitext(os.path.basename(src))[0] + "_old.png"
            if not os.path.exists(f"{GAME}/img/{dst_name}"):
                split_alpha(src, f"{GAME}/img/{dst_name}")
        else:
            dst_name = os.path.basename(src)
            dst = f"{GAME}/img/{dst_name}"
            if not os.path.exists(dst) or os.path.getmtime(dst) < os.path.getmtime(src):
                shutil.copy2(src, dst)
        a["img"] = f"img/{dst_name}"
        w, h = Image.open(as_png(f"{GAME}/{a['img']}")).size
        a["size"] = f"{w}x{h}"
        if a["category"] == "word" and h < 400:  # 章节标题、日期条：按老版 640×480 坐标放大 2.25 倍，位置由 core.rpy 定
            lines.append(f'image {a["name"]} = Transform("{a["img"]}", zoom=2.25)  {label}')
        elif a["category"] != "tachi":
            if a["source"] == "old" or a["category"] == "word":
                lines.append(f'image {a["name"]} = fullscreen_old("{a["img"]}")  {label}')
            elif "xalign" in a or "yalign" in a:
                cw, ch = (w, min(h, round(w * 9 / 16))) if w * 9 <= h * 16 else (min(w, round(h * 16 / 9)), h)
                cx = round((w - cw) * a.get("xalign", 0.5))
                cy = round((h - ch) * a.get("yalign", 1.0))
                lines.append(f'image {a["name"]} = Transform("{a["img"]}", crop=({cx}, {cy}, {cw}, {ch}), size=(1920, 1080))  {label}')
            else:
                lines.append(f'image {a["name"]} = Transform("{a["img"]}", xysize=(1920, 1080), fit="cover")  {label}')
        else:
            png = as_png(f"{GAME}/{a['img']}")
            x = head_xanchor(png)
            if a["source"] == "old":
                zoom, extra = round(1080 / h, 4), ", yanchor=1.0, ypos=1.0"
            elif w > h:
                zoom, extra = round(900 / h, 4), ", yanchor=1.0, ypos=1.0"
            else:
                # 重制版 _A_ 版缩 0.5、_L_ 版（_A_ 的一半大）不缩。有的 _A_ 版画布被裁短了（最矮 1297），不能按高度判断。
                # 补充素材：红发秋叶和 _A_ 一样高（4149）缩 0.5，其他角色约 2100 高不缩
                f = os.path.basename(a["file"])
                zoom = 0.5 if "_A_" in f else 1.0 if "_L_" in f else (0.5 if h > 3000 else 1.0)
                extra = ""
            a.update(zoom=zoom, xanchor=x)
            geom[a["name"]] = [round(w * zoom), x]
            lines.append(f'image {a["name"]} = tachi("{a["img"]}", {x}, zoom={zoom}{extra})  {label}')
    lines += ["", "define OLD2IMG = " + json.dumps(old2img, ensure_ascii=False),
              "define TACHI_GEOM = " + json.dumps(geom, ensure_ascii=False)]
    return "\n".join(lines) + "\n"


# ---------- 4. 转换语句 ----------

TR = {"nowaitdisp": None, "waitdisp": None}
report = collections.defaultdict(list)
music_used, se_used = set(), set()
COLOR_DEFAULT = "#ffffff"


def esc(t):
    return t.replace("\\", "").replace('"', '\\"').replace("[", "[[").replace("{", "{{")


def var_num(name):
    return int(name) if name.isdigit() else NUMALIAS[name]


def expr(e):
    """NScripter 条件/数值表达式 → Python。"""
    e = e.strip()
    e = re.sub(r"%(\w+)", lambda m: f"gv({var_num(m.group(1))})", e)
    e = re.sub(r"\$(\w+)", lambda m: f"gs({m.group(1)!r})", e)
    e = e.replace("&&", " and ").replace("||", " or ").replace("<>", "!=")
    e = re.sub(r"(?<![<>=!])=(?!=)", "==", e)
    return e


def trans(spec):
    """`%type_crossfade_fst` 之类 → with 语句。"""
    m = re.search(r"%type_(\w+)", spec or "")
    if not m:
        return []
    name = m.group(1)
    if name in TR and TR[name] is None:
        return []
    return [f"with tr_{name}"]


def target(lab, kind):
    """goto/gosub 的目标 → Ren'Py 标签。"""
    if lab in HANDWRITTEN:
        return HANDWRITTEN[lab]
    if lab in EMITTED:
        return lab
    report["unavailable_targets"].append(lab)
    return None


class Unit:
    """一个输出单位（一组连续的 NScripter 标签），负责逐行转换。"""

    def __init__(self, labels, is_scene):
        self.labels = labels
        self.is_scene = is_scene
        self.out = []
        self.slots = {}
        self.color = COLOR_DEFAULT
        self.pending_br = 0
        self.page_h = 0
        self.said = False

    def emit(self, s, ind=1):
        self.out.append("    " * ind + s)

    def page_clear(self):
        self.emit("nvl clear")
        self.page_h = 0
        self.said = False

    def say(self, parts, line_no, page_end, qid=None):
        rows = sum(max(1, math.ceil(len(p) / 40)) for p in parts) + min(self.pending_br, 2)
        h = rows * 45 + 8
        if self.page_h + h > 930 and self.page_h > 0:
            self.page_clear()
            report["auto_page_breaks"].append(line_no)
        text = "\\n".join(self.inline(p) for p in parts)
        if self.pending_br:
            text = "\\n" * min(self.pending_br, 2) + text
            self.pending_br = 0
        if self.color.lower() != COLOR_DEFAULT:
            text = f"{{color={self.color}}}{text}{{/color}}"
        qid = qid or VOICE.get(line_no)
        if qid:
            self.emit(f'voice "voice/{qid}.ogg"')
            voices_used.append(qid)
        elif line_no in SUSTAIN:
            self.emit("voice sustain")
        elif looks_spoken("".join(parts).strip()):
            report["quoted_unvoiced"].append(f"{self.labels[0]} {line_no}")
        self.emit(f'"{text}"')
        self.page_h += h
        self.said = True
        if page_end:
            self.page_clear()

    def inline(self, t):
        t = esc(t)
        # 一长串「……」中间没有换行点（Unicode 换行规则不许在省略号之间断开），最长有 200 多个，会冲出屏幕。每 40 个插一个换行
        t = re.sub(r"…{41,}", lambda m: "\\n".join(m.group(0)[k:k + 40] for k in range(0, len(m.group(0)), 40)), t)
        t = re.sub(r"!w(\d+)", lambda m: f"{{{{w={int(m.group(1)) / 1000:g}}}}}".replace("{{", "{").replace("}}", "}"), t)
        t = re.sub(r"!s\w+|!d\d+", "", t)
        return t

    def show_tachi(self, slot, name, tr):
        tag = name.split()[0]
        for s, t in list(self.slots.items()):
            if t == tag and s != slot:
                del self.slots[s]
        if slot in self.slots and self.slots[slot] != tag:
            self.emit(f"hide {self.slots[slot]}")
        self.slots[slot] = tag
        self.emit(f"show {name}" + ("" if slot == "c" else f' at slot("{slot}", "{name}")'))
        for w in tr:
            self.emit(w)

    def command(self, t, ln, ind=1):
        """转换一条指令。返回 False 表示不认识。"""
        e = lambda s: self.emit(s, ind)
        if t == "\\":
            if not self.said:
                if ln in SUSTAIN:
                    e("voice sustain")
                e("pause")
            self.page_clear() if ind == 1 else e("nvl clear")
            return True
        m = re.match(r'bg\s+(?:"([^"]+)"|(#[0-9a-fA-F]{6})|(black|white))\s*(?:,(.*))?$', t)
        if m:
            self.slots.clear()
            if m.group(1):
                e(f"scene {resolve(norm_path(m.group(1)))}")
            else:
                col = m.group(2) or {"black": "#000000", "white": "#ffffff"}[m.group(3)]
                e(f"scene expression Solid({col!r})")
            for w in trans(m.group(4)):
                e(w)
            return True
        m = re.match(r'ld\s+([lcr])\s*,\s*"(?::\w;)?([^"]+)"\s*(?:,(.*))?$', t)
        if m:
            path = norm_path(m.group(2))
            if "/tachi/" not in path:
                report["unknown"].append(f"{ln}: 非立绘的 ld {t}")
                return True
            self.show_tachi(m.group(1), resolve(path), trans(m.group(3)))
            return True
        m = re.match(r"cl\s+([lcra])\s*(?:,(.*))?$", t)
        if m:
            targets = list(self.slots) if m.group(1) == "a" else [m.group(1)]
            for s in targets:
                if s in self.slots:
                    e(f"hide {self.slots.pop(s)}")
            for w in trans(m.group(2)):
                e(w)
            return True
        m = re.match(r'(?:mp3loop\s+m(\d+)|mp3loop\s+"bgm\\(\d+)\.wav"|play\s+"\*(\d+)")$', t)
        if m:
            n = int(next(g for g in m.groups() if g))
            music_used.add(n)
            e(f"play music track{n:02d}")
            return True
        # 日文原版的 wave / waveloop 共用声道。中文版把多数 waveloop 写成 mp3loop seN。
        m = re.match(r"(mp3loop|waveloop|wave)\s+se(\d+)$", t)
        if m:
            n = int(m.group(2))
            se_used.add(n)
            mode = "noloop" if m.group(1) == "wave" else "loop"
            e(f"play loopse se{n:02d} {mode}")
            return True
        if t in ("stop", "playstop", "mp3stop"):
            e("stop music")
            return True
        if t == "wavestop":
            e("stop loopse")
            return True
        m = re.match(r"(?:!w|waittimer\s+|delay\s+)(%?\w+)(\\?)$", t)
        if m:
            v = m.group(1)
            if ln in SUSTAIN:
                e("voice sustain")
            e(f"pause {int(v) / 1000:g}" if v.isdigit() else f"$ renpy.pause({expr(v)} / 1000.0)")
            if m.group(2):  # 行末 \：停顿后翻页
                self.page_clear() if ind == 1 else e("nvl clear")
            return True
        m = re.match(r"quake([xy])\s+\d+\s*,\s*\d+$", t)
        if m:
            e("with " + ("hpunch" if m.group(1) == "x" else "vpunch"))
            return True
        m = re.match(r"monocro\s+(#[0-9a-fA-F]{6}|off)$", t)
        if m:
            e("show layer master" if m.group(1) == "off" else f'show layer master at mono("{m.group(1)}")')
            return True
        m = re.match(r'mov\s+\$(\w+)\s*,\s*"([^"]*)""?$', t)  # 老版 s429 有一行末尾多了一个引号
        if m:
            val = norm_path(re.sub(r"^:\w;", "", m.group(2)))
            if val.startswith("image/"):
                resolve(val)
            e(f"$ ss({m.group(1)!r}, {val!r})")
            return True
        m = re.match(r"(mov|add|sub)\s+%(\w+)\s*,\s*(.+)$", t)
        if m:
            n, val = var_num(m.group(2)), expr(m.group(3))
            op = {"mov": val, "add": f"gv({n}) + ({val})", "sub": f"gv({n}) - ({val})"}[m.group(1)]
            e(f"$ sv({n}, {op})")
            return True
        m = re.match(r"(inc|dec)\s+%(\w+)$", t)
        if m:
            n = var_num(m.group(2))
            e(f"$ sv({n}, gv({n}) {'+' if m.group(1) == 'inc' else '-'} 1)")
            return True
        m = re.match(r"goto\s+\*(\w+)$", t)
        if m:
            tg = target(m.group(1), "goto")
            e(f"jump {tg}" if tg else f'$ unavailable_from = {m.group(1)!r}')
            if not tg:
                e("jump route_unavailable")
            return True
        m = re.match(r"gosub\s+\*(\w+)$", t)
        if m:
            if m.group(1) == "regard_update":
                return True
            tg = target(m.group(1), "gosub")
            if tg:
                e(f"call {tg}")
            else:
                e(f'$ unavailable_from = {m.group(1)!r}')
                e("jump route_unavailable")
            return True
        m = re.match(r"skip\s+(-?\d+)$", t)
        if m:
            e(f"jump L{ln + int(m.group(1))}")
            return True
        if t == "return":
            e("return")
            return True
        if re.match(r"(!sd|!s\d+|resettimer|print\s+\w+|setwindow\b|setcursor\b|windoweffect\b|textclear$|erasetextwindow\b)", t):
            return True
        return False


def parse_if(t):
    m = re.match(r"(if|notif)\s+(.+?)\s+((?:goto|gosub|skip|mov|inc|dec|add|sub|return)\b.*)$", t)
    if not m:
        return None
    cond = expr(m.group(2))
    return (f"not ({cond})" if m.group(1) == "notif" else cond), m.group(3)


def convert_unit(unit, skip_targets):
    for lab in unit.labels:
        a, b = ZR[lab]
        if unit.out and not re.match(r"\s*(jump|return)\b", unit.out[-1]):
            unit.emit(f"jump {lab}")
        unit.out.append(f"label {lab}:")
        if unit.is_scene and lab == unit.labels[0]:
            unit.page_clear()
        i = a + 1
        while i < b:
            ln = i + 1
            raw = Z[i]
            i += 1
            if ln in skip_targets:
                if not re.match(r"\s*(jump|return)\b", unit.out[-1]):
                    unit.emit(f"jump L{ln}")
                unit.out.append(f"label L{ln}:")
                unit.emit("pass")
            s = raw.strip()
            if not s or s.startswith(";"):
                continue
            is_text = not (raw[:1].isascii() and raw[:1] not in ("", "　")) or (raw[:1] == " " and not s[:1].isascii())
            if s == "\\" or s == "br":
                is_text = False
            if not is_text:
                t = strip_comment(s)
                if t == "br":
                    unit.pending_br += 1
                    continue
                if re.match(r"#[0-9a-fA-F]{6}$", t):
                    unit.color = t
                    continue
                if t.startswith("select") or t.startswith("selgosub"):
                    kind = "jump" if t.startswith("select") else "call"
                    body = t.split(None, 1)[1]
                    while body.rstrip().endswith(",") and i < b:
                        body += " " + strip_comment(Z[i].strip())
                        i += 1
                    opts = re.findall(r'"([^"]*)"\s*,\s*\*(\w+)', body)
                    if unit.page_h > 600:
                        unit.page_clear()
                    unit.emit("menu:")
                    for text, lab2 in opts:
                        unit.emit(f'"{esc(text)}":', 2)
                        tg = target(lab2, kind)
                        if tg:
                            unit.emit(f"{kind} {tg}", 3)
                        else:
                            unit.emit(f"$ unavailable_from = {lab2!r}", 3)
                            unit.emit("jump route_unavailable", 3)
                    unit.said = False
                    continue
                pi = parse_if(t)
                if pi:
                    cond, stmt = pi
                    unit.emit(f"if {cond}:")
                    n0 = len(unit.out)
                    if not unit.command(stmt.strip(), ln, ind=2):
                        report["unknown"].append(f"{ln}: {t}")
                        unit.emit("pass", 2)
                    if len(unit.out) == n0:
                        unit.emit("pass", 2)
                    continue
                for stmt in [x.strip() for x in re.split(r':(?=(?:[^"]*"[^"]*")*[^"]*$)', t) if x.strip()]:
                    if not unit.command(stmt, ln):
                        report["unknown"].append(f"{ln}: {stmt}")
                        unit.emit(f"# 未转换的指令：{stmt[:60]}")
                continue
            # 文本行。跨行台词合并成一次显示
            line_no = ln
            body = raw.rstrip()
            if ln in WITHIN_LINE:
                split = WITHIN_LINE[ln]
                text = body.rstrip("\\")
                length = split["suffix_length"]
                positions = [i for i in range(len(text) - length + 1)
                             if matches(text[i:i + length], split["suffix_sha256"])]
                if len(positions) != 1:
                    raise ValueError(f"中文第 {ln} 行的配音切分位置已变")
                pos = positions[0]
                unit.say([text[:pos]], ln, False)
                unit.say([text[pos:]], ln, body.endswith("\\"), split["qid"])
                align_stats["voiced"] += 1
                continue
            if ln not in SINGLE_LINE_QUOTES and s.startswith(("「", "『")) and not body.endswith("\\") and not body.rstrip().endswith(("」", "』")):
                # 台词没在本行收尾：往下合并文字行，直到出现 」』、翻页符 \、新的一句「、或者除换立绘以外的指令。
                # 换立绘（ld）提前到这句开头；其他指令不吞，留给主循环照常处理。最多合并 10 行。
                parts = [body.rstrip()]
                while i < b and len(parts) < 10:
                    nxt = Z[i]
                    ns = nxt.strip()
                    if (i + 1) in skip_targets:
                        break
                    if not ns or ns.startswith(";"):
                        i += 1
                        continue
                    nascii = nxt[:1].isascii() and nxt[:1] not in ("", "　") and not (nxt[:1] == " " and not ns[:1].isascii())
                    if nascii and ns != "\\":
                        tt = strip_comment(ns)
                        if tt == "br":
                            i += 1
                            continue
                        if re.match(r"ld\s", tt):  # 台词中途换立绘：提前到这句开头
                            unit.command(tt, i + 1)
                            i += 1
                            continue
                        break
                    if ns == "\\" or ns.startswith(("「", "『")) or (i + 1) in VOICE:  # 有自己配音的行单独成句
                        break
                    i += 1
                    parts.append(nxt.rstrip().rstrip("\\").rstrip())
                    body = nxt.rstrip()
                    if body.endswith("\\") or parts[-1].endswith(("」", "』")):
                        break
            else:
                parts = [body.rstrip("\\").rstrip()]
            unit.say(parts, line_no, body.endswith("\\"))
    if not re.match(r"\s*(jump|return)\b", unit.out[-1]):
        k = ZORDER.index(unit.labels[-1])
        nxt = ZORDER[k + 1] if k + 1 < len(ZORDER) else None
        tg = target(nxt, "goto") if nxt else None
        if tg:
            unit.emit(f"jump {tg}")
        else:
            unit.emit(f"$ unavailable_from = {nxt!r}")
            unit.emit("jump route_unavailable")
    return unit.out


def skip_targets_of(labels):
    out = set()
    for lab in labels:
        a, b = ZR[lab]
        for i in range(a + 1, b):
            t = strip_comment(Z[i].strip())
            m = re.search(r"\bskip\s+(-?\d+)$", t)
            if m and not t.startswith("selgosub"):
                out.add(i + 1 + int(m.group(1)))
    return out


voices_used = []
os.makedirs(f"{GEN}/scenes", exist_ok=True)
# 只删旧的 .rpy，保留 .rpyc：Ren'Py 重新编译时靠旧的 .rpyc 沿用语句编号，删了它旧存档就读不进去
for f in os.listdir(f"{GEN}/scenes"):
    if f.endswith(".rpy"):
        os.remove(f"{GEN}/scenes/{f}")
HEAD = "## 由 tools/convert.py 从 tsukihime-2000/script/nscript.zh-CN.txt 生成，不要手改。「#」开头的是老版剧本的演出注释。\n\n"

flow_targets = skip_targets_of(FLOW_LABELS)
flow_lines = convert_unit(Unit(FLOW_LABELS, False), flow_targets)
open(f"{GEN}/flow.rpy", "w", encoding="utf-8").write(HEAD + "\n".join(flow_lines) + "\n")
for s in SCENES:
    lines = convert_unit(Unit([s], True), skip_targets_of([s]))
    open(f"{GEN}/scenes/{s}.rpy", "w", encoding="utf-8").write(HEAD + "\n".join(lines) + "\n")
helper_lines = convert_unit(Unit(HELPERS, True), skip_targets_of(HELPERS))
open(f"{GEN}/helpers.rpy", "w", encoding="utf-8").write(HEAD + "\n".join(helper_lines) + "\n")
# 这次没再生成的场景：它的 .rpyc 要删掉，不然 Ren'Py 会把孤立的 .rpyc 当成脚本继续加载
for f in os.listdir(f"{GEN}/scenes"):
    if f.endswith(".rpyc") and not os.path.exists(f"{GEN}/scenes/{f[:-1]}"):
        os.remove(f"{GEN}/scenes/{f}")

# 章节标题、片尾里会用到的图（core.rpy 按 OLD2IMG 查）也要生成
open(f"{GEN}/images_auto.rpy", "w", encoding="utf-8").write(materialize())


# ---------- 5. 转场遮罩图（core.rpy 的 ImageDissolve 用，白色先变） ----------

def make_rules():
    os.makedirs(f"{GAME}/rules", exist_ok=True)
    w, h, stripe = 1920, 1080, 64
    x = np.arange(w, dtype=float)[None, :].repeat(h, 0)
    y = np.arange(h, dtype=float)[:, None].repeat(w, 1)
    grads = {  # 幕布：整屏从一边扫到另一边；百叶窗：每条 64 像素宽的条带各自从一边扫过
        "curtain_l": 1 - x / w, "curtain_r": x / w, "curtain_t": 1 - y / h, "curtain_b": y / h,
        "shutter_l": 1 - (x % stripe) / stripe, "shutter_r": (x % stripe) / stripe,
        "shutter_t": 1 - (y % stripe) / stripe, "shutter_b": (y % stripe) / stripe}
    for name, g in grads.items():
        p = f"{GAME}/rules/{name}.png"
        if not os.path.exists(p):
            Image.fromarray((g * 255).astype(np.uint8), "L").save(p)


make_rules()


# ---------- 6. 配乐、音效 ----------

def old_track(n):
    """优先使用素材包里预转好的 OGG；仅有老版 WAV 时用 FFmpeg 转码到 tools/out/bgm_old/。"""
    prebuilt = classic_bgm_ogg(ROOT, n)
    if prebuilt is not None:
        return str(prebuilt)
    src = str(classic_bgm_wav(ROOT, n))
    dst = f"{OUT}/bgm_old/track{n:02d}.ogg"
    if not os.path.exists(dst) or os.path.getmtime(dst) < os.path.getmtime(src):
        if not shutil.which("ffmpeg"):
            raise SystemExit("缺 ffmpeg：老版 WAV 配乐需要在本地转码，或使用已预转 OGG 的素材包")
        os.makedirs(f"{OUT}/bgm_old", exist_ok=True)
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", src, "-c:a", "libopus", "-b:a", "128k", dst], check=True)
    return dst


def build_audio():
    os.makedirs(f"{GAME}/bgm", exist_ok=True)
    os.makedirs(f"{GAME}/se", exist_ok=True)
    lines = ["## 由 tools/convert/convert.py 生成，不要手改。配乐按 data/mappings/bgm_mapping.json：有对照的用重制版，空缺的用老版 CD 音轨；音效是老版 WAV。",
             "## trackNN 是老版的曲号，内容可能是重制版的。文件名不改：旧存档记的是文件名，改了读档就没有配乐。", ""]
    for n in sorted(music_used):
        m, path = bgm_mapping[n], f"bgm/track{n:02d}.ogg"
        dst, spec = f"{GAME}/{path}", path
        if m["status"] == "mapped":
            src, lp = str(mapped_asset_path(ROOT, m["remake_files"][0])), m["loop"]
            # 先从头播到循环终点，之后只在两个循环点之间重复（前奏只放一次）
            spec = f"<from 0 to {lp['end'] / lp['rate']:.6f} loop {lp['start'] / lp['rate']:.6f}>{path}"
            note = f"重制版 {m['remake'][0]}「{m['remake_title']}」"
        else:
            src, note = old_track(n), f"老版「{m['old_title']}」"
        # 比内容，不比时间：重制版素材的修改时间可能比原来的老曲文件早
        if not os.path.exists(dst) or not filecmp.cmp(src, dst, shallow=False):
            shutil.copyfile(src, dst)
        lines.append(f'define audio.track{n:02d} = "{spec}"  # {note}')
    for n in sorted(se_used):  # 别名 seN 对应 wave/se_(N+1).wav
        src, dst = str(se_path(ROOT, n)), f"{GAME}/se/se_{n + 1:02d}.wav"
        if not os.path.exists(dst):
            shutil.copy2(src, dst)
        lines.append(f'define audio.se{n:02d} = "se/se_{n + 1:02d}.wav"')
    return "\n".join(lines) + "\n"


open(f"{GEN}/audio_auto.rpy", "w", encoding="utf-8").write(build_audio())


# ---------- 7. 报告 ----------

os.makedirs(OUT, exist_ok=True)
open(f"{OUT}/voices.txt", "w").write("\n".join(sorted(set(voices_used))) + "\n")
cols = ["old", "status", "source", "name", "file", "img", "size", "zoom", "xanchor", "note"]
with open(f"{OUT}/assets.tsv", "w", encoding="utf-8") as fh:
    fh.write("\t".join(cols) + "\n")
    for a in sorted(assets.values(), key=lambda a: a["old"]):
        fh.write("\t".join(str(a.get(c, "")) for c in cols) + "\n")
src_count = collections.Counter(a["source"] for a in assets.values())
rep = {"endings": ENDING, "target": TARGET, "main_blocks": sorted(MAIN, key=lambda x: ZR[x][0]),
       "branch_blocks": sorted(BRANCH, key=lambda x: ZR[x][0]), "scenes": SCENES,
       "unavailable_targets": sorted(set(report["unavailable_targets"])),
       "voices": {"lines_voiced": len(voices_used), "unique_qids": len(set(voices_used)), **align_stats},
       "assets": {"total": len(assets), **src_count}, "music": sorted(music_used),
       "music_source": {n: bgm_mapping[n]["status"] for n in sorted(music_used)}, "se": sorted(se_used),
       "unknown_commands": report["unknown"], "dropped_in_quote": report["dropped_in_quote"], "quoted_unvoiced": report["quoted_unvoiced"],
       "auto_page_breaks": len(report["auto_page_breaks"])}
json.dump(rep, open(f"{OUT}/report.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(f"流程块 {len(MAIN)} + 分支 {len(BRANCH)}，场景 {len(SCENES)}，配音 {len(voices_used)} 句，"
      f"图片 {len(assets)} 张 {dict(src_count)}，配乐 {sorted(music_used)}，音效 {sorted(se_used)}")
print(f"未收录的跳转目标：{rep['unavailable_targets']}")
print(f"未转换的指令 {len(report['unknown'])} 条，台词中途丢弃的指令 {len(report['dropped_in_quote'])} 条，自动翻页 {rep['auto_page_breaks']} 处")
print(f"像台词但没有配音 {len(report['quoted_unvoiced'])} 句（report.json 的 quoted_unvoiced，加线路后逐条看）")
