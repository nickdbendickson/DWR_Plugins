#!/usr/bin/env python3
"""Write DamSafety_Core/damsuite_core/FILES.json: the damsuite-core repo, commit and version this
vendored copy came from, and {path: sha256} of every file in it, so CI sees a hand edit and a
re-vendor records where the files came from.

    python3 tools/damsuite_core_files.py --vendor ../damsuite-core --commit <sha>
                                              # replace the copy with damsuite_core/ at <sha>
                                              # (git archive of that commit, never a working tree)
    python3 tools/damsuite_core_files.py      # rewrite FILES.json (same repo / commit)
    python3 tools/damsuite_core_files.py --check   # exit 1 when FILES.json is stale (ci_checks)

damsuite-core (github.com/nickdbendickson/damsuite-core) is the QGIS-free Python core of the
suite. DamSafety Core 1.26.0 carries one copy of its package, here; the Screening's core/ files that
damsuite-core pins byte for byte are the three-line shim onto
DamSafety_Core.damsuite_core.screening.science.<name> (tools/ci_checks.py checks both). Do not edit
the copy: change damsuite-core, then re-vendor. Besides the hashes, --check compares the few Core
damsuite files damsuite-core keeps its own byte copies of (CORE_TWINS) with DamSafety_Core/damsuite,
so an edit to one of them on this side asks for a re-vendor too. Pure stdlib (+ git for --vendor).
"""
import argparse
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PACKAGE_REL = "DamSafety_Core/damsuite_core"
PACKAGE = os.path.join(ROOT, *PACKAGE_REL.split("/"))
FILES_NAME = "FILES.json"
REPO = "nickdbendickson/damsuite-core"
SKIP_DIRS = ("__pycache__",)
SKIP_SUFFIX = (".pyc", ".pyo")
VERSION_RE = re.compile(r'^__version__\s*=\s*"([^"]+)"', re.M)
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
# {file in the vendored package: the DamSafety_Core file it is a byte copy of}
CORE_TWINS = {
    "damsuite/zipsafe.py": "DamSafety_Core/damsuite/zipsafe.py",
    "screening/damsuite/gdalsafe.py": "DamSafety_Core/damsuite/gdalsafe.py",
    "screening/damsuite/nodata_sample.py": "DamSafety_Core/damsuite/nodata_sample.py",
    "screening/damsuite/suitegpkg.py": "DamSafety_Core/damsuite/suitegpkg.py",
    "screening/damsuite/tm11_curves.py": "DamSafety_Core/damsuite/tm11_curves.py",
}


def core_version(folder=PACKAGE):
    with open(os.path.join(folder, "__init__.py"), encoding="utf-8") as f:
        m = VERSION_RE.search(f.read())
    return m.group(1) if m else ""


def files(folder=PACKAGE):
    """{posix path relative to folder: sha256} for every vendored file, sorted."""
    out = {}
    for d, subdirs, names in os.walk(folder):
        subdirs[:] = sorted(s for s in subdirs if s not in SKIP_DIRS and not s.startswith("."))
        for name in sorted(names):
            if name.startswith(".") or name.endswith(SKIP_SUFFIX):
                continue
            p = os.path.join(d, name)
            rel = os.path.relpath(p, folder).replace(os.sep, "/")
            if rel == FILES_NAME:
                continue
            with open(p, "rb") as f:
                out[rel] = hashlib.sha256(f.read()).hexdigest()
    return dict(sorted(out.items()))


def recorded(folder=PACKAGE):
    """FILES.json as a dict, or None when it is missing or unreadable."""
    try:
        with open(os.path.join(folder, FILES_NAME), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def manifest(folder=PACKAGE, commit=None, repo=REPO):
    if commit is None:
        commit = (recorded(folder) or {}).get("commit", "")
    return {"repo": repo, "commit": commit, "version": core_version(folder), "files": files(folder)}


def manifest_text(folder=PACKAGE, commit=None, repo=REPO):
    return json.dumps(manifest(folder, commit, repo), indent=1, sort_keys=True) + "\n"


def twin_problems(folder=PACKAGE, root=ROOT):
    """[] when every CORE_TWINS file is byte-identical to its DamSafety_Core/damsuite file."""
    out = []
    for rel, core_rel in sorted(CORE_TWINS.items()):
        a, b = os.path.join(folder, *rel.split("/")), os.path.join(root, *core_rel.split("/"))
        try:
            with open(a, "rb") as fa, open(b, "rb") as fb:
                same = fa.read() == fb.read()
        except OSError as e:
            out.append("{}/{} vs {}: {}".format(PACKAGE_REL, rel, core_rel, e))
            continue
        if not same:
            out.append("{}/{} differs from {} (damsuite-core keeps a byte copy of the Core file: "
                       "bring damsuite-core up to date and re-vendor)".format(PACKAGE_REL, rel, core_rel))
    return out


def check(folder=PACKAGE, root=ROOT):
    """Problems (strings); [] when FILES.json matches the files and names a commit."""
    path = os.path.join(folder, FILES_NAME)
    rel = os.path.relpath(path, root)
    if not os.path.isfile(path):
        return ["{} missing (run: python3 tools/damsuite_core_files.py --vendor ... --commit ...)"
                .format(rel)]
    rec = recorded(folder)
    if rec is None:
        return ["{} is not valid JSON".format(rel)]
    out = []
    if not SHA_RE.match(str(rec.get("commit", ""))):
        out.append("{}: commit {!r} is not a full damsuite-core commit SHA".format(
            rel, rec.get("commit")))
    with open(path, encoding="utf-8") as f:
        have = f.read()
    if have != manifest_text(folder, rec.get("commit", ""), rec.get("repo", REPO)):
        out.append("{} is stale: the vendored files were edited (re-vendor from damsuite-core: "
                   "python3 tools/damsuite_core_files.py --vendor <checkout> --commit <sha>)".format(rel))
    return out + twin_problems(folder, root)


def write(folder=PACKAGE, commit=None, repo=REPO):
    """Rewrite FILES.json; True when it changed."""
    path = os.path.join(folder, FILES_NAME)
    want = manifest_text(folder, commit, repo)
    have = ""
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            have = f.read()
    if want == have:
        return False
    with open(path, "w", encoding="utf-8") as f:
        f.write(want)
    return True


def vendor(checkout, commit, folder=PACKAGE):
    """Replace the vendored folder with damsuite_core/ of a commit in the damsuite-core clone
    (git archive, so local edits in that clone never come along), then write FILES.json."""
    full = subprocess.check_output(["git", "-C", checkout, "rev-parse", "--verify",
                                    commit + "^{commit}"], text=True).strip()
    data = subprocess.check_output(["git", "-C", checkout, "archive", "--format=tar", full,
                                    "--", "damsuite_core"])
    tmp = tempfile.mkdtemp(prefix="damsuite_core_")
    try:
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            for m in tar.getmembers():
                if not (m.isfile() or m.isdir()) or m.name.startswith("/") or ".." in m.name.split("/"):
                    raise SystemExit("unexpected archive member {!r}".format(m.name))
            if hasattr(tarfile, "data_filter"):          # Python 3.12+: refuse odd members
                tar.extractall(tmp, filter="data")
            else:
                tar.extractall(tmp)
        if os.path.isdir(folder):
            shutil.rmtree(folder)
        shutil.copytree(os.path.join(tmp, "damsuite_core"), folder)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    write(folder, full)
    return full


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="verify only; exit 1 when stale")
    ap.add_argument("--vendor", metavar="CHECKOUT", help="damsuite-core clone to copy from")
    ap.add_argument("--commit", help="damsuite-core commit to vendor (with --vendor)")
    args = ap.parse_args(argv)
    if args.check:
        problems = check()
        for p in problems:
            print("STALE: " + p)
        print("damsuite_core FILES.json: {}".format("stale" if problems else "ok"))
        return 1 if problems else 0
    if args.vendor:
        if not args.commit:
            ap.error("--vendor needs --commit")
        full = vendor(args.vendor, args.commit)
        print("vendored damsuite_core {} at {} into {}".format(core_version(), full, PACKAGE_REL))
        for p in twin_problems():
            print("WARNING: " + p)
        return 0
    print("wrote {}".format(os.path.relpath(os.path.join(PACKAGE, FILES_NAME), ROOT))
          if write() else "FILES.json already current")
    return 0


if __name__ == "__main__":
    sys.exit(main())
