"""按老版 NScripter 的语义模拟流程块，搜出到达每个结局 / 坏结局的选项路线，作为自动测试的「标准答案」。

由 uv run python tools/project.py build 自动调用。
读 tools/out/report.json 里收录的流程块和场景（convert.py 写的），写 tools/out/routes.json：
  每条路线：起始全局变量、依次要选的选项文字、按顺序经过的流程块和场景、终点。

和 Ren'Py 版完全独立：这里直接解释中文剧本 nscript.zh-CN.txt，不看 convert.py 生成的代码。
自动测试（autotest.py）让 Ren'Py 版按同样的选项跑一遍，比对经过的标签，用来验证转换后的流程和原作一致。
场景（*sNN）只记一下「经过」，不解释正文：场景里只改了片尾曲风格变量，不影响流程。
"""
import json
import os
import re
import sys
from functools import lru_cache
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from inputs import script_path

PROJ = os.environ["TKHM_PROJECT"]
ROOT = os.environ["TKHM_INPUTS"]
Z = script_path(ROOT, "nscript.zh-CN.txt").read_text(encoding="utf-8").split("\n")
rep = json.load(open(f"{PROJ}/tools/out/report.json", encoding="utf-8"))
BLOCKS = set(rep["main_blocks"]) | set(rep["branch_blocks"])
SCENES = set(rep["scenes"])
ENDING = rep["endings"]
LABEL_LINE = {}
for i, l in enumerate(Z):
    m = re.match(r"^\*(\w+)", l)
    if m:
        LABEL_LINE[m.group(1)] = i
NUMALIAS = {}
for l in Z[:600]:
    m = re.match(r"numalias (\w+),(\d+)", l.strip())
    if m:
        NUMALIAS[m.group(1)] = int(m.group(2))


def block_of(lab):
    m = re.match(r"skip(\w+)$", lab)
    return "f" + m.group(1) if m and ("f" + m.group(1)) in LABEL_LINE else lab


def strip_comment(t):
    q = False
    for i, ch in enumerate(t):
        if ch == '"':
            q = not q
        elif ch == ";" and not q:
            return t[:i].rstrip()
    return t


def num(name):
    return int(name) if name.isdigit() else NUMALIAS[name]


@lru_cache(None)
def compiled_expr(expr):
    py = re.sub(r"%(\w+)", lambda m: f"V.get({num(m.group(1))},0)", expr)
    py = py.replace("&&", " and ").replace("||", " or ").replace("<>", "!=")
    py = re.sub(r"(?<![<>=!])=(?!=)", "==", py)
    return compile(py, "<NScripter>", "eval")

def ev(expr, V):
    return eval(compiled_expr(expr), {"V": V})


def future_variables():
    """每个流程标签之后可能用到的变量。保守地计入所有读写、条件跳转及 skip 的落点。"""
    labels = list(LABEL_LINE)
    owner = [None] * len(Z)
    direct, edges = {}, {}
    for k, lab in enumerate(labels):
        a = LABEL_LINE[lab]
        b = LABEL_LINE[labels[k + 1]] if k + 1 < len(labels) else len(Z)
        owner[a:b] = [lab] * (b - a)
    for k, lab in enumerate(labels):
        if block_of(lab) not in BLOCKS:
            continue
        variables, targets = set(), set()
        a = LABEL_LINE[lab]
        b = LABEL_LINE[labels[k + 1]] if k + 1 < len(labels) else len(Z)
        last = ""
        for i in range(a + 1, b):
            line = strip_comment(Z[i].strip())
            if not line:
                continue
            last = line
            variables.update(num(v) for v in re.findall(r"%(\w+)", line))
            targets.update(re.findall(r"\*(\w+)", line))
            for step_size in re.findall(r"\bskip\s+(-?\d+)", line):
                targets.add(owner[i + int(step_size)])
        if k + 1 < len(labels) and not re.match(r'^(goto|return|select|")', last):
            targets.add(labels[k + 1])
        direct[lab], edges[lab] = variables, targets

    # 当菜单再也到不了某个场景时，它的已读位不会影响后续选项。
    changed = True
    while changed:
        changed = False
        for lab, targets in edges.items():
            before = len(direct[lab])
            for target in targets:
                direct[lab].update(direct.get(target, ()))
            changed |= len(direct[lab]) != before
    return direct, owner


FUTURE_VARIABLES, LINE_OWNER = future_variables()


@lru_cache(None)
def menu_variables(targets, stack):
    labels = (*targets, *(LINE_OWNER[pc] for pc in stack))
    return tuple(sorted(set().union(*(FUTURE_VARIABLES.get(lab, ()) for lab in labels))))


def run(pc, V, stack, choices_left, trace, choose):
    """从第 pc 行执行到下一个选项或终点。返回 ("menu", pc_after, options) 或 ("end", 终点)。"""
    steps = 0
    while True:
        steps += 1
        if steps > 200000:
            raise RuntimeError("死循环")
        if pc >= len(Z):
            return ("end", "eof")
        raw = Z[pc]
        s = raw.strip()
        m = re.match(r"^\*(\w+)", s)
        if m:
            lab = m.group(1)
            if re.match(r"f\w+$", lab):
                if lab not in BLOCKS:
                    return ("end", "unavailable:" + lab)
                trace.append(lab)
            pc += 1
            continue
        pc += 1
        if not s or s.startswith(";") or not (raw[:1].isascii() and raw[:1] not in ("", "　")):
            continue
        t = strip_comment(s)
        if t.startswith(("select", "selgosub")):
            body = t.split(None, 1)[1]
            while body.rstrip().endswith(","):
                body += " " + strip_comment(Z[pc].strip())
                pc += 1
            opts = re.findall(r'"([^"]*)"\s*,\s*\*(\w+)', body)
            return ("menu", pc, opts, t.startswith("selgosub"))
        stmts = [x.strip() for x in re.split(r':(?=(?:[^"]*"[^"]*")*[^"]*$)', t) if x.strip()]
        jumped = False
        for st in stmts:
            m = re.match(r"(if|notif)\s+(.+?)\s+((?:goto|gosub|skip|mov|inc|dec|add|sub|return)\b.*)$", st)
            if m:
                c = ev(m.group(2), V)
                if m.group(1) == "notif":
                    c = not c
                if not c:
                    break  # NScripter：条件不成立时同一行后面的语句也不执行
                st = m.group(3).strip()
            r = step(st, pc, V, stack, trace)
            if r is None:
                continue
            if r[0] == "pc":
                pc = r[1]
                jumped = True
                break
            return r
        continue


def goto(lab, trace):
    if lab == "endofplay":
        return ("end", "endofplay")
    if lab in ("title", "title_tochu"):
        return ("end", "title")
    b = block_of(lab)
    if re.match(r"f\w+$", b) and b not in BLOCKS:
        return ("end", "unavailable:" + lab)
    return ("pc", LABEL_LINE[lab])


def step(st, pc, V, stack, trace):
    m = re.match(r"goto\s+\*(\w+)$", st)
    if m:
        return goto(m.group(1), trace)
    m = re.match(r"gosub\s+\*(\w+)$", st)
    if m:
        lab = m.group(1)
        if lab == "regard_update":
            return None
        if lab in SCENES:
            trace.append(lab)
            return None
        stack.append(pc)
        return goto(lab, trace)
    m = re.match(r"skip\s+(-?\d+)$", st)
    if m:
        return ("pc", pc - 1 + int(m.group(1)))
    if st == "return":
        if not stack:
            return ("end", "return-empty")
        return ("pc", stack.pop())
    m = re.match(r"(mov|add|sub)\s+%(\w+)\s*,\s*(.+)$", st)
    if m:
        n, v = num(m.group(2)), ev(m.group(3), V)
        V[n] = {"mov": v, "add": V.get(n, 0) + v, "sub": V.get(n, 0) - v}[m.group(1)]
        return None
    m = re.match(r"(inc|dec)\s+%(\w+)$", st)
    if m:
        n = num(m.group(2))
        V[n] = V.get(n, 0) + (1 if m.group(1) == "inc" else -1)
        return None
    return None  # br、!sd、mov $… 等不影响流程


def term_key(end, trace):
    """终点的名字：结局（+ 结局后的小剧场）、坏结局、未收录线路的出口。"""
    if end != "endofplay":
        return end
    last_end = next((b for b in reversed(trace) if b in ENDING), None)
    last_block = next((b for b in reversed(trace) if re.match(r"f\w+$", b)), None)
    if last_end:
        return "ending:" + ENDING[last_end] + ("+" + last_block if last_block != last_end else "")
    return "badend:" + last_block


def search(init_V, observe=None):
    """深度优先搜索所有选项组合（按 (位置, 变量) 去重）。
    记录每个终点第一次被走到的路线；另外记下「带来新覆盖」的路线，保证测试路线合起来经过每个能走到的块和场景。"""
    found, reached, seen = {}, set(), set()
    covering = []

    def finish(choices, trace, end):
        key = term_key(end, trace)
        new = set(trace) - reached
        if key not in found:
            found[key] = {"choices": choices, "trace": trace, "end": end}
        elif new:
            covering.append({"key": key, "choices": choices, "trace": trace, "end": end})
        reached.update(trace)

    todo = [(LABEL_LINE["f20"], dict(init_V), [], [], [])]
    while todo:
        pc, V, stack, choices, trace = todo.pop()
        r = run(pc, V, stack, None, trace, None)
        # 给游戏内流程图保留每一段实际走到的路径，包括最后会被合并的状态。
        last_node = observe(trace) if observe is not None else None
        if r[0] == "end":
            finish(choices, trace, r[1])
            continue
        _, pc2, opts, is_sub = r
        if is_sub:  # selgosub 只出现在「已读跳过」提示里，默认设置下走不到
            raise RuntimeError(f"意外的 selgosub @ {pc2}")
        variables = menu_variables(tuple(lab for _, lab in opts), tuple(stack))
        # 新覆盖的前缀要保留一条走到终点的测试路线，即使它在这里与旧路线汇合。
        uncovered = frozenset(trace).difference(reached)
        ending = next((lab for lab in reversed(trace) if lab in ENDING), None)
        sig = (pc2, tuple(V.get(n, 0) for n in variables), tuple(stack), last_node, ending, uncovered)
        if sig in seen:
            continue
        seen.add(sig)
        for text, lab in reversed(opts):
            V2, st2 = dict(V), list(stack)
            g = goto(lab, trace)
            if g[0] == "end":
                finish(choices + [text], list(trace), g[1])
                continue
            todo.append((g[1], V2, st2, choices + [text], list(trace)))
    return found, reached, covering


INIT = {210: 1, 211: 1, 215: 2, 216: 1, 217: 1, 218: 1, 219: 1}  # 和 core.rpy 的 CLEAR_FLAGS 一致：近月线已通关
HISUI_CLEARED = {**INIT, num("clear_hisui"): 1, num("clear_hisui_true"): 1, num("cleared"): 3}


if __name__ == "__main__":
    routes = {}
    reached_all = set()
    extra = []
    for state_name, V in [("近月已通关", INIT), ("翡翠线也已通关", HISUI_CLEARED)]:
        found, reached, covering = search(V)
        reached_all |= reached
        for k, v in found.items():
            routes.setdefault(k, {"state": state_name, "init": V, **v})
            extra.append({"state": state_name, "init": V, "key": k, **v})
        extra += [{"state": state_name, "init": V, **c} for c in covering]
    # 只靠「每个终点一条路线」覆盖不到的块，从补充路线里挑：每次挑新覆盖最多的一条
    covered = set().union(*(set(v["trace"]) for v in routes.values()))
    n = 0
    while True:
        best = max(extra, key=lambda c: len(set(c["trace"]) - covered), default=None)
        if not best or not (set(best["trace"]) - covered):
            break
        n += 1
        routes[f"cover{n}:{best['key']}"] = {k: v for k, v in best.items() if k != "key"}
        covered |= set(best["trace"])
    out = {"routes": routes, "covered_by_routes": len(covered & (BLOCKS | SCENES)), "total": len(BLOCKS | SCENES),
           "blocks_never_reached": sorted(BLOCKS - reached_all, key=lambda b: LABEL_LINE[b]),
           "scenes_never_reached": sorted(SCENES - reached_all, key=lambda b: LABEL_LINE[b])}
    json.dump(out, open(f"{PROJ}/tools/out/routes.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    for k, v in sorted(routes.items()):
        print(f"{k:<40} [{v['state']}] 选项 {len(v['choices'])} 次，经过 {len(v['trace'])} 个块/场景")
    print(f"测试路线 {len(routes)} 条，合起来经过 {out['covered_by_routes']} / {out['total']} 个块和场景")
    print("运行时走不到的流程块：", out["blocks_never_reached"])
    print("运行时走不到的场景：", out["scenes_never_reached"])
