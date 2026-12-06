"""逐标签比较日文原版和已生成的剧情，检查每条配乐、音效指令的顺序、声道和循环方式。"""
import os
import re
import sys
from difflib import unified_diff
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from inputs import script_path


PROJECT = Path(os.environ["TKHM_PROJECT"])


def original_cues():
    cues = {}
    label = ""
    script = script_path(os.environ["TKHM_INPUTS"], "nscript.txt")
    for line in script.read_text(encoding="utf-8").splitlines():
        if line.startswith("*"):
            label = line[1:].split()[0]
            cues[label] = []
        command = line.partition(";")[0].strip()
        if match := re.fullmatch(r'play\s+"\*(\d+)"', command):
            cues[label].append(f"play music track{int(match[1]):02d}")
        elif match := re.fullmatch(r"(wave|waveloop)\s+se(\d+)", command):
            mode = "loop" if match[1] == "waveloop" else "noloop"
            cues[label].append(f"play loopse se{int(match[2]):02d} {mode}")
        elif command in ("wavestop", "playstop"):
            cues[label].append("stop loopse" if command == "wavestop" else "stop music")
    return cues


def main():
    original = original_cues()
    generated = {}
    for script in sorted((PROJECT / "game/gen").rglob("*.rpy")):
        label = None
        for line in script.read_text(encoding="utf-8").splitlines():
            command = line.strip()
            if match := re.fullmatch(r"label (\w+):", command):
                # L 加行号是转换器为 skip 生成的跳转点，仍属于前一个老版标签。
                if not re.fullmatch(r"L\d+", match[1]):
                    label = match[1]
                    generated[label] = []
            elif command.startswith(("play ", "queue ", "stop ")) and label:
                generated[label].append(command)
    if not generated:
        raise SystemExit("找不到生成的剧情，请先运行 convert.py")
    errors = []
    for label, actual in generated.items():
        if label not in original:
            errors.append(f"日文剧本找不到标签 {label}")
        elif actual != original[label]:
            errors.extend(unified_diff(original[label], actual, f"日文/{label}", f"生成/{label}", lineterm=""))
    if errors:
        raise SystemExit("\n".join(errors))
    print(f"{len(generated)} 个标签、{sum(map(len, generated.values()))} 条音频指令均与日文剧本一致")


if __name__ == "__main__":
    main()
