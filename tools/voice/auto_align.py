"""按「两边都有的 bg/ld/cl 指令」把场景切段，段内中日台词句数相同就按顺序配对。"""
import re, json, sys, difflib
import os
base = os.environ["TKHM_INPUTS"].rstrip("/") + "/"
def load(f):
    Z = open(base + "tsukihime-2000/script/" + f, encoding="utf-8").read().split("\n")
    labs = [(m.group(1), i) for i, l in enumerate(Z) for m in [re.match(r"^\*(\w+)", l)] if m]
    return Z, {n: (s, labs[k + 1][1] if k + 1 < len(labs) else len(Z)) for k, (n, s) in enumerate(labs)}
J, jr = load("nscript.txt"); C, cr = load("nscript.zh-CN.txt")
man = {}
for l in open(base + "voice-dubbing/final_manifest.jsonl", encoding="utf-8"):
    r = json.loads(l); man[r["line"]] = r["qid"]
def tokens(Z, r):
    out = []
    for i in range(*r):
        t = Z[i].strip()
        if re.match(r"(bg|ld|cl) ", t): out.append(("A", re.sub(r"\s+", "", t.split(";")[0]), i + 1))
        elif t.startswith("「") or t.startswith("『"): out.append(("Q", t[0], i + 1))
    return out
def align(scene):
    a, b = tokens(J, jr[scene]), tokens(C, cr[scene])
    ka = [x[1] for x in a if x[0] == "A"]; kb = [x[1] for x in b if x[0] == "A"]
    sm = difflib.SequenceMatcher(None, ka, kb, autojunk=False)
    anchors = [(i, j) for blk in sm.get_matching_blocks() for i, j in zip(range(blk.a, blk.a + blk.size), range(blk.b, blk.b + blk.size))]
    # 段边界：匹配上的锚点在各自 token 序列里的位置
    ia = [k for k, x in enumerate(a) if x[0] == "A"]; ib = [k for k, x in enumerate(b) if x[0] == "A"]
    cuts = [(-1, -1)] + [(ia[i], ib[j]) for i, j in anchors] + [(len(a), len(b))]
    pairs, unresolved = {}, []
    for (pa, pb), (qa, qb) in zip(cuts, cuts[1:]):
        sa = [x[2] for x in a[pa + 1:qa] if x[0] == "Q"]
        sb = [x[2] for x in b[pb + 1:qb] if x[0] == "Q"]
        if len(sa) == len(sb):
            pairs.update({zb: ja for ja, zb in zip(sa, sb)})
        else:
            unresolved.append({"zh_lines": sb, "ja_lines": sa})
    return pairs, unresolved
if __name__ == "__main__":
    scenes = json.load(open(sys.argv[1]))
    out, summary = {}, []
    for s in scenes:
        p, u = align(s)
        out[s] = {"pairs": p, "unresolved": u}
        if u: summary.append((s, sum(len(x["zh_lines"]) for x in u), sum(len(x["ja_lines"]) for x in u)))
    json.dump(out, open("align.json", "w"), indent=0)
    print("场景", len(scenes), "有对不齐段落的场景", len(summary))
    for x in summary: print("  ", x)
    tz = sum(len(v["pairs"]) for v in out.values()); print("已配对台词", tz)
