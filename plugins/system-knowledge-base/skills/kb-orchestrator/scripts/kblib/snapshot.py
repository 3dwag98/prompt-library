"""Analyse a fixed branch (master by default) of every repository, read-only.

Whatever is checked out in a developer's working copy (a feature branch,
uncommitted edits), the knowledge base describes the analysis branch. Each
git repository is resolved to that branch's commit and exported with
`git archive` into the workspace (`snapshots/<repo>/`); the scanners read the
export. The repository itself is never touched: `git archive`, `rev-parse`
and `log` only read the object database.

Modes (config `snapshot_mode`, per repo `snapshot`):
  auto      analyse in place when the working tree is clean and already on the
            analysis commit (no copy - useful for very large repositories);
            otherwise export (default)
  archive   always export
  in_place  never export; analyse the working tree as it is (flagged when it is
            not the analysis branch or has local changes)

Config: "analysis_branch": "master", "branch_fallbacks": ["main"], per repo "branch".
A repository without the analysis branch falls back (in order) and is flagged.
"""

import os
import re
import shutil
import subprocess
import tarfile

from .common import CRED_URL_RE, eprint, git, git_stamp, is_git_repo, now_iso, write_json


def _remote(path):
    remote = (git(path, "config", "--get", "remote.origin.url") or "").strip()
    remote = CRED_URL_RE.sub(lambda m: m.group(1), remote)
    return re.sub(r"(https?://)[^@/]+@", r"\1", remote)


def resolve_ref(path, wanted, fallbacks):
    """Return (ref, commit, used_fallback) for the first ref that exists."""
    order = []
    for b in [wanted] + [f for f in fallbacks if f != wanted]:
        if not b:
            continue
        order += [b] if b == "HEAD" else [b, "origin/" + b, "refs/remotes/origin/" + b]
    for ref in order:
        sha = (git(path, "rev-parse", "--verify", "--quiet", ref + "^{commit}") or "").strip()
        if sha:
            base = ref.replace("refs/remotes/", "").replace("origin/", "")
            return ref, sha, base != wanted
    return None, None, True


def _safe_extract(stream, dest):
    n = 0
    with tarfile.open(fileobj=stream, mode="r|") as tf:
        for m in tf:
            name = m.name.lstrip("./")
            if not name or name.startswith("/") or ".." in name.split("/"):
                continue
            target = os.path.join(dest, name)
            if m.isdir():
                os.makedirs(target, exist_ok=True)
                continue
            if not m.isfile():  # links, devices: skipped on purpose
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            src = tf.extractfile(m)
            if src is None:
                continue
            with open(target, "wb") as fh:
                shutil.copyfileobj(src, fh)
            n += 1
    return n


def export(path, ref, dest):
    tmp = dest + ".partial"
    if os.path.exists(tmp):
        shutil.rmtree(tmp)
    os.makedirs(tmp)
    proc = subprocess.Popen(["git", "-C", path, "archive", "--format=tar", ref], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        n = _safe_extract(proc.stdout, tmp)
    finally:
        proc.stdout.close()
        err = proc.stderr.read().decode("utf-8", "replace")
        proc.wait()
    if proc.returncode != 0:
        shutil.rmtree(tmp, ignore_errors=True)
        raise RuntimeError("git archive failed for %s %s: %s" % (path, ref, err.strip()[:300]))
    if os.path.exists(dest):
        shutil.rmtree(dest)
    os.replace(tmp, dest)
    return n


def snapshot_repo(ws, r, cfg, refresh=False):
    """Mutates and returns the repo record: path -> what to analyse; source_path, ref, commit, snapshot."""
    source = r.get("source_path") or r["path"]
    r["source_path"] = source
    wanted = r.get("branch") or cfg.get("analysis_branch") or "master"
    fallbacks = cfg.get("branch_fallbacks", ["main", "HEAD"])
    mode = r.get("snapshot") or cfg.get("snapshot_mode", "auto")
    r["analysis_branch"] = wanted
    r.pop("ref_warning", None)
    if not is_git_repo(source):
        r.update({"path": source, "ref": None, "commit": None, "snapshot": "not-git",
                  "ref_warning": "not a git repository - analysed the folder as it is; branch %s cannot be guaranteed" % wanted})
        return r
    ref, sha, fell_back = resolve_ref(source, wanted, fallbacks)
    if not ref:
        r.update({"path": source, "ref": None, "commit": None, "snapshot": "in_place",
                  "ref_warning": "no commit found for %s or fallbacks %s - analysed the working tree" % (wanted, ", ".join(fallbacks))})
        return r
    if fell_back:
        r["ref_warning"] = "branch %s not found - analysed %s (%s) instead" % (wanted, ref, sha[:12])
    stamp = git_stamp(source)
    on_commit = stamp.get("commit") == sha and not stamp.get("dirty")
    dest = str(ws.p("snapshots", r["name"]))
    if mode == "in_place" or (mode == "auto" and on_commit):
        r.update({"path": source, "ref": ref, "commit": sha, "snapshot": "in_place"})
        if not on_commit:
            r["ref_warning"] = ((r.get("ref_warning") + "; ") if r.get("ref_warning") else "") + \
                "snapshot_mode in_place but the working tree is %s - results may not match %s" % (
                    "dirty" if stamp.get("dirty") else "on %s" % (stamp.get("branch") or "another commit"), ref)
        if os.path.isdir(dest):
            shutil.rmtree(dest)
        return r
    marker = os.path.join(dest, ".kb-snapshot")
    current = open(marker).read().strip() if os.path.isfile(marker) else None
    if refresh or current != sha:
        n = export(source, ref, dest)
        with open(marker, "w") as fh:
            fh.write(sha + "\n")
        r["snapshot_files"] = n
    r.update({"path": dest, "ref": ref, "commit": sha, "snapshot": "archive"})
    return r


def snapshot_all(ws, repos, cfg, refresh=False):
    out = []
    for r in repos:
        try:
            snapshot_repo(ws, r, cfg, refresh=refresh)
        except RuntimeError as exc:
            r.update({"path": r.get("source_path") or r["path"], "snapshot": "failed", "ref_warning": str(exc)})
        out.append(r)
        if r.get("ref_warning"):
            eprint("warning: %s: %s" % (r["name"], r["ref_warning"]))
    write_json(ws.p("snapshots", "manifest.json"), {"generated_at": now_iso(), "repos": [
        {k: r.get(k) for k in ("name", "source_path", "path", "analysis_branch", "ref", "commit", "snapshot", "snapshot_files", "ref_warning")}
        for r in out]})
    return out


def git_source(r):
    """(path, ref) to run git history commands against for a repo record."""
    src = r.get("source_path") or r["path"]
    return src, (r.get("ref") or "HEAD")


def repo_stamp(r):
    """Git facts about what was analysed (the analysis ref, not the checkout)."""
    src, ref = git_source(r)
    if not is_git_repo(src):
        return {"git": False}
    commit = r.get("commit") or (git(src, "rev-parse", ref) or "").strip()
    date = (git(src, "log", "-1", "--format=%cI", commit) or "").strip() if commit else ""
    branch = (ref or "").replace("refs/remotes/", "").replace("origin/", "")
    return {"git": True, "commit": commit, "branch": branch, "remote": _remote(src), "last_commit_date": date,
            "dirty": False if r.get("snapshot") == "archive" else git_stamp(src).get("dirty"),
            "snapshot": r.get("snapshot"), "ref_warning": r.get("ref_warning")}
