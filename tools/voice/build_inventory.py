"""从老版剧本提取全部台词，附上画面状态和前后旁白，按剧本顺序切成批次，交给子代理标注。

输出（FULL 目录）：
  inventory.json          全部台词：qid、行号、场景、原文、可朗读文本、立绘、事件图、是否自动判为沉默
  batches/batch_NN.txt    给子代理看的文本格式（已自动判为沉默的不放进去）
"""
import json
import os
import re
import sys

ROOT = sys.argv[1]   # 本地输入根目录
FULL = sys.argv[2]
BATCH = 800

ja = open(f"{ROOT}/tsukihime-2000/script/nscript.txt", encoding="utf-8").read().split("\n")
CMD = re.compile(r"^\s*(;|\*|[a-zA-Z_!#%$~]|select|goto|gosub|return|if|mov|add|sub|cmp|notif|wait|br\b)")


def is_text(line):
    s = line.strip()
    return bool(s) and not CMD.match(s)


def readable(t):
    """去掉引号、换页符等，得到送给 TTS 的文本。"""
    t = t.replace("\\", "").replace("@", "").replace("　", "")
    t = re.sub(r"^[「『]|[」』]$", "", t.strip())
    return t.strip()


def silent(t):
    return not re.sub(r"[―ー…‥・、。！？!?「」『』\s　〜～]", "", t)


# 逐行跟踪画面状态
slots = {"l": None, "c": None, "r": None}
labels = {}
event = None
scene = None
last_comment = ""
quotes = []
i = 0
while i < len(ja):
    line = ja[i]
    s = line.strip()
    m = re.match(r"^\*(s\w+)", s)
    if m:
        scene = m.group(1)
    if s.startswith(";"):
        last_comment = s.lstrip(";").strip()
    m = re.match(r'ld ([lcr]),":a;image\\tachi\\(\w+)\.jpg"', s)
    if m:
        slots[m.group(1)] = m.group(2)
        c = last_comment.split("=", 1)[1] if "=" in last_comment else last_comment
        labels[m.group(2)] = c.split("<")[0].strip()[:40]
    m = re.match(r"cl ([lcra])", s)
    if m:
        for k in (slots if m.group(1) == "a" else [m.group(1)]):
            slots[k] = None
    m = re.match(r'bg "image\\(\w+)\\(\w+)\.jpg"', s)
    if m:
        slots = {k: None for k in slots}
        event = f"{m.group(2)}（{last_comment.split('<')[0][:30]}）" if m.group(1) == "event" else None

    opener = s[:1]
    if opener in ("「", "『") and (opener == "「" or not line.startswith(("　", " "))):
        close = "」" if opener == "「" else "』"
        buf, depth, end, j = "", 0, None, i
        while j < len(ja) and j < i + 15:
            if j > i and not is_text(ja[j]):  # 台词中途换立绘等指令行，跳过
                j += 1
                continue
            seg = ja[j].strip() if j > i else s
            for k, ch in enumerate(seg):
                if ch == opener:
                    depth += 1
                elif ch == close:
                    depth -= 1
                    if depth == 0:
                        end = (j, k)
                        break
            if end:
                buf += seg[:end[1] + 1]
                break
            buf += seg.rstrip("\\")
            j += 1
        if end and (opener == "「" or buf.endswith("』")):
            # 只留旁白（前一句台词在上一条记录里已经有了）
            prev = [ja[k].strip().rstrip("\\") for k in range(max(0, i - 8), i)
                    if is_text(ja[k]) and not ja[k].strip().startswith(("「", "『"))][-1:]
            nxt = [ja[k].strip().rstrip("\\") for k in range(end[0] + 1, min(len(ja), end[0] + 8)) if is_text(ja[k])][:1]
            if end[0] < len(ja) and ja[end[0]].strip()[end[1] + 1:].strip().rstrip("\\"):
                nxt = [ja[end[0]].strip()[end[1] + 1:].strip().rstrip("\\")] + nxt
            sprites = {k: v for k, v in slots.items() if v}
            quotes.append({"qid": f"q{len(quotes):05d}", "line": i + 1, "end_line": end[0] + 1, "scene": scene,
                           "raw": buf, "text": readable(buf), "auto_silent": silent(buf),
                           "sprites": sprites, "sprite_labels": {v: labels.get(v, "") for v in sprites.values()},
                           "event": event, "prev": [p[:60] for p in prev], "next": [n[:60] for n in nxt[:1]]})
            i = end[0] + 1
            continue
    i += 1

json.dump(quotes, open(f"{FULL}/inventory.json", "w", encoding="utf-8"), ensure_ascii=False, indent=0)
todo = [q for q in quotes if not q["auto_silent"]]
os.makedirs(f"{FULL}/batches", exist_ok=True)
for b in range(0, len(todo), BATCH):
    out = []
    shown = set()  # 同一行旁白只显示一次
    for q in todo[b:b + BATCH]:
        spr = " ".join(f"{k}:{v}({q['sprite_labels'][v]})" for k, v in q["sprites"].items()) or "-"
        out.append(f"#{q['qid']} L{q['line']} {q['scene']} | 立绘 {spr} | 事件图 {q['event'] or '-'}")
        for p in q["prev"]:
            if p not in shown:
                out.append(f"  前: {p}")
                shown.add(p)
        out.append(f"  {q['raw']}")
        for n in q["next"]:
            if n not in shown and not n.startswith(("「", "『")):
                out.append(f"  后: {n}")
                shown.add(n)
    open(f"{FULL}/batches/batch_{b // BATCH:02d}.txt", "w", encoding="utf-8").write("\n".join(out) + "\n")
print("quotes", len(quotes), "auto_silent", sum(q["auto_silent"] for q in quotes), "to_label", len(todo),
      "batches", (len(todo) + BATCH - 1) // BATCH)
