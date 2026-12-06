"""Build, lint, and test Tsukihime-Remaster from the open-source repo and asset pack."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

try:
    import tomllib
except ImportError:
    try:
        import tomli as tomllib
    except ImportError:
        tomllib = None


def _parse_paths_fallback(text):
    section, out = None, {}
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip()
        elif section == "paths" and "=" in line:
            key, val = line.split("=", 1)
            out[key.strip()] = val.strip().strip('"').strip("'")
    return out

from inputs import shots_dir, ui_dir, voices_dir

ROOT = Path(__file__).resolve().parents[1]
ENDINGS = "hisui_true,hisui_good,kohaku_true,akiha_true,akiha_good"


def run(script, env, *args):
    subprocess.run([sys.executable, "-I", str(ROOT / script), *args], env=env, check=True)


def settings(config):
    if tomllib is not None:
        with config.open("rb") as f:
            raw = tomllib.load(f).get("paths", {})
    else:
        raw = _parse_paths_fallback(config.read_text(encoding="utf-8"))
    return {key: (config.parent / Path(val).expanduser()).resolve() for key, val in raw.items() if val}


def environment(project, paths, engine=None):
    inputs = paths.get("inputs", (ROOT / "assets").resolve())
    resolved_engine = engine or paths.get("engine")
    env = dict(
        os.environ,
        TKHM_PROJECT=str(project),
        TKHM_INPUTS=str(inputs),
        TKHM_ALIGN=str(ROOT / "data/voice-align"),
        TKHM_MAPPINGS=str(ROOT / "data/mappings"),
        TKHM_SHOTS=str(shots_dir(inputs, paths.get("shots"), project / "tools/out/shots")),
    )
    if resolved_engine:
        env["TKHM_ENGINE"] = str(resolved_engine)
    return env


def build(project, paths):
    # Only replace a directory created by this tool. Keep the previous build
    # intact until conversion, input verification and chart generation succeed.
    if project.is_symlink() or (project.exists() and not (project / ".generated").is_file()):
        raise SystemExit(f"构建目标不是本工具创建的目录：{project}")
    inputs = paths.get("inputs", (ROOT / "assets").resolve())
    if not inputs.is_dir():
        raise SystemExit(f"找不到素材目录：{inputs}（请先将素材压缩包解压到 assets/ 或在 config.local.toml 指定 inputs）")
    voices = voices_dir(inputs, paths.get("voices"))
    if not voices.is_dir():
        raise SystemExit(f"缺少定稿语音目录：{voices}")
    project.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=project.parent, prefix="build-") as tmp:
        stage = Path(tmp) / "project"
        game = stage / "game"
        shutil.copytree(ROOT / "game/fonts", game / "fonts")
        for source in (ROOT / "game").glob("*.rpy"):
            shutil.copyfile(source, game / source.name)
        for icon in ("icon.icns", "icon.ico"):
            src_icon = ROOT / "projpic" / icon
            if src_icon.is_file():
                shutil.copyfile(src_icon, stage / icon)
        for kind in ("gui", "remake_ui"):
            src_ui = ui_dir(inputs, kind, paths.get(kind))
            if not src_ui.is_dir():
                raise SystemExit(f"缺少界面素材目录：{src_ui}")
            shutil.copytree(src_ui, game / kind, ignore=shutil.ignore_patterns(".*"))
        out = stage / "tools/out"
        out.mkdir(parents=True)
        env = environment(stage, paths)
        run("tools/convert/convert.py", env, "--endings", ENDINGS, "--keep-old", "event")
        # The decoder cache can be several hundred MiB. It is only used during conversion.
        shutil.rmtree(out / "sprite_png", ignore_errors=True)
        report = json.loads((out / "report.json").read_text(encoding="utf-8"))
        if report["unknown_commands"] or report["dropped_in_quote"]:
            raise SystemExit("有未处理的剧本指令，请核对输入版本")
        qids = (out / "voices.txt").read_text(encoding="utf-8").split()
        (game / "voice").mkdir()
        for qid in qids:
            if not re.fullmatch(r"q\d+", qid):
                raise ValueError(f"无效配音编号：{qid}")
            shutil.copyfile(voices / (qid + ".ogg"), game / "voice" / (qid + ".ogg"))
        run("tests/check_story_audio.py", env)
        run("tests/flow_sim.py", env)
        run("tools/convert/build_story_flow.py", env)
        baseline = project / "game" if project.exists() else paths.get("baseline_game")
        if baseline:
            if not baseline.is_dir():
                raise FileNotFoundError(baseline)
            for p in baseline.rglob("*.rpyc"):
                target = game / p.relative_to(baseline)
                if target.with_suffix(".rpy").is_file():
                    shutil.copyfile(p, target)
        if (project / "game/saves").is_dir():
            shutil.copytree(project / "game/saves", game / "saves")
        (stage / ".generated").touch()
        previous = Path(tmp) / "previous"
        if project.exists():
            project.rename(previous)
        try:
            stage.rename(project)
        except BaseException:
            if previous.exists():
                previous.rename(project)
            raise
    print(f"完成 {project}（{len(report['scenes'])} 个场景，{len(qids)} 个配音文件）")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("command", choices=["build", "test", "shots", "images", "lint"])
    cli.add_argument("--config", type=Path)
    cli.add_argument("--engine", type=Path, help="覆盖配置中的 Ren'Py 可执行文件路径")
    cli.add_argument("--output", type=Path, default=ROOT / "build", help="构建输出目录（默认 build/）")
    cli.add_argument("--jobs", type=int, default=4)
    cli.add_argument("--only", default="")
    cli.add_argument("--app", type=Path, help="测试已解压的 macOS 应用副本")
    args = cli.parse_args()
    if args.app and args.command not in ("test", "images"):
        cli.error("--app 适用于 test 或 images")
    local = ROOT / "config.local.toml"
    config = args.config or (local if local.is_file() else ROOT / "config.example.toml")
    paths = settings(config.resolve())
    project = args.output.resolve()
    if args.command == "build":
        build(project, paths)
        return
    if not (project / ".generated").exists():
        cli.error("请先运行 python3 tools/project.py build")
    engine = args.engine.resolve() if args.engine else paths.get("engine")
    env = environment(project, paths, engine=engine)
    if not args.app and (not engine or not engine.is_file()):
        cli.error("请在 config.local.toml 的 [paths].engine 或通过 --engine 指定 Ren'Py SDK 可执行文件")
    if args.command == "lint":
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            shutil.copytree(project / "game", base / "game", ignore=shutil.ignore_patterns("saves", "cache"))
            result = subprocess.run(
                [engine, base, "lint", "--error-code", "--savedir", base / "saves"],
                env=dict(env, HOME=tmp, RENPY_DISABLE_SOUND="1", SDL_AUDIODRIVER=os.environ.get("SDL_AUDIODRIVER", "dummy"), RENPY_PATH_TO_SAVES=tmp),
                capture_output=True,
                text=True,
                timeout=180,
            )
            print(result.stdout, end="")
            print(result.stderr, file=sys.stderr, end="")
            result.check_returncode()
        return
    mode = "trace" if args.command == "test" else args.command
    run(
        "tests/autotest.py",
        env,
        "--mode", mode,
        "--jobs", str(args.jobs),
        "--only", args.only,
        *(["--app", str(args.app.resolve())] if args.app else []),
    )
    if mode == "shots":
        env["TKHM_SHOTS"] = str(project / "tools/out/shots")
        run("tools/convert/build_story_flow.py", env)


if __name__ == "__main__":
    main()
