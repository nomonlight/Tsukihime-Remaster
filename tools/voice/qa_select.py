"""根据语音识别回读结果挑出要重做的句子，或者定稿。

用法（第一个参数是配音工作目录）：
  python3 qa_select.py <full 目录> retry     写 retry_jobs.jsonl（换下一个随机种子重新生成）
  python3 qa_select.py <full 目录> final     写 final_manifest.jsonl（每句选错字率最低的一版）和 qa_summary.json

判为「可疑」的条件（满足任一）：
  - 错字率 > 0.5，且台词去标点后至少 4 个字（短句的错字率波动太大，不据此重做）
  - 听写长度不到台词的一半（可能截断或漏读），或超过两倍（可能乱读、重复）
最多试 3 个随机种子：42 → 7 → 123。日文汉字/假名写法不同也会计入错字率，所以阈值放得比较宽。
"""
import collections
import glob
import json
import os
import sys

FULL, MODE = sys.argv[1], sys.argv[2]
SEEDS = [42, 7, 123]

jobs = {json.loads(l)["qid"]: json.loads(l) for l in open(f"{FULL}/jobs.jsonl", encoding="utf-8")}
asr = collections.defaultdict(dict)
for f in glob.glob(f"{FULL}/results/asr_shard*.jsonl"):
    for l in open(f, encoding="utf-8"):
        r = json.loads(l)
        if "cer" in r:
            asr[r["qid"]][r["seed"]] = r
gen = {}
for f in glob.glob(f"{FULL}/results/gen_shard*.jsonl"):
    for l in open(f, encoding="utf-8"):
        r = json.loads(l)
        if "path" in r:
            gen[(r["qid"], r["seed"])] = r


def suspicious(r):
    if r["ref_len"] >= 4 and r["cer"] > 0.5:
        return True
    if r["ref_len"] >= 4 and (r["hyp_len"] < 0.5 * r["ref_len"] or r["hyp_len"] > 2 * r["ref_len"]):
        return True
    return False


if MODE == "retry":
    out = []
    for qid, j in jobs.items():
        tried = asr.get(qid, {})
        if not tried or not all(suspicious(r) for r in tried.values()):
            continue
        nxt = [s for s in SEEDS if s not in tried]
        if nxt:
            out.append({**j, "seed": nxt[0]})
    with open(f"{FULL}/retry_jobs.jsonl", "w", encoding="utf-8") as fh:
        for j in out:
            fh.write(json.dumps(j, ensure_ascii=False) + "\n")
    print("retry", len(out))

elif MODE == "final":
    rows, stats = [], collections.Counter()
    for qid, j in jobs.items():
        tried = asr.get(qid, {})
        if not tried:
            stats["no_audio"] += 1
            continue
        ok = [r for r in tried.values() if not suspicious(r)]
        best = min(ok or tried.values(), key=lambda r: r["cer"])
        flag = "ok" if ok else "suspicious"
        stats[flag] += 1
        g = gen.get((qid, best["seed"]), {})
        rows.append({"qid": qid, "line": j["line"], "scene": j["scene"], "speaker": j["speaker"],
                     "emotion": j["emotion"], "intensity": j["intensity"], "tag": j["tag"], "text": j["text"],
                     "ref": g.get("ref", j["ref"]), "seed": best["seed"], "wav": best["path"], "audio_s": g.get("audio_s"),
                     "asr": best["asr"], "cer": best["cer"], "tries": len(tried), "qa": flag})
    rows.sort(key=lambda r: r["qid"])
    with open(f"{FULL}/final_manifest.jsonl", "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    by_spk = collections.defaultdict(lambda: collections.Counter())
    for r in rows:
        by_spk[r["speaker"]][r["qa"]] += 1
        by_spk[r["speaker"]]["audio_s"] += r["audio_s"] or 0
    summary = {"lines": len(rows), "qa": dict(stats),
               "audio_hours": round(sum(r["audio_s"] or 0 for r in rows) / 3600, 2),
               "by_speaker": {k: {kk: (round(vv / 3600, 2) if kk == "audio_s" else vv) for kk, vv in v.items()}
                              for k, v in sorted(by_spk.items(), key=lambda x: -sum(x[1].values()))},
               "tries": dict(collections.Counter(r["tries"] for r in rows))}
    json.dump(summary, open(f"{FULL}/qa_summary.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(json.dumps(summary, ensure_ascii=False, indent=1))
