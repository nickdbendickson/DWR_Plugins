#!/usr/bin/env python3
"""Copy Boann into DamSafety_Core/boann from the boann repository, and keep its two records:
DamSafety_Core/boann/FILES.json (BOANN_VERSION and {path: sha256} of every file of the one copy of
Boann: hydro/ = the flood engine, grid/ = BoannGrid, .py, .metal, .cpp, .h and README alike) and
BOANN.lock at the repository root (the boann repository commit the copy came from).

    python3 tools/boann_files.py --vendor ../boann --commit <sha>
                                           # replace the copy with boann/ at <sha> (git archive of
                                           # that commit, never a working tree) and write BOANN.lock
    python3 tools/boann_files.py --check   # exit 1 when FILES.json or BOANN.lock is stale
    python3 tools/boann_files.py           # rewrite FILES.json only (BOANN.lock then fails --check)

Boann is edited in its own repository (github.com/nickdbendickson/boann) and copied here. Do not
edit the copy: change boann, then re-vendor. BOANN.lock holds the sha256 of FILES.json as vendored,
so a hand edit to the copy, even one that also rewrites FILES.json, fails tools/ci_checks.py.

tools/ci_checks.py also holds the rest of "one Boann copy" (DamSafety Core 1.7.0): no plugin keeps
a copy (its core/metalflood or core/metalterrain is only the alias shim), and when any engine
file's hash differs from the base branch's FILES.json, BOANN_VERSION must differ too. DamIT vendors
this copy by commit (its own BOANN.lock). Pure stdlib (+ git for --vendor)."""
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
PACKAGE_REL = "DamSafety_Core/boann"
PACKAGE = os.path.join(ROOT, *PACKAGE_REL.split("/"))
FILES_NAME = "FILES.json"
LOCK_NAME = "BOANN.lock"                          # at the repository root
REPO = "nickdbendickson/boann"
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
SKIP_DIRS = ("__pycache__", "prebuilt")          # build output, never committed
SKIP_SUFFIX = (".pyc", ".pyo", ".so", ".dll", ".dylib", ".metallib", ".air")
VERSION_RE = re.compile(r'^BOANN_VERSION\s*=\s*"([^"]+)"', re.M)


def boann_version(folder=PACKAGE):
    with open(os.path.join(folder, "hydro", "version.py"), encoding="utf-8") as f:
        m = VERSION_RE.search(f.read())
    return m.group(1) if m else ""


def files(folder=PACKAGE):
    """{posix path relative to folder: sha256} for every shipped file, sorted."""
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


def manifest(folder=PACKAGE):
    return {"boann_version": boann_version(folder), "files": files(folder)}


def manifest_text(folder=PACKAGE):
    return json.dumps(manifest(folder), indent=1, sort_keys=True) + "\n"


def check(folder=PACKAGE):
    """Problems (strings); [] when FILES.json matches the files."""
    path = os.path.join(folder, FILES_NAME)
    if not os.path.isfile(path):
        return ["{} missing (run: python3 tools/boann_files.py)".format(
            os.path.relpath(path, ROOT))]
    with open(path, encoding="utf-8") as f:
        have = f.read()
    if have != manifest_text(folder):
        return ["{} is stale: does not match Boann's files (run: python3 "
                "tools/boann_files.py)".format(os.path.relpath(path, ROOT))]
    return []


def _files_sha256(folder=PACKAGE):
    """sha256 of FILES.json as it is on disk ("" when missing)."""
    try:
        with open(os.path.join(folder, FILES_NAME), "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return ""


def lock_text(commit, folder=PACKAGE, repo=REPO):
    return json.dumps({"repo": repo, "commit": commit, "boann_version": boann_version(folder),
                       "files_sha256": _files_sha256(folder)}, indent=1, sort_keys=True) + "\n"


def lock_problems(folder=PACKAGE, root=ROOT):
    """Problems (strings); [] when BOANN.lock names a boann commit and the copy is still the one
    vendored from it (same BOANN_VERSION, same FILES.json)."""
    path = os.path.join(root, LOCK_NAME)
    how = "re-vendor: python3 tools/boann_files.py --vendor <boann clone> --commit <sha>"
    try:
        with open(path, encoding="utf-8") as f:
            rec = json.load(f)
    except OSError:
        return ["{} missing ({})".format(LOCK_NAME, how)]
    except ValueError:
        return ["{} is not valid JSON".format(LOCK_NAME)]
    out = []
    if not SHA_RE.match(str(rec.get("commit", ""))):
        out.append("{}: commit {!r} is not a full boann commit SHA".format(
            LOCK_NAME, rec.get("commit")))
    if rec.get("boann_version") != boann_version(folder):
        out.append("{} says Boann {} but {}/hydro/version.py says {} ({})".format(
            LOCK_NAME, rec.get("boann_version"), PACKAGE_REL, boann_version(folder), how))
    elif rec.get("files_sha256") != _files_sha256(folder):
        out.append("{}/ is not the copy {} names: Boann is edited in the boann repository and "
                   "copied here, never edited here ({})".format(PACKAGE_REL, LOCK_NAME, how))
    return out


def vendor(checkout, commit, folder=PACKAGE, root=ROOT):
    """Replace the copy with boann/ of a commit in a boann clone (git archive, so local edits in
    that clone never come along), each file checked against that commit's FILES.json, then write
    BOANN.lock. Build output is neither copied from the commit (a release commit of boann carries
    prebuilt libraries) nor removed from the copy (SKIP_DIRS). Returns the commit."""
    full = subprocess.check_output(["git", "-C", checkout, "rev-parse", "--verify",
                                    commit + "^{commit}"], text=True).strip()
    data = subprocess.check_output(["git", "-C", checkout, "archive", "--format=tar", full,
                                    "--", "boann"])
    tmp = tempfile.mkdtemp(prefix="boann_vendor_")
    try:
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            for m in tar.getmembers():
                if not (m.isfile() or m.isdir()) or m.name.startswith("/") or ".." in m.name.split("/"):
                    raise SystemExit("unexpected archive member {!r}".format(m.name))
            if hasattr(tarfile, "data_filter"):          # Python 3.12+: refuse odd members
                tar.extractall(tmp, filter="data")
            else:
                tar.extractall(tmp)
        src = os.path.join(tmp, "boann")
        for d, subdirs, names in os.walk(src):       # build output a commit may carry stays out
            for sub in [x for x in subdirs if x in SKIP_DIRS]:
                shutil.rmtree(os.path.join(d, sub))
                subdirs.remove(sub)
            for name in names:
                if name.endswith(SKIP_SUFFIX):
                    os.remove(os.path.join(d, name))
        problems = check(src)
        if problems:
            raise SystemExit("boann at {} does not match its own FILES.json: {}".format(
                full, "; ".join(problems)))
        for d, subdirs, names in os.walk(folder):
            subdirs[:] = [s for s in subdirs if s not in SKIP_DIRS]
            for name in names:
                os.remove(os.path.join(d, name))
        shutil.copytree(src, folder, dirs_exist_ok=True)
        for d, subdirs, names in os.walk(folder, topdown=False):
            if d != folder and not os.listdir(d):
                os.rmdir(d)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    with open(os.path.join(root, LOCK_NAME), "w", encoding="utf-8") as f:
        f.write(lock_text(full, folder))
    return full


def version_problems(base_manifest, head_manifest):
    """[] unless an engine file changed (added, removed or edited) against the base while
    BOANN_VERSION stayed the same. Either manifest may be None (no base yet: nothing to compare)."""
    if not base_manifest or not head_manifest:
        return []
    bf, hf = base_manifest.get("files") or {}, head_manifest.get("files") or {}
    changed = sorted(k for k in set(bf) | set(hf) if bf.get(k) != hf.get(k))
    if changed and base_manifest.get("boann_version") == head_manifest.get("boann_version"):
        return ["Boann's files changed against the base ({}{}) but BOANN_VERSION is still {} "
                "(bump DamSafety_Core/boann/hydro/version.py: MAJOR when a result moves, MINOR for "
                "a new solver/option/output, PATCH otherwise; then python3 tools/boann_files.py)"
                .format(", ".join(changed[:5]), " ..." if len(changed) > 5 else "",
                        head_manifest.get("boann_version"))]
    return []


def write(folder=PACKAGE):
    """Rewrite FILES.json; True when it changed."""
    path = os.path.join(folder, FILES_NAME)
    want = manifest_text(folder)
    have = ""
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            have = f.read()
    if want == have:
        return False
    with open(path, "w", encoding="utf-8") as f:
        f.write(want)
    return True


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="verify only; exit 1 when stale")
    ap.add_argument("--vendor", metavar="CHECKOUT", help="boann clone to copy from")
    ap.add_argument("--commit", help="boann commit to vendor (with --vendor)")
    args = ap.parse_args(argv)
    if args.check:
        problems = check() + lock_problems()
        for p in problems:
            print("STALE: " + p)
        print("boann FILES.json and BOANN.lock: {}".format("stale" if problems else "ok"))
        return 1 if problems else 0
    if args.vendor:
        if not args.commit:
            ap.error("--vendor needs --commit")
        full = vendor(args.vendor, args.commit)
        print("vendored Boann {} at {} into {}".format(boann_version(), full, PACKAGE_REL))
        return 0
    print("wrote {}".format(os.path.relpath(os.path.join(PACKAGE, FILES_NAME), ROOT))
          if write() else "FILES.json already current")
    return 0


if __name__ == "__main__":
    sys.exit(main())
