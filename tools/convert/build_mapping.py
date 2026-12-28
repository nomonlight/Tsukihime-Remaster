"""合并各分组的对照结果，校验后生成总表。

用法（从仓库根目录运行）：
    uv run python tools/convert/build_mapping.py external

输入：asset-mapping/parts/*.json（每个分组一个数组，每项一张老版图；bgm.json 例外，每项一首老版配乐）
输出：
    build/mappings/mapping.json                 全部条目，按老版路径排序
    build/mappings/mapping.csv                  同上，表格版，方便筛选
    build/mappings/missing_for_generation.md    需要生成的图（missing + approximate 里写了 gen_prompt 的）
    build/mappings/summary.json                 各类别、各状态的统计
    build/mappings/bgm_mapping.json、.csv       配乐对照，单独一张表（mapping.json 只放图片，读它的脚本都按图片处理）
校验失败的问题会打印出来，并写进 summary.json 的 problems。
"""
import argparse
from pathlib import Path
import collections
import csv
import json
import os
import re
import sys

parser = argparse.ArgumentParser(description="从本地素材来源表重建详细映射")
parser.add_argument("inputs", type=Path)
parser.add_argument("--sync-repo", action="store_true", help="校验无误后同步裁剪表到 data/mappings/")
args = parser.parse_args()
ROOT = str(args.inputs.resolve())
HERE = os.path.join(ROOT, "asset-mapping")
REPO_ROOT = Path(__file__).resolve().parents[2]
OUTPUT = REPO_ROOT / "build/mappings"
OUTPUT.mkdir(parents=True, exist_ok=True)
OLD_ASSETS = os.path.join(ROOT, "tsukihime-2000", "assets")
OLD_BGM = os.path.join(ROOT, "tsukihime-2000", "audio", "cd")
GALLERY = os.path.join(ROOT, "TsukiREbuild", "web", "assets", "gallery.json")
BGM_PART = "bgm.json"
BGM_STATUSES = ("mapped", "missing")
STATUSES = ("mapped", "approximate", "generated", "missing", "not_needed")
# generated/ 里不在 manifest.json 的文件：同一张老图的草稿或变体，以及立绘的底图
EXTRA_DRAFTS = {
    "bg/bg_08a_guidance_room_day.png": "image/bg/bg_08a.jpg",
    "bg/bg_35_kitchen_concept.png": "image/bg/bg_35.jpg",
    "bg/bg_35_kitchen_remake.png": "image/bg/bg_35.jpg",
    "bg/bg_35_paintover.png": "image/bg/bg_35.jpg",
    "tachi/hal_t01_shiki_neutral.png": "image/tachi/hal_t01.jpg",
    "tachi/AKI_A_20_00_N00_red.png": "image/tachi/aki_t01c.jpg",
    "tachi/akiha_red_kimono_front.png": "image/event/aki_e06.jpg",
    "bg/aki_e06_maple_grove_night.png": "image/event/aki_e06.jpg",
    "bg/aki_e06_maple_grove_night_v2.png": "image/event/aki_e06.jpg",
    "event/aki_e06_kimono.png": "image/event/aki_e06.jpg",
    "event/aki_e06_moon_gazing.png": "image/event/aki_e06.jpg",
}


def old_files():
    out = set()
    for dp, _, fs in os.walk(OLD_ASSETS):
        for f in fs:
            rel = os.path.relpath(os.path.join(dp, f), OLD_ASSETS).replace(os.sep, "/")
            if rel.startswith(("image/", "icon/")) and f.lower().endswith((".jpg", ".bmp", ".png")):
                out.add(rel)
    return out


def build_bgm(problems):
    """配乐对照：老版 CD 每轨一条。循环点从重制版曲库取（48kHz 采样数），不手抄。"""
    entries = json.load(open(os.path.join(HERE, "parts", BGM_PART), encoding="utf-8"))
    loops = {t["stream"]: t for t in json.load(open(GALLERY, encoding="utf-8"))["music"]}
    expected = sorted("audio/cd/" + f for f in os.listdir(OLD_BGM) if f.endswith(".wav"))
    if sorted(e.get("old", "") for e in entries) != expected:
        problems.append("配乐：条目和老版 CD 音轨不是一一对应")
    for e in entries:
        old, st = e.get("old", ""), e.get("status")
        remake, files = e.get("remake") or [], e.get("remake_files") or []
        if st not in BGM_STATUSES:
            problems.append(f"配乐状态不合法：{old} → {st}")
        if st == "missing" and (remake or files):
            problems.append(f"配乐 missing 但填了重制版曲目：{old}")
        if st != "mapped":
            continue
        if len(remake) != 1 or len(files) != 1:
            problems.append(f"配乐 mapped 必须正好一首重制版曲目：{old}")
            continue
        if not os.path.exists(os.path.join(ROOT, files[0])):
            problems.append(f"重制版配乐不存在：{old} → {files[0]}")
        if remake[0] not in loops:
            problems.append(f"重制版曲库里没有循环点：{old} → {remake[0]}")
            continue
        t = loops[remake[0]]
        e["loop"] = {"start": t["loopStart"], "end": t["loopEnd"], "rate": 48000}
    entries.sort(key=lambda e: e.get("track", 0))
    json.dump(entries, open(OUTPUT / "bgm_mapping.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    cols = ["track", "old", "old_title", "label", "status", "confidence", "remake", "remake_title", "remake_title_zh",
            "alternatives", "uses_ja", "first_line_ja", "why", "notes"]
    with open(OUTPUT / "bgm_mapping.csv", "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        for e in entries:
            w.writerow([" ".join(e.get(c) or []) if isinstance(e.get(c), list) else (e.get(c) if e.get(c) is not None else "")
                        for c in cols])
    return {"total": len(entries), **collections.Counter(e.get("status") for e in entries)}


def category(old):
    parts = old.split("/")
    if parts[0] == "icon":
        return "icon"
    return parts[1] if len(parts) > 2 else "misc"


def main():
    problems = []
    entries = {}
    part_of = {}
    for fn in sorted(os.listdir(os.path.join(HERE, "parts"))):
        if not fn.endswith(".json") or fn == BGM_PART:
            continue
        part = fn[:-5]
        data = json.load(open(os.path.join(HERE, "parts", fn), encoding="utf-8"))
        if isinstance(data, dict):
            data = data.get("entries") or list(data.values())
        for e in data:
            old = e.get("old", "")
            if old in entries:
                problems.append(f"重复：{old} 同时出现在 {part_of[old]} 和 {part}")
                continue
            e["part"] = part
            entries[old] = e
            part_of[old] = part

    # 补充素材：generated/manifest.json 里 status 为 done 的，改用生成图
    manifest = json.load(open(os.path.join(HERE, "generated", "manifest.json"), encoding="utf-8"))
    for g in manifest:
        e = entries.get(g["old"])
        if g.get("status") != "done" or not g.get("output"):
            continue
        if e is None:
            problems.append(f"补充素材对应的老图不在表里：{g['old']}")
            continue
        if not os.path.exists(os.path.join(ROOT, g["output"])):
            problems.append(f"补充素材文件不存在：{g['old']} → {g['output']}")
            continue
        e["status_before"] = e["status"]
        e["status"] = "generated"
        e["remake"] = [os.path.splitext(os.path.basename(g["output"]))[0]]
        e["remake_files"] = [g["output"]]
        e["generated"] = {"method": g.get("method"), "size": g.get("size"), "note": g.get("note"),
                          "references": g.get("references")}
    # 同一张老图的其他生成稿（草稿、变体），放进备选
    for f, old in EXTRA_DRAFTS.items():
        path = f"asset-mapping/generated/{f}"
        if not os.path.exists(os.path.join(ROOT, path)):
            problems.append(f"补充素材草稿不存在：{path}")
        elif old in entries:
            alts = entries[old].setdefault("alternatives", [])
            if path not in alts:
                alts.append(path)

    expected = old_files()
    for old in sorted(expected - set(entries)):
        problems.append(f"缺条目：{old}")
    for old in sorted(set(entries) - expected):
        problems.append(f"多余条目（老版没有这个文件）：{old}")

    for old, e in entries.items():
        st = e.get("status")
        if st not in STATUSES:
            problems.append(f"状态不合法：{old} → {st}")
        remake = e.get("remake") or []
        files = e.get("remake_files") or []
        if st in ("mapped", "approximate") and not remake:
            problems.append(f"{st} 但没有给重制版图：{old}")
        if st == "missing" and not (e.get("gen_prompt") or "").strip():
            problems.append(f"missing 但没写 gen_prompt：{old}")
        for f in files:
            if not os.path.exists(os.path.join(ROOT, f)):
                problems.append(f"重制版文件不存在：{old} → {f}")
        if len(files) < len(remake):
            problems.append(f"remake_files 比 remake 少：{old}")
        e["category"] = category(old)
        e.setdefault("old_file", "tsukihime-2000/assets/" + old)

    ordered = [entries[k] for k in sorted(entries)]
    json.dump(ordered, open(OUTPUT / "mapping.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    cols = ["old", "category", "label", "status", "confidence", "remake", "alternatives",
            "content", "why", "notes", "gen_prompt", "first_line_ja", "scenes", "part"]
    with open(OUTPUT / "mapping.csv", "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        for e in ordered:
            w.writerow([" ".join(e.get(c) or []) if isinstance(e.get(c), list) else (e.get(c) if e.get(c) is not None else "")
                        for c in cols])

    gen = [e for e in ordered if e["status"] == "missing"
           or (e["status"] == "approximate" and (e.get("gen_prompt") or "").strip())]
    lines = ["# 待生成图片清单", "",
             "重制版里找不到（missing），或只有勉强能用的替代（approximate）、值得重画的老版图片。",
             "每条附老版原图路径和日文剧本行号，生成时可以把原图当参考图。", ""]
    by_cat = collections.defaultdict(list)
    for e in gen:
        by_cat[e["category"]].append(e)
    for cat in sorted(by_cat):
        lines += [f"## {cat}（{len(by_cat[cat])} 张）", ""]
        for e in by_cat[cat]:
            lines.append(f"### `{e['old']}` · {e['status']}")
            if e.get("label"):
                lines.append(f"- 剧本注释：{e['label']}")
            lines.append(f"- 原图：[{e['old_file']}](../{e['old_file']})")
            if e.get("first_line_ja"):
                lines.append(f"- 日文剧本：`tsukihime-2000/script/nscript.txt` 第 {e['first_line_ja']} 行")
            if e.get("content"):
                lines.append(f"- 原图内容：{e['content']}")
            if e.get("remake"):
                lines.append(f"- 目前的替代：{', '.join(e['remake'])}")
            lines.append(f"- 生成描述：{(e.get('gen_prompt') or '').strip()}")
            lines.append("")
    open(OUTPUT / "missing_for_generation.md", "w", encoding="utf-8").write("\n".join(lines))

    stats = collections.defaultdict(collections.Counter)
    for e in ordered:
        stats[e["category"]][e["status"]] += 1
        stats["_total"][e["status"]] += 1
    bgm = build_bgm(problems)
    conf = collections.Counter(e.get("confidence") for e in ordered if e["status"] == "mapped")
    summary = {"total_old_files": len(expected), "entries": len(ordered),
               "by_category": {k: dict(v) for k, v in sorted(stats.items())},
               "mapped_confidence": dict(conf), "to_generate": len(gen), "bgm": bgm, "problems": problems}
    json.dump(summary, open(OUTPUT / "summary.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    print(json.dumps({k: v for k, v in summary.items() if k != "problems"}, ensure_ascii=False, indent=1))
    print(f"问题 {len(problems)} 个")
    for p in problems[:60]:
        print(" -", p)
    if problems:
        return 1
    if args.sync_repo:
        slim = []
        for e in ordered:
            item = {
                "old": e["old"],
                "old_file": e["old_file"],
                "status": e["status"],
                "remake_files": e.get("remake_files") or [],
            }
            if e["status"] == "not_needed":
                m = re.search(r"Solid\('#[0-9a-fA-F]+'\)", e.get("why") or "")
                if m:
                    item["why"] = m.group(0)
                elif "纯黑" in (e.get("content") or ""):
                    item["content"] = "纯黑"
            for k in ("xalign", "yalign"):
                if k in e:
                    item[k] = e[k]
            slim.append(item)
        target = REPO_ROOT / "data/mappings/mapping.json"
        target.write_text(json.dumps(slim, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"已同步精简映射表：{target}（{len(slim)} 条）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
