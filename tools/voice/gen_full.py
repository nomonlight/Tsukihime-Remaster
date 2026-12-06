"""全量配音生成（数据并行的一个分片）。

用法（容器内）：python3 gen_full.py <分片号 0-3> <分片总数> [任务文件]
任务文件默认 工作目录下的 jobs.jsonl；重试时传 retry_jobs.jsonl（每条自带 seed）。
分片按任务序号取模分配；同一分片的请求发给本卡服务 http://127.0.0.1:<18000+分片号>。
音频写到 工作目录下的 audio/<qid>_s<seed>.wav；已存在的跳过（断点续跑）。
结果追加到 工作目录下的 results/gen_shard<分片号>.jsonl。
"""
import concurrent.futures as cf
import io
import json
import os
import sys
import threading
import time
import urllib.request
import wave

WORK = os.environ.get("TKHM_VOICE_WORK", "work/full")

SHARD, NSHARD = int(sys.argv[1]), int(sys.argv[2])
JOBS = sys.argv[3] if len(sys.argv) > 3 else f"{WORK}/jobs.jsonl"
SERVER = os.environ.get("TKHM_TTS_URL", f"http://127.0.0.1:{18000 + SHARD}")
CONC = int(os.environ.get("CONC", "48"))
DEFAULT_SEED = 42
OUT = f"{WORK}/audio"
LOG = f"{WORK}/results/gen_shard{SHARD}.jsonl"
os.makedirs(OUT, exist_ok=True)
os.makedirs(os.path.dirname(LOG), exist_ok=True)
lock = threading.Lock()

jobs = [json.loads(l) for l in open(JOBS, encoding="utf-8")]
mine = [j for i, j in enumerate(jobs) if i % NSHARD == SHARD]


def synth(j):
    seed = j.get("seed", DEFAULT_SEED)
    path = f"{OUT}/{j['qid']}_s{seed}.wav"
    if os.path.exists(path):
        return None
    body = {"model": "fishaudio/s2-pro", "voice": "default", "input": j["input"], "response_format": "wav",
            "references": [{"audio_path": j["ref_wav"], "text": j["ref_text"]}], "seed": seed,
            "max_new_tokens": 2048}
    req = urllib.request.Request(f"{SERVER}/v1/audio/speech", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    t0 = time.perf_counter()
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=900) as resp:
                data = resp.read()
            break
        except Exception as exc:  # 服务偶发错误时重试两次
            err = repr(exc)
            time.sleep(5)
    else:
        rec = {"qid": j["qid"], "seed": seed, "error": err}
        with lock, open(LOG, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return rec
    lat = time.perf_counter() - t0
    tmp = path + ".part"
    open(tmp, "wb").write(data)
    os.replace(tmp, path)
    with wave.open(io.BytesIO(data)) as w:
        audio = w.getnframes() / w.getframerate()
    rec = {"qid": j["qid"], "seed": seed, "path": path, "latency_s": round(lat, 3), "audio_s": round(audio, 3),
           "ref": j["ref"], "input": j["input"]}
    with lock, open(LOG, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec


t0 = time.perf_counter()
done = 0
with cf.ThreadPoolExecutor(CONC) as ex:
    for r in ex.map(synth, mine):
        if r:
            done += 1
            if done % 200 == 0:
                print(f"shard {SHARD}: {done}/{len(mine)} {time.perf_counter() - t0:.0f}s", flush=True)
print(f"shard {SHARD} finished: {done} new of {len(mine)}, {time.perf_counter() - t0:.0f}s", flush=True)
