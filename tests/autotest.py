"""自动测试：让 Ren'Py 版按 flow_sim.py 算出的选项路线逐条跑完，比对经过的流程块和场景。

通过 tools/project.py test、shots 或 images 运行，可选 --only 和 --jobs。
使用临时游戏副本与独立存档；日志和机器可读汇总在构建目录 tools/out/autotest*。

每条路线检查：
  1. 跑完没有运行时报错，走到了 endofplay（或「本线路尚未收录」后再到 endofplay）；
  2. 依次经过的流程块（fNN）和场景（sNN）和 flow_sim.py 按原作语义算出的完全一致；
  3. 每句台词的配音文件都存在；
  4. 结局路线跑完后，通关标记（%clear_*）记上了。
另外跑一条「接力」路线：先从近月已通关的状态通关翡翠线，再拿跑完后的全局变量去走琥珀线，验证解锁条件。

测试和正式数据彻底隔离（插件会改通关标记、转场设置，只靠 --savedir 挡不住）：
  - 开发版先把 game/（不含 saves、cache）复制到临时目录，在副本里跑，所以写不到 game/saves；
  - 所有测试进程用临时 HOME，所以写不到 ~/Library/RenPy（compile 也会读写那里）。
每个超时的子进程由测试器按进程句柄结束。
"""
import argparse
import concurrent.futures as cf
import glob
import json
import os
import re
import plistlib
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

PROJ = os.environ["TKHM_PROJECT"]
ROOT = os.environ["TKHM_INPUTS"]
RENPY = os.environ["TKHM_ENGINE"]
OUTD = f"{PROJ}/tools/out/autotest"
CLEAR = {"akiha_true": 220, "akiha_good": 221, "kohaku_true": 222, "hisui_true": 224, "hisui_good": 225}

ap = argparse.ArgumentParser()
ap.add_argument("--only", default="")
ap.add_argument("--jobs", type=int, default=4)
ap.add_argument("--timeout", type=int, default=900)
ap.add_argument("--mode", default="trace", choices=["trace", "shots", "images"])
ap.add_argument("--app", type=Path, help="测试已解压的 macOS 应用；测试器先复制整份应用")
args = ap.parse_args()

SANDBOX = tempfile.mkdtemp(prefix="tkhm_autotest_")
TEST_HOME = f"{SANDBOX}/home"
os.makedirs(f"{TEST_HOME}/Library/RenPy", exist_ok=True)
os.makedirs(f"{TEST_HOME}/.renpy", exist_ok=True)
GAMEBASE = f"{SANDBOX}/proj"  # 实际启动、放测试插件的工程目录：开发版是临时副本
LAUNCH = []
if args.app:
    app = Path(SANDBOX) / args.app.name
    shutil.copytree(args.app, app, symlinks=True, ignore=shutil.ignore_patterns("saves", "cache"))
    with (app / "Contents/Info.plist").open("rb") as f:
        executable = plistlib.load(f)["CFBundleExecutable"]
    RENPY = str(app / "Contents/MacOS" / executable)
    GAMEBASE = str(app / "Contents/Resources/autorun")
    OUTD += "_app"
    if sys.platform == "darwin" and (
        os.uname().machine == "arm64"
        or subprocess.run(["sysctl", "-n", "sysctl.proc_translated"], capture_output=True, text=True).stdout.strip() == "1"
    ):
        LAUNCH = ["arch", "-arm64"]
if args.mode != "trace":
    OUTD += "_" + args.mode

HARNESS = f"{GAMEBASE}/game/zz_autotest.rpy"
routes = json.load(open(f"{PROJ}/tools/out/routes.json", encoding="utf-8"))["routes"]
os.makedirs(OUTD, exist_ok=True)
for f in glob.glob(f"{OUTD}/*"):
    os.remove(f)
SHOTS = f"{PROJ}/tools/out/shots"
if args.mode == "shots":
    shutil.rmtree(SHOTS, ignore_errors=True)
    os.makedirs(SHOTS)


def run_route(name, init_gv, choices):
    safe = re.sub(r"[^\w+-]", "_", name)
    plan = {"init_gv": init_gv, "choices": choices, "log": f"{OUTD}/{safe}.log", "mode": args.mode, "shots_dir": SHOTS}
    plan_path = f"{OUTD}/{safe}.plan.json"
    json.dump(plan, open(plan_path, "w", encoding="utf-8"), ensure_ascii=False)
    savedir = tempfile.mkdtemp(prefix="tkhm_test_")
    # 关掉声音：测试结束时要 kill -9 Ren'Py，开着声音会在系统音频服务 coreaudiod 里留下没回收的线程，越积越多，电脑放音出现杂音
    env = dict(
        os.environ,
        HOME=TEST_HOME,
        TKHM_PLAN=plan_path,
        RENPY_DISABLE_SOUND="1",
        SDL_AUDIODRIVER=os.environ.get("SDL_AUDIODRIVER", "dummy"),
    )
    t0 = time.time()
    p = subprocess.Popen(LAUNCH + [RENPY, GAMEBASE, "--savedir", savedir], env=env,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        p.wait(timeout=args.timeout)
        status = "exited" if p.returncode == 0 else f"exit {p.returncode}"
    except subprocess.TimeoutExpired:
        status = "timeout"
    if p.poll() is None:
        p.kill()
        p.wait()
    shutil.rmtree(savedir, ignore_errors=True)
    lines = open(plan["log"], encoding="utf-8").read().split("\n") if os.path.exists(plan["log"]) else []
    return status, round(time.time() - t0, 1), [l.split("\t") for l in lines if l]


def check(name, r, status, secs, log):
    trace = [x[1] for x in log if x[0] == "label"]
    errs = [x[1] for x in log if x[0] == "exception"]
    missing = [x[1] for x in log if x[0] == "missing_voice"]
    end = next((json.loads(x[1]) for x in log if x[0] == "end"), None)
    says = sum(1 for x in log if x[0] == "say")
    problems = []
    if status != "exited":
        problems.append("引擎未正常结束：" + status)
    if errs:
        problems += ["运行时报错：" + e for e in errs]
    if end is None:
        problems.append("没有走到 endofplay")
    if trace != r["trace"]:
        k = next((i for i, (a, b) in enumerate(zip(trace, r["trace"])) if a != b), min(len(trace), len(r["trace"])))
        problems.append(f"经过的块和原作不一致：第 {k} 个起，Ren'Py {trace[k:k + 3]}，原作 {r['trace'][k:k + 3]}")
    if missing:
        problems.append(f"缺配音 {len(missing)} 个：{missing[:3]}")
    m = re.match(r"(?:cover\d+:)?ending:(\w+?_(?:true|good))", name)
    if m and end is not None and end.get(str(CLEAR[m.group(1)]), 0) < 1:
        problems.append(f"通关标记 {m.group(1)} 没有记上")
    return {"route": name, "ok": not problems, "problems": problems, "seconds": secs, "blocks_and_scenes": len(trace),
            "say": says, "choices": len(r["choices"]), "end_gv": end}


todo = [(k, v) for k, v in sorted(routes.items()) if args.only in k]
if not todo and args.mode != "images":
    raise SystemExit("没有匹配的路线")
if args.mode == "images":
    todo = [("images", {"init": {}, "choices": [], "trace": []})]
if not args.app:
    os.makedirs(GAMEBASE)
    shutil.copytree(f"{PROJ}/game", f"{GAMEBASE}/game", ignore=shutil.ignore_patterns("saves", "cache"))
shutil.copy(os.path.join(os.path.dirname(__file__), "autotest_harness.rpy"), HARNESS)
results = []
try:
    # 先编译一次，避免并行启动时同时写 .rpyc
    compile_plan = os.path.join(SANDBOX, "compile.json")
    with open(compile_plan, "w", encoding="utf-8") as stream:
        json.dump({"init_gv": {}, "choices": [], "log": os.devnull}, stream)
    subprocess.run(
        LAUNCH + [RENPY, GAMEBASE, "compile"] + (["--keep-orphan-rpyc"] if args.app else []),
        env=dict(
            os.environ,
            HOME=TEST_HOME,
            TKHM_PLAN=compile_plan,
            RENPY_DISABLE_SOUND="1",
            SDL_AUDIODRIVER=os.environ.get("SDL_AUDIODRIVER", "dummy"),
        ),
        check=True,
        timeout=600,
    )
    with cf.ThreadPoolExecutor(args.jobs) as ex:
        futs = {ex.submit(run_route, k, v["init"], v["choices"]): (k, v) for k, v in todo}
        for f in cf.as_completed(futs):
            k, v = futs[f]
            res = check(k, v, *f.result())
            if args.mode == "images":
                log = f.result()[2]
                res["images_ok"] = sum(1 for x in log if x[0] == "image_ok")
                res["ok"] = not any(p for p in res["problems"] if "不一致" not in p)
                if res["images_ok"] == 0:
                    res["ok"] = False
                    res["problems"].append("没有渲染任何图片")
                print(f"图片渲染通过 {res['images_ok']} 张")
            results.append(res)
            print(("OK  " if res["ok"] else "FAIL") + f" {k:<36} {res['seconds']:>6}s 台词 {res['say']:>5} 块/场景 {res['blocks_and_scenes']:>4}"
                  + ("" if res["ok"] else "  " + "；".join(res["problems"])), flush=True)
    if not args.only and args.mode == "trace" and {"ending:hisui_true", "ending:kohaku_true"} <= routes.keys():
        # 接力：近月已通关 → 通关翡翠线 → 用跑完的全局变量走琥珀线
        h = routes["ending:hisui_true"]
        st, secs, log = run_route("chain1:hisui_true", h["init"], h["choices"])
        r1 = check("ending:hisui_true", h, st, secs, log)
        k = routes["ending:kohaku_true"]
        gv = r1["end_gv"] or {}
        st, secs, log = run_route("chain2:kohaku_true", gv, k["choices"])
        r2 = check("ending:kohaku_true", k, st, secs, log)
        res = {"route": "接力：翡翠真结局 → 琥珀真结局", "ok": r1["ok"] and r2["ok"], "problems": r1["problems"] + r2["problems"],
               "seconds": r1["seconds"] + r2["seconds"], "say": r1["say"] + r2["say"],
               "blocks_and_scenes": r1["blocks_and_scenes"] + r2["blocks_and_scenes"], "choices": r1["choices"] + r2["choices"]}
        results.append(res)
        print(("OK  " if res["ok"] else "FAIL") + f" {res['route']}  " + "；".join(res["problems"]), flush=True)
finally:
    for f in (HARNESS, HARNESS + "c"):
        if os.path.exists(f):
            os.remove(f)
    shutil.rmtree(SANDBOX, ignore_errors=True)

json.dump({"total": len(results), "ok": sum(r["ok"] for r in results), "results": sorted(results, key=lambda r: r["route"])},
          open(f"{OUTD}/summary.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(f"通过 {sum(r['ok'] for r in results)} / {len(results)}")

raise SystemExit(0 if results and all(r["ok"] for r in results) else 1)
