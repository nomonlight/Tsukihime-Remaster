"""Build a desktop game archive from an isolated copy of the generated project."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from audit_game import audit

ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sdk", type=Path, help="已解压的 Ren'Py SDK 目录")
    parser.add_argument("--project", type=Path, default=ROOT / "build", help="已构建的工程目录（默认 build/）")
    parser.add_argument("--package", choices=("mac", "pc", "linux", "win"), default="mac")
    args = parser.parse_args()
    sdk = args.sdk.resolve()
    if sys.platform == "darwin":
        candidates = (sdk / "renpy.app/Contents/MacOS/renpy", sdk / "renpy.sh")
    elif sys.platform == "win32":
        candidates = (sdk / "renpy.exe",)
    else:
        candidates = (sdk / "renpy.sh",)
    engine = next((path for path in candidates if path.is_file()), None)
    if not engine or not (sdk / "launcher").is_dir():
        parser.error("请指定已解压的 Ren'Py SDK")
    project = args.project.resolve()
    if not (project / ".generated").is_file():
        parser.error("请先运行 python3 tools/project.py build")
    dest = ROOT / "dist"
    dest.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="tkhm_dist_") as tmp:
        temp = Path(tmp)
        stage = temp / "stage"
        game = stage / "game"
        shutil.copytree(
            project / "game",
            game,
            ignore=shutil.ignore_patterns("saves", "cache", ".*", "*.bak", "*.save", "persistent", "zz_autotest.*"),
        )
        for icon in ("icon.icns", "icon.ico"):
            src_icon = project / icon
            if not src_icon.is_file():
                src_icon = ROOT / "projpic" / icon
            if src_icon.is_file():
                shutil.copyfile(src_icon, stage / icon)
        with (game / "options.rpy").open("a", encoding="utf-8") as opts:
            opts.write('\ninit python:\n    build.classify("game/**.rpy", None)\n')
        out = temp / "out"
        home = temp / "home"
        home.mkdir()
        env = dict(
            os.environ,
            HOME=str(home),
            RENPY_DISABLE_SOUND="1",
            SDL_AUDIODRIVER=os.environ.get("SDL_AUDIODRIVER", "dummy"),
        )
        subprocess.run(
            [
                engine,
                sdk / "launcher",
                "distribute",
                stage,
                "--package",
                args.package,
                "--format",
                "app-zip" if args.package == "mac" else "zip",
                "--destination",
                out,
            ],
            env=env,
            check=True,
        )
        archives = list(out.glob("*.zip"))
        if not archives:
            raise SystemExit("SDK 没有输出 ZIP；请检查所选平台的 SDK 组件")
        for archive in archives:
            audit(archive)
            target = dest / archive.name
            part = dest / (archive.name + ".part")
            shutil.copyfile(archive, part)
            part.replace(target)
            print(target)


if __name__ == "__main__":
    main()
