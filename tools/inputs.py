"""Resolve input files for both categorized asset packs (assets/) and legacy workspace layouts."""
from pathlib import Path

ASSET_PREFIXES = (
    ("TsukiREbuild/web/assets/zh/img/", "images/remake/zh/"),
    ("TsukiREbuild/web/assets/img/", "images/remake/"),
    ("asset-mapping/generated/", "images/generated/"),
    ("tsukihime-2000/assets/", "images/classic/"),
    ("TsukiREbuild/web/assets/bgm/", "audio/bgm/"),
)


def pack_rel(legacy_rel):
    """Map a legacy workspace-relative path to its categorized asset-pack path."""
    for old, new in ASSET_PREFIXES:
        if legacy_rel.startswith(old):
            return new + legacy_rel[len(old):]
    return legacy_rel


def resolve_file(root, *candidates):
    """Return the first existing file under root (or absolute candidate), else the first path."""
    base = Path(root)
    resolved = [Path(c) if Path(c).is_absolute() else base / c for c in candidates]
    for path in resolved:
        if path.is_file():
            return path
    return resolved[0]


def resolve_dir(root, *candidates):
    base = Path(root)
    resolved = [Path(c) if Path(c).is_absolute() else base / c for c in candidates]
    for path in resolved:
        if path.is_dir():
            return path
    return resolved[0]


def script_path(root, name):
    return resolve_file(root, f"script/{name}", f"tsukihime-2000/script/{name}")


def voice_manifest_path(root):
    return resolve_file(root, "audio/voice/manifest.jsonl", "voice-dubbing/final_manifest.jsonl")


def mapped_asset_path(root, legacy_rel):
    mapped = pack_rel(legacy_rel)
    if mapped != legacy_rel:
        return resolve_file(root, mapped, legacy_rel)
    return resolve_file(root, legacy_rel)


def classic_bgm_ogg(root, track):
    path = Path(root) / f"audio/bgm/track{track:02d}.ogg"
    return path if path.is_file() else None


def classic_bgm_wav(root, track):
    return resolve_file(root, f"audio/bgm/track{track:02d}.wav", f"tsukihime-2000/audio/cd/track{track:02d}.wav")


def se_path(root, index):
    name = f"se_{index + 1:02d}.wav"
    return resolve_file(root, f"audio/se/{name}", f"tsukihime-2000/assets/wave/{name}")


def voices_dir(root, configured=None):
    cands = ([configured] if configured else []) + ["audio/voice"]
    return resolve_dir(root, *cands)


def ui_dir(root, kind, configured=None):
    cands = ([configured] if configured else []) + [f"ui/{kind}"]
    return resolve_dir(root, *cands)


def shots_dir(root, configured=None, fallback=None):
    cands = ([configured] if configured else []) + ["shots"]
    if fallback:
        cands.append(fallback)
    return resolve_dir(root, *cands)
