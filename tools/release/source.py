"""Audit Git candidates, or package only reviewed public source file types."""
import argparse
import getpass
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[2]
TOP = {"README.md", "config.example.toml", ".gitignore", ".python-version", "pyproject.toml", "uv.lock"}
TYPES = {
    ".github/workflows": {".yml"},
    "docs": {".md"},
    "game": {".rpy"},
    "data": {".json", ".md"},
    "tools": {".py"},
    "tests": {".py", ".rpy"},
}
FONT = {"game/fonts/SourceHanSansSC-Normal.otf", "game/fonts/SourceHanSansSC-LICENSE.txt"}
ICONS = {"projpic/icon.png", "projpic/icon.icns", "projpic/icon.ico"}

_FAST_TRIGGERS = (
    b"/users/",
    b"/home/",
    b":\\users\\",
    b"/var/folders/",
    b"private key-----",
    b"github_pat_",
    b"ghp_",
    b"gho_",
    b"ghu_",
    b"ghs_",
    b"ghr_",
    b"akia",
    b"sk-proj-",
    b"sk-live-",
)


_GENERIC_TERMS = {
    "localhost",
    "ubuntu",
    "debian",
    "centos",
    "fedora",
    "alpine",
    "admin",
    "ec2-user",
    "runner",
    "github",
    "gitlab",
    "bitbucket",
    "github.com",
    "gitlab.com",
    "bitbucket.org",
}


def _sh(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True).stdout.strip()
    except Exception:
        return ""


def allowed(name):
    return name in TOP | FONT | ICONS or (
        any(name.startswith(base + "/") and Path(name).suffix in suffixes for base, suffixes in TYPES.items())
        and not name.startswith(("game/gen/", "game/saves/", "game/cache/"))
    )


def private_scanner():
    """Build unified (literals, regex) scanner from local identity, SSH config, and TKHM_PRIVATE_TERMS."""
    terms = set(os.environ.get("TKHM_PRIVATE_TERMS", "").splitlines())
    user = getpass.getuser()
    home = str(Path.home()).rstrip("/\\")
    if len(home) >= 6:
        terms.add(home + "/")
        if "\\" in home:
            terms.add(home + "\\")
    if user and len(user) >= 5 and user != "root":
        terms.add(user)
    for cmd in (["whoami"], ["hostname"], ["git", "config", "--global", "user.name"], ["git", "config", "--global", "user.email"]):
        val = _sh(cmd)
        if val and len(val) >= 5 and val != "root":
            terms.add(val)
    if sys.platform == "darwin":
        for cmd in (["id", "-F"], ["scutil", "--get", "ComputerName"], ["scutil", "--get", "LocalHostName"]):
            val = _sh(cmd)
            if val and len(val) >= 5:
                terms.add(val)
    ssh_cfg = Path.home() / ".ssh/config"
    try:
        if ssh_cfg.is_file():
            for line in ssh_cfg.read_text(encoding="utf-8", errors="ignore").splitlines():
                parts = line.split()
                if len(parts) >= 2 and parts[0].lower() in ("host", "hostname", "user"):
                    terms |= {t for t in parts[1:] if len(t) >= 6 and "*" not in t and t.lower() not in _GENERIC_TERMS}
    except OSError:
        pass
    literals = sorted({t.encode("utf-8").lower() for t in terms if t and len(t) >= 4 and t.lower() not in _GENERIC_TERMS})
    rx = re.compile(
        rb"(?:/users/|/home/|/var/folders/)[\w.-]+/"
        rb"|[a-z]:\\users\\[\w.-]+\\"
        rb"|-----begin (?:rsa |openssh |ec )?private key-----"
        rb"|gh[pousr]_[a-z0-9]{28,}"
        rb"|github_pat_[a-z0-9_]{30,}"
        rb"|akia[0-9a-z]{16}"
        rb"|sk-(?:proj|live)-[a-z0-9_-]{20,}"
    )
    return literals, rx


def find_private_hit(raw, scanner):
    """Fast scan over raw bytes (case-insensitive) for personal info, paths, or credentials."""
    literals, rx = scanner
    low = raw.lower()
    for term in literals:
        if term in low:
            return term
    if any(tok in low for tok in _FAST_TRIGGERS):
        m = rx.search(low)
        if m:
            return m.group(0)
    return None


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--zip", action="store_true")
    args = cli.parse_args()
    result = subprocess.check_output(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=ROOT)
    names = sorted(os.fsdecode(p) for p in result.split(b"\0") if p)
    scanner = private_scanner()
    for name in names:
        path = ROOT / name
        if not allowed(name) or path.is_symlink() or not path.is_file():
            raise SystemExit(f"待提交路径需要审核：{name}")
        if find_private_hit(name.encode(), scanner) or find_private_hit(path.read_bytes(), scanner):
            raise SystemExit(f"可能含私人信息：{name}")
    # A staged version can differ from the currently visible file.
    staged = subprocess.check_output(["git", "diff", "--cached", "--diff-filter=ACMR", "--name-only", "-z"], cwd=ROOT)
    for raw_name in staged.split(b"\0"):
        if not raw_name:
            continue
        name = os.fsdecode(raw_name)
        content = subprocess.check_output(["git", "show", ":" + name], cwd=ROOT)
        entry = subprocess.check_output(["git", "ls-files", "--stage", "--", name], cwd=ROOT)
        if not allowed(name) or not entry.startswith((b"100644 ", b"100755 ")) or find_private_hit(content, scanner):
            raise SystemExit(f"暂存版本需要审核：{name}")
    print(f"源码候选检查通过，{len(names)} 个文件。")
    if args.zip:
        dest = ROOT / "dist"
        dest.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=dest) as tmp:
            archive = Path(tmp) / "Tsukihime-Remaster-source.zip"
            with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as out:
                for name in names:
                    data = (ROOT / name).read_bytes()
                    entry = zipfile.ZipInfo("Tsukihime-Remaster/" + name, date_time=(2020, 1, 1, 0, 0, 0))
                    entry.external_attr = 0o100644 << 16
                    out.writestr(entry, data, compress_type=zipfile.ZIP_DEFLATED)
            with zipfile.ZipFile(archive) as z:
                if z.testzip():
                    raise SystemExit("ZIP 校验失败")
            print(hashlib.sha256(archive.read_bytes()).hexdigest(), archive.name)
            archive.replace(dest / archive.name)


if __name__ == "__main__":
    main()
