"""Export a categorized, privacy-scrubbed multimedia asset pack ZIP and audit all media metadata."""
import argparse
import collections
import csv
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile

from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tools/release"))

from inputs import (
    classic_bgm_ogg,
    classic_bgm_wav,
    mapped_asset_path,
    pack_rel,
    script_path,
    se_path,
    shots_dir,
    ui_dir,
    voice_manifest_path,
    voices_dir,
)
from project import settings
from source import find_private_hit, private_scanner

SHOT_SIZE = (320, 180)
RESAMPLE = getattr(Image, "Resampling", Image).LANCZOS
PRECOMPRESSED = {".ogg", ".opus", ".avif", ".webp", ".jpg", ".jpeg", ".png", ".webm", ".mp4", ".ogv"}
PNG_STRIP_CHUNKS = {b"tEXt", b"iTXt", b"zTXt", b"eXIf", b"tIME", b"caBX"}


def inspect_ogg_tags(raw):
    """Extract OpusTags and Vorbis comment tags from an OGG file."""
    tags = []
    for magic in (b"OpusTags", b"\x03vorbis"):
        pos = raw.find(magic, 0, 8192)
        if pos < 0:
            continue
        pos += len(magic)
        if pos + 4 > len(raw):
            continue
        vlen = struct.unpack_from("<I", raw, pos)[0]
        pos += 4
        if pos + vlen + 4 > len(raw):
            continue
        vendor = raw[pos:pos + vlen].decode("utf-8", "replace")
        if vendor:
            tags.append(("vendor", vendor))
        pos += vlen
        count = struct.unpack_from("<I", raw, pos)[0]
        pos += 4
        for _ in range(min(count, 64)):
            if pos + 4 > len(raw):
                break
            ln = struct.unpack_from("<I", raw, pos)[0]
            pos += 4
            if pos + ln > len(raw):
                break
            entry = raw[pos:pos + ln].decode("utf-8", "replace")
            pos += ln
            k, _, v = entry.partition("=")
            tags.append((k, v))
    return tags


def inspect_wav_info(raw):
    """Extract RIFF LIST/INFO metadata strings from a WAV file."""
    tags = []
    if len(raw) < 12 or raw[:4] != b"RIFF" or raw[8:12] != b"WAVE":
        return tags
    pos = 12
    while pos + 8 <= len(raw):
        cid = raw[pos:pos + 4]
        size = struct.unpack_from("<I", raw, pos + 4)[0]
        body = raw[pos + 8:pos + 8 + size]
        if cid == b"LIST" and body[:4] == b"INFO":
            sub = 4
            while sub + 8 <= len(body):
                sk = body[sub:sub + 4].decode("latin1", "replace")
                slen = struct.unpack_from("<I", body, sub + 4)[0]
                sv = body[sub + 8:sub + 8 + slen].rstrip(b"\x00").decode("utf-8", "replace")
                tags.append((sk, sv))
                sub += 8 + slen + (slen & 1)
        pos += 8 + size + (size & 1)
    return tags


def inspect_png_meta(raw):
    """Extract PNG text, EXIF, timestamp, and C2PA (caBX) chunks."""
    chunks = []
    if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return chunks
    pos = 8
    while pos + 12 <= len(raw):
        ln, ctype = struct.unpack_from(">I4s", raw, pos)
        data = raw[pos + 8:pos + 8 + ln]
        if ctype in PNG_STRIP_CHUNKS:
            chunks.append((ctype.decode("latin1"), data[:200]))
        pos += 12 + ln
    return chunks


def inspect_jpg_meta(raw):
    """Extract JPEG COM, APP1 (EXIF/XMP), and APP13 (IPTC/Photoshop) markers."""
    chunks = []
    if not raw.startswith(b"\xff\xd8"):
        return chunks
    pos = 2
    while pos + 4 <= len(raw):
        if raw[pos] != 0xFF:
            break
        marker = raw[pos + 1]
        if marker in (0xDA, 0xD9):
            break
        if marker in (0x01,) or 0xD0 <= marker <= 0xD7:
            pos += 2
            continue
        ln = struct.unpack_from(">H", raw, pos + 2)[0]
        body = raw[pos + 4:pos + 2 + ln]
        if marker == 0xFE:
            chunks.append(("COM", body[:200]))
        elif marker == 0xE1:
            chunks.append(("APP1", body[:200]))
        elif marker == 0xED:
            chunks.append(("APP13", body[:200]))
        pos += 2 + ln
    return chunks


def audit_assets_zip(archive):
    """Verify ZIP integrity, structure, privacy terms, and multimedia metadata."""
    scanner = private_scanner()
    meta_summary = collections.Counter()
    meta_samples = collections.defaultdict(list)
    extra_fields = collections.Counter()
    problems = []

    with zipfile.ZipFile(archive) as z:
        if z.testzip():
            raise SystemExit("素材包 ZIP 校验失败")
        infos = [i for i in z.infolist() if not i.is_dir()]
        for info in infos:
            name = info.filename
            path = PurePosixPath(name)
            if path.is_absolute() or ".." in path.parts or not name.startswith("assets/"):
                problems.append(f"异常路径：{name}")
            if any(part.startswith(".") for part in path.parts) or "__MACOSX" in path.parts:
                problems.append(f"夹带隐藏或系统文件：{name}")
            if info.extra:
                e = info.extra
                while len(e) >= 4:
                    extra_fields[hex(int.from_bytes(e[:2], "little"))] += 1
                    e = e[4 + int.from_bytes(e[2:4], "little"):]
            if find_private_hit(name.encode(), scanner):
                problems.append(f"路径命中敏感词：{name}")
            raw = z.read(info)
            hit = find_private_hit(raw, scanner)
            if hit:
                problems.append(f"文件内容命中敏感词：{name} ({hit[:24]!r})")
            suf = path.suffix.lower()
            if suf in (".ogg", ".opus"):
                for k, v in inspect_ogg_tags(raw):
                    meta_summary[f"ogg:{k}"] += 1
                    if k.lower() not in ("vendor", "encoder", "loopstart", "looplength", "title", "album", "artist", "tracknumber"):
                        if len(meta_samples[f"ogg:{k}"]) < 3:
                            meta_samples[f"ogg:{k}"].append((name, v[:80]))
            elif suf == ".wav":
                for k, v in inspect_wav_info(raw):
                    meta_summary[f"wav:{k}"] += 1
                    if len(meta_samples[f"wav:{k}"]) < 3:
                        meta_samples[f"wav:{k}"].append((name, v[:80]))
            elif suf == ".png":
                for k, v in inspect_png_meta(raw):
                    meta_summary[f"png:{k}"] += 1
                    problems.append(f"PNG 含未清理的元数据块 {k}：{name}")
                    if len(meta_samples[f"png:{k}"]) < 3:
                        meta_samples[f"png:{k}"].append((name, v[:80]))
            elif suf in (".jpg", ".jpeg"):
                for k, v in inspect_jpg_meta(raw):
                    meta_summary[f"jpg:{k}"] += 1
                    if len(meta_samples[f"jpg:{k}"]) < 3:
                        meta_samples[f"jpg:{k}"].append((name, v[:80]))
            elif suf in (".webp", ".avif"):
                if b"EXIF" in raw or b"Exif\x00\x00" in raw or b"http://ns.adobe.com/xap" in raw or b"c2pa" in raw.lower():
                    meta_summary[f"{suf[1:]}:exif_xmp_c2pa"] += 1
                    if len(meta_samples[f"{suf[1:]}:exif_xmp_c2pa"]) < 3:
                        meta_samples[f"{suf[1:]}:exif_xmp_c2pa"].append((name, b""))
            elif suf == ".webm":
                head = raw[:4096]
                for tag in (b"Lavf", b"Lavc", b"HandBrake", b"title", b"artist"):
                    if tag in head:
                        meta_summary[f"webm:{tag.decode()}"] += 1
        print(f"素材包共 {len(infos)} 个文件，大小 {Path(archive).stat().st_size / 1024 / 1024:.1f} MB")
        print("多媒体元数据统计：", dict(sorted(meta_summary.items())) or "无")
        for key, vals in sorted(meta_samples.items()):
            print(f"  示例 {key}: {vals}")
        print("ZIP 附加字段：", dict(extra_fields) or "无")
        if extra_fields:
            problems.append(f"ZIP 含附加字段：{dict(extra_fields)}")
    if problems:
        for p in problems[:30]:
            print(" ！", p)
        raise SystemExit(f"素材包审计未通过（{len(problems)} 项问题）")
    print("素材包隐私与元数据审计通过。")


def add_bytes(zf, arcname, data):
    entry = zipfile.ZipInfo(arcname, date_time=(2020, 1, 1, 0, 0, 0))
    entry.external_attr = 0o100644 << 16
    method = zipfile.ZIP_STORED if PurePosixPath(arcname).suffix.lower() in PRECOMPRESSED else zipfile.ZIP_DEFLATED
    zf.writestr(entry, data, compress_type=method)


def scrub_png(src_path):
    """Strip text, EXIF, timestamp, and C2PA (caBX) chunks from a PNG."""
    raw = src_path.read_bytes()
    if not inspect_png_meta(raw):
        return raw
    out = bytearray(raw[:8])
    pos = 8
    while pos + 12 <= len(raw):
        ln, ctype = struct.unpack_from(">I4s", raw, pos)
        end = pos + 12 + ln
        if ctype not in PNG_STRIP_CHUNKS:
            out.extend(raw[pos:end])
        pos = end
    return bytes(out)


def convert_classic_bgm_to_ogg(wav_path):
    if not shutil.which("ffmpeg"):
        raise SystemExit("导出老版缺轨配乐需要 ffmpeg")
    with tempfile.TemporaryDirectory(prefix="tkhm_bgm_") as tmp:
        out = Path(tmp) / "track.ogg"
        subprocess.run(
            ["ffmpeg", "-loglevel", "error", "-y", "-i", str(wav_path), "-map_metadata", "-1",
             "-c:a", "libopus", "-b:a", "128k", str(out)],
            check=True,
        )
        return out.read_bytes()


def export_assets(config_path, build_dir, output_zip):
    paths = settings(config_path.resolve())
    inputs = paths["inputs"]
    out_dir = build_dir / "tools/out"
    if not (out_dir / "report.json").is_file():
        raise SystemExit(f"找不到构建产物报告：{out_dir / 'report.json'}，请先使用开发配置构建一次")

    report = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
    bgm_mapping = {e["track"]: e for e in json.loads((ROOT / "data/mappings/bgm_mapping.json").read_text(encoding="utf-8"))}
    chart = json.loads((build_dir / "game/story_chart/chart.json").read_text(encoding="utf-8"))
    qids = sorted(set((out_dir / "voices.txt").read_text(encoding="utf-8").split()))

    output_zip.parent.mkdir(parents=True, exist_ok=True)
    added = set()

    def write_file(zf, arcname, src_path, scrub=False):
        if arcname in added:
            return
        added.add(arcname)
        data = scrub_png(src_path) if scrub and src_path.suffix.lower() == ".png" else src_path.read_bytes()
        add_bytes(zf, arcname, data)

    with tempfile.TemporaryDirectory(dir=output_zip.parent, prefix="assets-") as tmp:
        archive = Path(tmp) / output_zip.name
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
            # 1. Scripts
            for name in ("nscript.txt", "nscript.zh-CN.txt"):
                write_file(zf, f"assets/script/{name}", script_path(inputs, name))

            # 2. Images referenced by assets.tsv
            with (out_dir / "assets.tsv").open(encoding="utf-8", newline="") as fh:
                for row in csv.DictReader(fh, delimiter="\t"):
                    if row["source"] == "纯色" or not row["file"]:
                        continue
                    src = mapped_asset_path(inputs, row["file"])
                    arc = "assets/" + pack_rel(row["file"])
                    write_file(zf, arc, src, scrub=True)

            # 3. BGM (remake .ogg + pre-converted classic fallback .ogg)
            for track in sorted(report["music"]):
                m = bgm_mapping[track]
                if m["status"] == "mapped":
                    rel = m["remake_files"][0]
                    write_file(zf, "assets/" + pack_rel(rel), mapped_asset_path(inputs, rel))
                else:
                    prebuilt = classic_bgm_ogg(inputs, track)
                    if prebuilt:
                        write_file(zf, f"assets/audio/bgm/track{track:02d}.ogg", prebuilt)
                    else:
                        data = convert_classic_bgm_to_ogg(classic_bgm_wav(inputs, track))
                        arc = f"assets/audio/bgm/track{track:02d}.ogg"
                        if arc not in added:
                            added.add(arc)
                            add_bytes(zf, arc, data)

            # 4. SE
            for idx in sorted(report["se"]):
                src = se_path(inputs, idx)
                write_file(zf, f"assets/audio/se/{src.name}", src)

            # 5. Voices + scrubbed manifest (only line, qid, optional col)
            vdir = voices_dir(inputs, paths.get("voices"))
            for qid in qids:
                write_file(zf, f"assets/audio/voice/{qid}.ogg", vdir / f"{qid}.ogg")

            clean_lines = []
            with voice_manifest_path(inputs).open(encoding="utf-8") as fh:
                for line in fh:
                    if not line.strip():
                        continue
                    r = json.loads(line)
                    item = {"line": r["line"], "qid": r["qid"]}
                    if r.get("col"):
                        item["col"] = r["col"]
                    clean_lines.append(json.dumps(item, ensure_ascii=False, separators=(",", ":")))
            add_bytes(zf, "assets/audio/voice/manifest.jsonl", ("\n".join(clean_lines) + "\n").encode("utf-8"))
            added.add("assets/audio/voice/manifest.jsonl")

            # 6. UI (gui + remake_ui)
            for kind in ("gui", "remake_ui"):
                base = ui_dir(inputs, kind, paths.get(kind))
                for p in sorted(base.rglob("*")):
                    if p.is_file() and not any(part.startswith(".") for part in p.relative_to(base).parts):
                        rel = p.relative_to(base).as_posix()
                        write_file(zf, f"assets/ui/{kind}/{rel}", p, scrub=True)

            # 7. Flowchart preview thumbnails (320x180 WebP without metadata)
            sdir = shots_dir(inputs, paths.get("shots"), out_dir / "shots")
            if sdir.is_dir():
                for node in sorted(chart["nodes"]):
                    shot = next(
                        (p for kind in ("picked", "b_tachi", "a_bg") for ext in ("png", "webp")
                         if (p := sdir / f"{node}_{kind}.{ext}").is_file()),
                        None,
                    )
                    if not shot:
                        continue
                    with Image.open(shot) as im:
                        thumb = ImageOps.fit(im.convert("RGB"), SHOT_SIZE, RESAMPLE)
                        buf = io.BytesIO()
                        thumb.save(buf, format="WEBP", quality=85, method=6)
                    arc = f"assets/shots/{node}_picked.webp"
                    if arc not in added:
                        added.add(arc)
                        add_bytes(zf, arc, buf.getvalue())

        audit_assets_zip(archive)
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        archive.replace(output_zip)
        print(f"已导出：{output_zip} (sha256: {digest})")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=ROOT / "config.local.toml")
    parser.add_argument("--build-dir", type=Path, default=ROOT / "build")
    parser.add_argument("--output", type=Path, default=ROOT / "dist/Tsukihime-Remaster-assets.zip")
    parser.add_argument("--audit", type=Path, help="仅对已有素材包执行隐私与元数据审计")
    args = parser.parse_args()
    if args.audit:
        audit_assets_zip(args.audit.resolve())
        return
    export_assets(args.config, args.build_dir.resolve(), args.output.resolve())


if __name__ == "__main__":
    main()
