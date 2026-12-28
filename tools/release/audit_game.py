"""Check ZIP integrity and inspect project payloads, including compressed Ren'Py scripts."""
import argparse
from pathlib import Path, PurePosixPath
import struct
import zipfile
import zlib

from source import find_private_hit, private_scanner


def script_chunks(raw):
    if not raw.startswith(b"RENPY RPC2"):
        raise ValueError("不支持的编译脚本格式")
    pos = 10
    while True:
        slot, start, length = struct.unpack_from("<III", raw, pos)
        if slot == 0:
            return
        if start + length > len(raw):
            raise ValueError("编译脚本数据不完整")
        yield zlib.decompress(raw[start:start + length])
        pos += 12


def unpack_rpyb(raw):
    for offset in (0, 16):
        if len(raw) > offset:
            try:
                return zlib.decompress(raw[offset:])
            except zlib.error:
                pass
    raise ValueError("不支持的 .rpyb 缓存格式")


def png_has_forbidden_chunks(raw):
    if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return False
    pos = 8
    while pos + 12 <= len(raw):
        ln, ctype = struct.unpack_from(">I4s", raw, pos)
        if ctype in (b"caBX", b"tEXt", b"iTXt", b"zTXt", b"eXIf", b"tIME"):
            return True
        pos += 12 + ln
    return False


def audit(archive):
    scanner = private_scanner()
    scripts = 0
    with zipfile.ZipFile(archive) as z:
        if z.testzip():
            raise ValueError("ZIP 校验失败")
        files = set(z.namelist())
        if not any(p.endswith("/game/core.rpyc") for p in files):
            raise ValueError("找不到游戏核心脚本")
        for name in files:
            path = PurePosixPath(name)
            if path.is_absolute() or ".." in path.parts or find_private_hit(name.encode(), scanner):
                raise ValueError(f"异常 ZIP 路径：{path.name}")
            if set(path.parts) & {"saves", "persistent", ".git", "__MACOSX"} or path.name.startswith("._") or path.name in {
                "log.txt", "errors.txt", "traceback.txt", ".DS_Store", "zz_autotest.rpyc"
            }:
                raise ValueError(f"发行包夹带开发文件：{name}")
            if name.endswith("/"):
                continue
            if path.name == "Info.plist" and find_private_hit(z.read(name), scanner):
                raise ValueError(f"应用元数据可能含私人信息：{name}")
            if "game" not in path.parts:
                continue
            if path.suffix in (".rpy", ".save", ".rpa"):
                raise ValueError(f"不应包含源文件、存档或未检查的归档：{name}")
            raw = z.read(name)
            if find_private_hit(raw, scanner):
                raise ValueError(f"游戏文件可能含私人信息：{name}")
            if path.suffix.lower() == ".png" and png_has_forbidden_chunks(raw):
                raise ValueError(f"PNG 含未清理的元数据或 C2PA 块：{name}")
            if path.suffix == ".rpyb" and find_private_hit(unpack_rpyb(raw), scanner):
                raise ValueError(f"编译缓存可能含私人信息：{name}")
            if path.suffix in (".rpyc", ".rpymc"):
                if any(find_private_hit(chunk, scanner) for chunk in script_chunks(raw)):
                    raise ValueError(f"编译脚本可能含私人信息：{name}")
                scripts += 1
    print(f"发行 ZIP 校验通过，检查了 {scripts} 份编译脚本。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    audit(parser.parse_args().archive)
