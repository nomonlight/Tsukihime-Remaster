"""合并台词清单、说话人情绪标注、参考音频库，生成全量配音任务列表。

用法：python3 assemble_jobs.py <FULL 目录>
读：inventory.json、labels/batch_*.tsv、banks/<代号>/emo_refs.json
写：jobs.jsonl（每行一个要生成的句子）、jobs_summary.json（统计、跳过原因、缺参考时的替代情况）
"""
import collections
import glob
import json
import os
import sys

WORK = os.environ.get("TKHM_VOICE_WORK", "work/full")

FULL = sys.argv[1]

VOICED = {"SHIKI", "ARC", "CIEL", "AKIHA", "HISUI", "KOHAKU", "ARIHIKO", "SATSUKI", "SHIKI_T", "ROA", "NERO",
          "AOKO", "SDARC", "YOUNG_SHIKI", "TEACHER", "DOCTOR", "NEWS", "CLASSMATE", "ADULTS", "VICTIM_M",
          "PATIENT_GIRL"}
SKIP = {"KEIKO", "BEAST", "NOISE", "SILENT", "NONSPEECH", "UNKNOWN"}
EMOTIONS = {"neutral", "happy", "gentle", "shy", "angry", "sad", "cold", "surprised"}

# 与 docs/voice.md 的配音流程一致
TAGS = {
    "neutral": {1: "", 2: "", 3: ""},
    "happy": {1: "[cheerful]", 2: "[happy, cheerful]", 3: "[very happy, laughing]"},
    "gentle": {1: "[gentle, soft voice]", 2: "[gentle, soft and warm voice]", 3: "[very tender, soothing whisper]"},
    "shy": {1: "[a bit shy]", 2: "[shy, embarrassed, flustered]", 3: "[very flustered, stammering]"},
    "angry": {1: "[annoyed, pouting]", 2: "[angry, scolding]", 3: "[very angry, shouting]"},
    "sad": {1: "[a little sad]", 2: "[sad, hurt, quiet voice]", 3: "[crying, trembling voice]"},
    "cold": {1: "[calm, serious]", 2: "[cold, serious, calm]", 3: "[cold, threatening]"},
    "surprised": {1: "[a little surprised]", 2: "[surprised]", 3: "[shocked, exclaiming]"},
}

inv = {q["qid"]: q for q in json.load(open(f"{FULL}/inventory.json", encoding="utf-8"))}

labels = {}
problems = []
for f in sorted(glob.glob(f"{FULL}/labels/batch_*.tsv")):
    for n, row in enumerate(open(f, encoding="utf-8"), 1):
        parts = row.rstrip("\n").split("\t")
        if len(parts) < 4 or not parts[0].startswith("q"):
            if row.strip():
                problems.append(f"{os.path.basename(f)}:{n} 格式不对")
            continue
        qid, spk, emo, inten = parts[:4]
        if spk not in VOICED | SKIP:
            problems.append(f"{qid} 未知说话人 {spk}")
            spk = "UNKNOWN"
        if spk in VOICED and (emo not in EMOTIONS or inten not in ("1", "2", "3")):
            problems.append(f"{qid} 情绪/强度不合法 {emo} {inten}，按 neutral 1 处理")
            emo, inten = "neutral", "1"
        labels[qid] = (spk, emo, int(inten) if inten.isdigit() else None)

banks = {}
for d in glob.glob(f"{FULL}/banks/*/"):
    code = os.path.basename(d.rstrip("/"))
    refs = json.load(open(f"{d}/emo_refs.json", encoding="utf-8"))
    for r in refs:
        r["wav"] = f"{WORK}/banks/{code}/{r['name']}.wav"
    banks[code] = refs
if "CIEL_extra" in banks:  # 希耶尔补充的「惊讶」参考
    banks["CIEL"] = banks["CIEL"] + banks.pop("CIEL_extra")
if "SHIKI_T" not in banks and "ROA" in banks:
    banks["SHIKI_T"] = banks["ROA"]
by_emo = {c: collections.defaultdict(list) for c in banks}
for c, refs in banks.items():
    for r in refs:
        by_emo[c][r["emotion"]].append(r)

jobs, skipped, fallback = [], collections.Counter(), collections.Counter()
missing_label = [qid for qid, q in inv.items() if not q["auto_silent"] and qid not in labels]
rot = collections.Counter()
for qid, q in inv.items():
    if q["auto_silent"]:
        skipped["SILENT(auto)"] += 1
        continue
    if qid not in labels:
        continue
    spk, emo, inten = labels[qid]
    if spk in SKIP:
        skipped[spk] += 1
        continue
    if spk not in by_emo:
        problems.append(f"{qid} 说话人 {spk} 没有参考库")
        continue
    pool = by_emo[spk].get(emo) or []
    if not pool:
        fallback[f"{spk}:{emo}→neutral"] += 1
        pool = by_emo[spk].get("neutral") or [r for v in by_emo[spk].values() for r in v]
    k = rot[(spk, emo)]
    rot[(spk, emo)] += 1
    ref = pool[k % len(pool)]
    tag = TAGS[emo][inten]
    jobs.append({"qid": qid, "line": q["line"], "scene": q["scene"], "speaker": spk, "emotion": emo,
                 "intensity": inten, "tag": tag, "text": q["text"], "input": f"{tag} {q['text']}".strip(),
                 "ref": f"{spk}/{ref['name']}", "ref_wav": ref["wav"], "ref_text": ref["text"]})

with open(f"{FULL}/jobs.jsonl", "w", encoding="utf-8") as fh:
    for j in jobs:
        fh.write(json.dumps(j, ensure_ascii=False) + "\n")
summary = {"inventory": len(inv), "labeled": len(labels), "missing_label": len(missing_label), "jobs": len(jobs),
           "jobs_by_speaker": dict(collections.Counter(j["speaker"] for j in jobs).most_common()),
           "jobs_by_emotion": dict(collections.Counter(j["emotion"] for j in jobs).most_common()),
           "skipped": dict(skipped), "fallback": dict(fallback), "chars": sum(len(j["text"]) for j in jobs),
           "problems": problems[:200], "n_problems": len(problems)}
json.dump(summary, open(f"{FULL}/jobs_summary.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(json.dumps({k: v for k, v in summary.items() if k != "problems"}, ensure_ascii=False, indent=1))
