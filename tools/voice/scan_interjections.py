"""Index possible performed sounds in the shipped routes and the Japanese remake scripts.

Run with --out DIRECTORY. The index records evidence for review. It never edits audio.
"""
import argparse
import os
from collections import Counter
import json
from pathlib import Path
import re
import unicodedata

ROOT = Path(os.environ.get("TKHM_INPUTS", "external"))
GAME = Path(os.environ.get("TKHM_PROJECT", "build/full")) / "game"
ASSETS = ROOT / "TsukiREbuild/web/assets"
SEPARATORS = re.compile(r"[\s「」『』・、，。,.！？!?…‥~〜―—─‐\-]+")
SHORT = re.compile(r"[ぁ-ゖ]+")
SMALL = str.maketrans("ぁぃぅぇぉ", "あいうえお")
MARK = re.compile(r"[っッぁぃぅぇぉァィゥェォー―─—…!?！？]")
CONTEXT = re.compile(
    r"息|呼吸|喘|呻|うめ[きくい]|絶叫|悲鳴|叫|咳|せきこ|咳き|嗚咽|すすり泣|苦し|激痛|痛み|痛む|吐き気|笑い声|吹き出|跳ね起|飛び起|寝汗|悪夢|欠伸|あくび|アクビ|眠気|むせ|声を呑|声を漏"
)
WORDS = {"はい", "いいえ", "あの", "あのう", "おい", "いや", "うん", "ううん", "そう", "おう"}
FORMS = [
    ("interjection", r"(?:ありゃ|あら|へえ+|ほお+|おや)[っ]?"),
    ("cough", r"(?:[ごげこけえ]ほ[おんっ]*|[ごげ]ふ[うっ]*|へっくしょん)+"),
    ("sob", r"(?:ぐす[んっ]*|ひっく[っ]?|しくしく|うえ+[えっ]*ん[んっ]*)+"),
    ("mimetic", r"(?:じ+っ|じい+っ?|くすくす|ぷいっ)"),
    ("laugh", r"(?:あは|わは|えへ|うふ|はは|ふふ|くく|へへ|けらけら|げらげら|くす)[はひふへほくあえっ]*"),
    ("breath", r"(?:は[あっ]*|ふ[うっ]*|ひゅう*|ぷは[あっ]*|すう+っ?)+"),
    ("cry", r"(?:うわ|きゃ|ぎゃ|ひゃ|うお|ぎえ|わあ|ひい)[あいうえおんっ]*"),
    ("grunt", r"(?:[がぎぐげごくぶむ][あいうおんっ]*|ん[ぐくあうんっ]*|うっ+)"),
    ("stifled", r"っ+"),
    ("vowel", r"[あいうえお]+[んっ]*"),
]
FORMS = [(name, re.compile(pattern)) for name, pattern in FORMS]
VOWEL_EFFORT = re.compile(r"[あいうえおはふひぐくがげんっ]+")
MESSAGES = {"MSG", "MSAD"}
BOUNDARY = {"GOTO", "JUMP", "GOTS", "END_", "RET_", "SELD", "SELA", "SELS"}


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def clean(text):
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"<([^<>|]+)\|[^<>]+>", r"\1", text)
    return re.sub(r"@[a-z]\d*|[\uE000-\uF8FF]", "", text)


def kana(part):
    return "".join(
        chr(ord(c) - 96) if "ァ" <= c <= "ヶ" else c for c in part if c != "ー"
    ).translate(SMALL)


def form(part):
    value = kana(part)
    if re.fullmatch(r"[ふフ][ぁァ][ぁァあアうウーっッ]*", part):
        return "yawn_or_exhale"
    if value in WORDS:
        return "ambiguous_word"
    for kind, expression in FORMS:
        if expression.fullmatch(value):
            return kind
    if value and VOWEL_EFFORT.fullmatch(value):
        return "mixed"
    return "word"


def evidence(text, neighbors):
    text = clean(text)
    pieces = [p for p in SEPARATORS.split(text.strip()) if p]
    parts = [(part, form(part)) for part in pieces]
    reading = kana("".join(pieces))
    cue = list(dict.fromkeys(CONTEXT.findall(" ".join(neighbors))))
    if not pieces:
        return {"shape": "unwritten", "parts": [], "context_cues": cue}
    forms = {kind for _, kind in parts}
    sounds = forms - {"word", "ambiguous_word"}
    if sounds and "word" not in forms and "ambiguous_word" not in forms:
        shape = next(iter(forms)) if len(forms) == 1 else "mixed"
    elif sounds and ("interjection" in sounds or MARK.search(text) or cue):
        shape = "embedded"
    elif cue and SHORT.fullmatch(reading) and len(reading) <= 12:
        shape = "context_review"
    elif SHORT.fullmatch(reading) and len(reading) <= 10:
        shape = "short_review"
    else:
        return None
    return {
        "shape": shape,
        "parts": [[p, k] for p, k in parts if k != "word"],
        "context_cues": cue,
    }


def demo():
    jp = (ROOT / "tsukihime-2000/script/nscript.txt").read_text().split("\n")
    manifest = {
        r["qid"]: r
        for l in (ROOT / "voice-dubbing/final_manifest.jsonl").open()
        if (r := json.loads(l))
    }
    chart = read(GAME / "story_chart/chart.json")["nodes"]
    for path in sorted((GAME / "gen/scenes").glob("*.rpy")):
        for i, line in enumerate(path.read_text().splitlines(), 1):
            m = re.fullmatch(r'\s*voice "voice/(q\d+)\.ogg"', line)
            if not m:
                continue
            row = manifest[m[1]]
            idx = row["line"] - 1
            before = [
                s for s in jp[max(0, idx - 22) : idx] if s.startswith(("　", "「", "『"))
            ][-3:]
            after = [
                s for s in jp[idx + 1 : idx + 23] if s.startswith(("　", "「", "『"))
            ][:3]
            yield dict(
                qid=m[1],
                text=row["text"],
                speaker=row["speaker"],
                scene=path.stem,
                lane=chart[path.stem]["lane"],
                rpy_line=i,
                original_line=idx + 1,
            ), before + after


def remake():
    text = read(ASSETS / "ja/text.json")
    overlays = set(read(ASSETS / "ja/index.json")["files"])
    for base in sorted((ASSETS / "scripts").glob("[0-9]*.json")):
        rel = "scripts/" + base.name
        path = ASSETS / "ja" / rel if rel in overlays else base
        script = read(path)
        msgs = {}
        for i, op in enumerate(script["ops"]):
            if op[0] in MESSAGES and len(op) > 1:
                ids = [int(n) for n in re.findall(r"\$(\d+)", op[1])]
                overlay = script.get("rows", {}).get(str(i), [])
                msgs[i] = (
                    "".join(
                        overlay[j] if j < len(overlay) else text[k]
                        for j, k in enumerate(ids)
                    )
                    if ids
                    else op[1],
                    ids,
                )
        ordered = list(msgs)
        pos = {k: j for j, k in enumerate(ordered)}
        labels = set(script["labels"].values())
        pending = active = previous = None
        records = []
        for i, op in enumerate(script["ops"]):
            kind = op[0]
            if i in labels or kind in BOUNDARY:
                pending = active = None
            if kind.startswith("IF"):
                pending = None
            if kind in {"VPLY", "VPL2"}:
                pending = (op[1], i) if kind == "VPLY" else None
                active = None
            if i not in msgs:
                continue
            if pending:
                v, start = pending
                active = dict(
                    voice=v,
                    voice_op=start,
                    source_path=str(path.relative_to(ASSETS)),
                    op=i,
                    whole_text=msgs[i][0],
                    ids=msgs[i][1],
                    continuation_ops=[],
                )
                records.append(active)
                pending = None
            elif active and (
                kind == "MSAD"
                or previous is not None
                and "@k" in script["ops"][previous][1]
            ):
                active["whole_text"] += msgs[i][0]
                active["continuation_ops"].append(i)
            else:
                active = None
            previous = i
        for row in records:
            j = pos[row["op"]]
            end = pos[row["continuation_ops"][-1]] if row["continuation_ops"] else j
            yield row, [
                msgs[k][0]
                for k in ordered[max(0, j - 3) : j] + ordered[end + 1 : end + 4]
            ]


def scan(out):
    out.mkdir(parents=True, exist_ok=True)
    for name, source in (("demo", demo), ("remake", remake)):
        counts = Counter()
        with (out / (name + "-sounds.jsonl")).open("w", encoding="utf-8") as f:
            for row, neighbors in source():
                counts["scanned"] += 1
                found = evidence(row.get("text", row.get("whole_text")), neighbors)
                if found:
                    counts["candidates"] += 1
                    f.write(json.dumps({**row, **found}, ensure_ascii=False) + "\n")
        print(name, dict(counts))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    scan(parser.parse_args().out)
