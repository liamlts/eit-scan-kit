#!/usr/bin/env python3
"""Get the latest EIT scan kit from GitHub and put it over this copy.

Kept as they are: data/ (scans, settings, logs) and .venv/ (the installed Python packages). Everything
else (app/, arduino/, docs/, the double-click scripts, README) is replaced by the latest version. If the
list of packages (app/requirements.txt) changed, the new ones are installed into .venv.

  python app/update_kit.py               # from GitHub (needs the internet)
  python app/update_kit.py --zip FILE    # from a kit zip, e.g. off a USB stick
  python app/update_kit.py --check       # only say whether there is a newer version

Standard library only, so it works before and after Setup.
"""

import argparse
import json
import shutil
import ssl
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

REPO = "liamlts/eit-scan-kit"
BRANCH = "main"
ZIP_URL = f"https://github.com/{REPO}/archive/refs/heads/{BRANCH}.zip"
API_URL = f"https://api.github.com/repos/{REPO}/commits/{BRANCH}"
KIT = Path(__file__).resolve().parent.parent
KEEP = {"data", ".venv", ".git"}  # never touched
VERSION_FILE = (
    KIT / "kit_version.txt"
)  # "<commit> <date>" of the version in this folder
TIMEOUT_S = 60
NOT_VISIBLE = (
    f"GitHub has no kit at github.com/{REPO} that this computer may see: the repository is private "
    "(or was renamed). Ask your TA to make it public, or to give you the kit zip, then run: "
    "python app/update_kit.py --zip <the zip>"
)


class UpdateError(Exception):
    """Something the person running the update can act on."""


# ---------------------------------------------------------------- downloading
def _ssl_contexts():
    yield ssl.create_default_context()
    try:  # python.org Python on a Mac has no certificates until 'Install Certificates' is run
        import certifi  # pyright: ignore[reportMissingImports]

        yield ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        pass


def fetch(url, dest=None):
    """Bytes of url (or saved to dest). Falls back to curl when Python's certificates are missing."""
    req = urllib.request.Request(url, headers={"User-Agent": "eit-scan-kit-updater"})
    last = None
    for ctx in _ssl_contexts():
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT_S, context=ctx) as r:
                data = r.read()
            if dest is not None:
                Path(dest).write_bytes(data)
            return data
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise UpdateError(NOT_VISIBLE) from None
            raise UpdateError(f"GitHub answered {e.code} ({e.reason}).") from None
        except (urllib.error.URLError, ssl.SSLError, TimeoutError, OSError) as e:
            last = e
    curl = shutil.which("curl")
    if curl:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(dest) if dest is not None else Path(tmp) / "download"
            p = subprocess.run(
                [curl, "-fsSL", "--max-time", str(TIMEOUT_S), "-o", str(out), url],
                capture_output=True,
                text=True,
            )
            if p.returncode == 0:
                return out.read_bytes()
            if "404" in p.stderr:
                raise UpdateError(NOT_VISIBLE)
    raise UpdateError(
        f"Could not reach GitHub ({last}). Is this computer online? A lab network that blocks GitHub "
        "needs the zip instead: python app/update_kit.py --zip <the zip>"
    )


def latest_version():
    """(commit, date) of the newest kit on GitHub, or None if GitHub can't be asked."""
    try:
        info = json.loads(fetch(API_URL))
        return info["sha"][:7], info["commit"]["committer"]["date"][:10]
    except (UpdateError, ValueError, KeyError, TypeError):
        return None


def this_version():
    try:
        return VERSION_FILE.read_text().split()[:2]
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------- unpacking
def kit_root(extracted: Path):
    """The folder in the zip that holds the kit (GitHub puts it one level down)."""
    for cand in [extracted, *sorted(p for p in extracted.iterdir() if p.is_dir())]:
        if (cand / "app" / "eit_scan_gui.py").exists():
            return cand
    raise UpdateError(
        "That zip doesn't hold the EIT scan kit (no app/eit_scan_gui.py in it)."
    )


def install(new: Path):
    """Copy the new kit over this one, except data/ and .venv/. Returns (replaced, added) counts."""
    replaced = added = 0
    for src in new.rglob("*"):
        rel = src.relative_to(new)
        if rel.parts[0] in KEEP or not src.is_file():
            continue
        dst = KIT / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists() and dst.read_bytes() == src.read_bytes():
            pass
        else:
            replaced, added = (
                (replaced + 1, added) if dst.exists() else (replaced, added + 1)
            )
            shutil.copy2(src, dst)
        if dst.suffix == ".command":
            dst.chmod(0o755)  # Finder runs these only if they are executable
    return replaced, added


def venv_python():
    for p in (
        KIT / ".venv" / "Scripts" / "python.exe",
        KIT / ".venv" / "bin" / "python",
    ):
        if p.exists():
            return p
    return None


def update(zip_path=None):
    if (KIT / ".git").exists():
        raise UpdateError(
            "This folder is a git checkout (the TA's working copy): update it with 'git pull' instead."
        )
    req = KIT / "app" / "requirements.txt"
    old_req = req.read_text() if req.exists() else ""
    version = None
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        if zip_path is None:
            print(f"  Downloading the latest kit from github.com/{REPO} ...")
            version = latest_version()
            zip_path = tmp / "kit.zip"
            fetch(ZIP_URL, zip_path)
        try:
            with zipfile.ZipFile(zip_path) as z:
                z.extractall(tmp / "x")
        except (zipfile.BadZipFile, OSError) as e:
            raise UpdateError(f"Could not open the zip ({e}).") from None
        replaced, added = install(kit_root(tmp / "x"))
    if version:
        VERSION_FILE.write_text(f"{version[0]} {version[1]}\n")
    print(
        f"  Updated: {replaced} files replaced, {added} new. Your scans in data/ are untouched."
    )
    if version:
        print(f"  This kit is now version {version[1]} ({version[0]}).")
    if req.read_text() != old_req:
        py = venv_python()
        if py is None:
            print(
                "  The package list changed. Run 'Setup (run once)' to install the packages."
            )
        else:
            print("  The package list changed: installing the new packages ...")
            r = subprocess.run([str(py), "-m", "pip", "install", "-r", str(req)])
            if r.returncode:
                print(
                    "  pip could not install them (see above). Run 'Setup (run once)' when online."
                )


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else "")
    ap.add_argument(
        "--zip", type=Path, help="update from this kit zip instead of GitHub"
    )
    ap.add_argument(
        "--check", action="store_true", help="only say whether a newer version is there"
    )
    ap.add_argument(
        "--pause",
        action="store_true",
        help="wait for Enter at the end (double-click scripts)",
    )
    a = ap.parse_args()
    code = 0
    try:
        if a.check:
            new, have = latest_version(), this_version()
            if new is None:
                print(
                    f"  Can't ask GitHub about github.com/{REPO} (offline, or the repository is private)."
                )
            elif have and have[0] == new[0]:
                print(f"  Up to date ({new[1]}, {new[0]}).")
            else:
                print(f"  A newer kit is there: {new[1]} ({new[0]}). Run 'Update kit'.")
        else:
            update(a.zip)
    except UpdateError as e:
        print(f"  Not updated: {e}")
        code = 1
    if a.pause:
        input("  Press Enter to close. ")
    sys.exit(code)


if __name__ == "__main__":
    main()
