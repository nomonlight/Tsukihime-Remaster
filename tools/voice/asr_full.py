"""全量配音的语音识别回读（数据并行的一个分片）。

用法（容器内）：python3 asr_full.py <分片号> <分片总数>
对 工作目录下的 audio/ 里还没回读过的 <qid>_s<seed>.wav 做 Qwen3-ASR 听写，
发给本卡 ASR 服务 http://127.0.0.1:<18100+分片号>，结果追加到 工作目录下的 results/asr_shard<分片号>.jsonl。
CER 计算前去掉标点、空白和方括号标签；日文汉字假名写法不同也算错，只作相对判断。
"""
import concurrent.futures as cf
import glob
import json
import os
import re
import sys
import threading
import unicodedata
import urllib.request
import uuid

WORK = os.environ.get("TKHM_VOICE_WORK", "work/full")

SHARD, NSHARD = int(sys.argv[1]), int(sys.argv[2])
SERVER = os.environ.get("TKHM_ASR_URL", f"http://127.0.0.1:{18100 + SHARD}")
LOG = f"{WORK}/results/asr_shard{SHARD}.jsonl"
lock = threading.Lock()

text = {}
for l in open(f"{WORK}/jobs.jsonl", encoding="utf-8"):
    j = json.loads(l)
    text[j["qid"]] = j["text"]
done = set()
for f in glob.glob(f"{WORK}/results/asr_shard*.jsonl"):
    for l in open(f, encoding="utf-8"):
        done.add(json.loads(l)["path"])
files = sorted(f for f in glob.glob(f"{WORK}/audio/*.wav") if f not in done)
mine = [f for i, f in enumerate(files) if i % NSHARD == SHARD]


def norm(s):
    s = re.sub(r"\[[^\]]*\]", "", unicodedata.normalize("NFKC", s))
    return "".join(c for c in s if not unicodedata.category(c).startswith(("P", "Z", "S")))


def cer(ref, hyp):
    r, h = norm(ref), norm(hyp)
    d = list(range(len(h) + 1))
    for i in range(1, len(r) + 1):
        p, d[0] = d[0], i
        for j in range(1, len(h) + 1):
            p, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, p + (r[i - 1] != h[j - 1]))
    return round(d[len(h)] / max(1, len(r)), 4), len(r), len(h)


def transcribe(path):
    b = uuid.uuid4().hex
    parts = [f"--{b}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode()
             for k, v in (("model", "Qwen/Qwen3-ASR-1.7B"), ("language", "ja"), ("response_format", "json"))]
    parts.append(f"--{b}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"a.wav\"\r\n"
                 f"Content-Type: audio/wav\r\n\r\n".encode() + open(path, "rb").read() + b"\r\n")
    parts.append(f"--{b}--\r\n".encode())
    req = urllib.request.Request(f"{SERVER}/v1/audio/transcriptions", data=b"".join(parts),
                                 headers={"Content-Type": f"multipart/form-data; boundary={b}"})
    with urllib.request.urlopen(req, timeout=600) as r:
        return json.loads(r.read())["text"]


def job(path):
    qid, seed = os.path.basename(path)[:-4].rsplit("_s", 1)
    try:
        hyp = transcribe(path)
    except Exception as exc:
        rec = {"path": path, "qid": qid, "seed": int(seed), "error": repr(exc)}
    else:
        c, nr, nh = cer(text.get(qid, ""), hyp)
        rec = {"path": path, "qid": qid, "seed": int(seed), "asr": hyp, "cer": c, "ref_len": nr, "hyp_len": nh}
    with lock, open(LOG, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


with cf.ThreadPoolExecutor(16) as ex:
    list(ex.map(job, mine))
print(f"asr shard {SHARD}: {len(mine)} files", flush=True)
