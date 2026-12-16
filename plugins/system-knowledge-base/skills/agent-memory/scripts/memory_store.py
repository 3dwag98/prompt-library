#!/usr/bin/env python3
"""A small, file-backed, time-aware memory for agents.

Facts are statements about a subject: (subject, predicate, value), with a kind,
a source, a confidence, and a validity interval. Writing a new value for the
same subject and predicate closes the old one instead of overwriting it, so
the store can answer "what is true now" and "what was true on a date".

  add --subject S --predicate P --value V [--kind K] [--source SRC] [--confidence 0.9] [--valid-from DATE] [--tags a,b]
  get --subject S [--predicate P] [--as-of DATE] [--history]
  list [--kind K] [--subject S] [--all]
  search "words" [-k 10] [--as-of DATE]
  forget --id ID --reason "..." [--purge]          close a fact (or erase it, for personal data)
  consolidate [--archive-after-days 180] [--min-confidence 0.3]
  export --out memory.md [--subject S] [--kind K] [--as-of DATE]
  offload <file|-> --dir DIR [--label NAME]       save a large output to a file; print a pointer, size and a short preview

Kinds: fact, preference, decision, episode, and for agents that model mental
states: belief, desire, intention.

The store is a folder (--store, default $AGENT_MEMORY or ./.agent-memory) with
facts.jsonl (current and closed facts) and archive.jsonl. Python 3.8+, standard library only.
"""

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "context-engineering", "scripts"))
import ctxio as C  # noqa: E402

KINDS = ["fact", "preference", "decision", "episode", "belief", "desire", "intention"]
SECRET = re.compile(r"(?i)(password|passwd|secret|api[_-]?key|token|private[_-]?key)\s*[:=]\s*\S+|-----BEGIN [A-Z ]*PRIVATE KEY-----|\bAKIA[0-9A-Z]{16}\b"
                    r"|\bsk-[A-Za-z0-9_-]{20,}|\bgh[pousr]_[A-Za-z0-9]{30,}|\bgithub_pat_[A-Za-z0-9_]{30,}|\bxox[abpr]-[A-Za-z0-9-]{10,}"
                    r"|\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")
SECRET_NAME = re.compile(r"(?i)\b(password|passwd|passphrase|secret|api[ _-]?key|access[ _-]?key|token|private[ _-]?key|credential)s?\b")


def now():
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0, tzinfo=None).isoformat() + "Z"


def today():
    return dt.datetime.now(dt.timezone.utc).date().isoformat()


class Store(object):
    def __init__(self, path):
        self.path = path
        self.facts_file = os.path.join(path, "facts.jsonl")
        self.archive_file = os.path.join(path, "archive.jsonl")
        self.facts = []
        if os.path.isfile(self.facts_file):
            with open(self.facts_file, encoding="utf-8") as fh:
                self.facts = [json.loads(l) for l in fh if l.strip()]

    def save(self):
        if not os.path.isdir(self.path):
            os.makedirs(self.path)
        tmp = self.facts_file + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            for f in self.facts:
                fh.write(json.dumps(f, ensure_ascii=False, sort_keys=True) + "\n")
        os.replace(tmp, self.facts_file)

    @staticmethod
    def key(subject, predicate):
        return (subject.strip().lower(), predicate.strip().lower())

    def open_fact(self, subject, predicate):
        k = self.key(subject, predicate)
        for f in reversed(self.facts):
            if self.key(f["subject"], f["predicate"]) == k and not f.get("valid_to") and not f.get("forgotten"):
                return f
        return None

    def add(self, subject, predicate, value, kind="fact", source=None, confidence=1.0, valid_from=None, tags=None):
        v = str(value or "")
        if SECRET.search(v) or (SECRET_NAME.search(predicate or "") and re.match(r"^\S{8,}$", v.strip()) and not re.search(r"(?i)^(env|vault|ssm|secretsmanager|keychain|\$)", v.strip())):
            raise SystemExit("Refused: the value looks like a credential. Store a reference to where it is kept instead.")
        valid_from = valid_from or today()
        cur = self.open_fact(subject, predicate)
        if cur and str(cur["value"]).strip() == str(value).strip():
            srcs = cur.setdefault("sources", [])
            if source and source not in srcs:
                srcs.append(source)
            cur["confidence"] = max(cur.get("confidence", 0), confidence)
            cur["confirmed_at"] = now()
            return cur, "confirmed"
        fid = hashlib.sha1(("%s|%s|%s|%s" % (subject, predicate, value, now())).encode("utf-8")).hexdigest()[:10]
        new = {"id": fid, "subject": subject.strip(), "predicate": predicate.strip(), "value": value, "kind": kind,
               "sources": [source] if source else [], "confidence": confidence, "valid_from": valid_from, "valid_to": None,
               "recorded_at": now(), "tags": tags or []}
        status = "added"
        if cur:
            cur["valid_to"] = valid_from
            cur["superseded_by"] = fid
            new["supersedes"] = cur["id"]
            status = "superseded %s" % cur["id"]
        self.facts.append(new)
        return new, status

    def valid(self, f, as_of=None):
        if f.get("forgotten"):
            return False
        if as_of is None:
            return not f.get("valid_to")
        return f["valid_from"] <= as_of and (not f.get("valid_to") or as_of < f["valid_to"])

    def get(self, subject, predicate=None, as_of=None, history=False):
        s = subject.strip().lower()
        out = [f for f in self.facts if f["subject"].lower() == s and (predicate is None or f["predicate"].lower() == predicate.strip().lower())]
        if not history:
            out = [f for f in out if self.valid(f, as_of)]
        return sorted(out, key=lambda f: (f["predicate"].lower(), f["valid_from"], f["recorded_at"]))

    def search(self, query, k=10, as_of=None):
        cand = [f for f in self.facts if self.valid(f, as_of)]
        docs = ["%s %s %s %s" % (f["subject"], f["predicate"], f["value"], " ".join(f.get("tags") or [])) for f in cand]
        scores = C.bm25_scores(query, docs)
        ranked = sorted(zip(cand, scores), key=lambda x: -x[1])
        return [(f, s) for f, s in ranked[:k] if s > 0]

    def forget(self, fid, reason, purge=False):
        for i, f in enumerate(self.facts):
            if f["id"] == fid:
                if purge:
                    del self.facts[i]
                    return "erased"
                f["forgotten"] = {"at": now(), "reason": reason}
                f["valid_to"] = f.get("valid_to") or today()
                return "closed"
        raise SystemExit("No fact with id %s" % fid)

    def consolidate(self, archive_after_days=180, min_confidence=0.3):
        cutoff = (dt.datetime.now(dt.timezone.utc).date() - dt.timedelta(days=archive_after_days)).isoformat()
        keep, archive, low = [], [], []
        for f in self.facts:
            if f.get("valid_to") and f["valid_to"] < cutoff:
                archive.append(f)
            else:
                keep.append(f)
                if not f.get("valid_to") and f.get("confidence", 1) < min_confidence:
                    low.append(f)
        # duplicates: same subject, predicate and value open twice (e.g. merged from two stores)
        seen, dups = {}, []
        for f in keep:
            if f.get("valid_to"):
                continue
            k = self.key(f["subject"], f["predicate"]) + (str(f["value"]).strip().lower(),)
            if k in seen:
                dups.append(f)
                seen[k].setdefault("sources", []).extend(x for x in f.get("sources", []) if x not in seen[k].get("sources", []))
            else:
                seen[k] = f
        keep = [f for f in keep if f not in dups]
        conflicts = {}
        for f in keep:
            if not f.get("valid_to") and not f.get("forgotten"):
                conflicts.setdefault(self.key(f["subject"], f["predicate"]), []).append(f)
        conflicts = {k: v for k, v in conflicts.items() if len(v) > 1}
        if archive:
            with open(self.archive_file, "a", encoding="utf-8") as fh:
                for f in archive:
                    fh.write(json.dumps(f, ensure_ascii=False, sort_keys=True) + "\n")
        self.facts = keep
        return {"archived": len(archive), "merged_duplicates": len(dups), "low_confidence": [f["id"] for f in low],
                "conflicts": [{"subject": k[0], "predicate": k[1], "ids": [f["id"] for f in v]} for k, v in conflicts.items()]}

    def export(self, subject=None, kind=None, as_of=None):
        rows = [f for f in self.facts if self.valid(f, as_of) and (subject is None or f["subject"].lower() == subject.lower())
                and (kind is None or f.get("kind") == kind)]
        by_subject = {}
        for f in rows:
            by_subject.setdefault(f["subject"], []).append(f)
        lines = ["# Memory%s" % ((" as of %s" % as_of) if as_of else ""), "",
                 "Facts with their source and the date they became true. Newer facts replace older ones; "
                 "verify anything marked with low confidence before acting on it.", ""]
        for s in sorted(by_subject, key=str.lower):
            lines.append("## %s" % s)
            for f in sorted(by_subject[s], key=lambda x: x["predicate"].lower()):
                conf = "" if f.get("confidence", 1) >= 0.8 else " (confidence %.1f)" % f.get("confidence", 1)
                kind_tag = "" if f.get("kind") in (None, "fact") else "[%s] " % f["kind"]
                src = "; ".join(f.get("sources") or []) or "no source"
                lines.append("- %s%s: %s%s - since %s, %s" % (kind_tag, f["predicate"], f["value"], conf, f["valid_from"], src))
            lines.append("")
        return "\n".join(lines)


def offload(text, folder, label=None):
    h = hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()[:8]
    name = "%s-%s.txt" % (re.sub(r"[^\w.-]+", "-", label or "output").strip("-")[:40] or "output", h)
    if not os.path.isdir(folder):
        os.makedirs(folder)
    path = os.path.join(folder, name)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    lines = text.splitlines()
    head = "\n".join(lines[:8])
    tail = "\n".join(lines[-4:]) if len(lines) > 12 else ""
    errs = [l.strip() for l in lines if re.search(r"(?i)\b(error|exception|failed|traceback)\b", l)][:3]
    out = ["[saved %d lines, ~%d tokens to %s]" % (len(lines), C.estimate_tokens(text), path), "first lines:", head]
    if tail:
        out += ["...", "last lines:", tail]
    if errs:
        out += ["error lines:"] + errs
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description="File-backed, time-aware memory for agents.")
    ap.add_argument("--store", default=os.environ.get("AGENT_MEMORY", ".agent-memory"))
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("add")
    p.add_argument("--subject", required=True)
    p.add_argument("--predicate", required=True)
    p.add_argument("--value", required=True)
    p.add_argument("--kind", choices=KINDS, default="fact")
    p.add_argument("--source")
    p.add_argument("--confidence", type=float, default=1.0)
    p.add_argument("--valid-from")
    p.add_argument("--tags", default="")
    p = sub.add_parser("get")
    p.add_argument("--subject", required=True)
    p.add_argument("--predicate")
    p.add_argument("--as-of")
    p.add_argument("--history", action="store_true")
    p = sub.add_parser("list")
    p.add_argument("--kind", choices=KINDS)
    p.add_argument("--subject")
    p.add_argument("--all", action="store_true", help="include closed facts")
    p = sub.add_parser("search")
    p.add_argument("query")
    p.add_argument("-k", type=int, default=10)
    p.add_argument("--as-of")
    p = sub.add_parser("forget")
    p.add_argument("--id", required=True)
    p.add_argument("--reason", required=True)
    p.add_argument("--purge", action="store_true", help="erase instead of closing (personal data, legal requests)")
    p = sub.add_parser("consolidate")
    p.add_argument("--archive-after-days", type=int, default=180)
    p.add_argument("--min-confidence", type=float, default=0.3)
    p = sub.add_parser("export")
    p.add_argument("--out", required=True)
    p.add_argument("--subject")
    p.add_argument("--kind", choices=KINDS)
    p.add_argument("--as-of")
    p = sub.add_parser("offload")
    p.add_argument("source")
    p.add_argument("--dir", required=True)
    p.add_argument("--label")
    a = ap.parse_args(argv)

    def show(f):
        state = "closed %s" % f["valid_to"] if f.get("valid_to") else "current"
        return "%s  %s | %s = %s  [%s, %s, since %s, %s]" % (f["id"], f["subject"], f["predicate"], f["value"], f.get("kind", "fact"),
                                                            state, f["valid_from"], ", ".join(f.get("sources") or []) or "no source")

    if a.cmd == "offload":
        text = sys.stdin.read() if a.source == "-" else open(a.source, encoding="utf-8", errors="replace").read()
        print(offload(text, a.dir, a.label))
        return 0
    st = Store(a.store)
    if a.cmd == "add":
        f, status = st.add(a.subject, a.predicate, a.value, a.kind, a.source, a.confidence, a.valid_from,
                           [t.strip() for t in a.tags.split(",") if t.strip()])
        st.save()
        print("%s: %s" % (status, show(f)))
    elif a.cmd == "get":
        for f in st.get(a.subject, a.predicate, a.as_of, a.history):
            print(show(f))
    elif a.cmd == "list":
        for f in st.facts:
            if (a.all or st.valid(f)) and (not a.kind or f.get("kind") == a.kind) and (not a.subject or f["subject"].lower() == a.subject.lower()):
                print(show(f))
    elif a.cmd == "search":
        for f, s in st.search(a.query, a.k, a.as_of):
            print("%5.2f  %s" % (s, show(f)))
    elif a.cmd == "forget":
        print(st.forget(a.id, a.reason, a.purge))
        st.save()
    elif a.cmd == "consolidate":
        r = st.consolidate(a.archive_after_days, a.min_confidence)
        st.save()
        print(json.dumps(r, indent=2))
    elif a.cmd == "export":
        text = st.export(a.subject, a.kind, a.as_of)
        d = os.path.dirname(os.path.abspath(a.out))
        if not os.path.isdir(d):
            os.makedirs(d)
        with open(a.out, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
        print("wrote %s (~%d tokens)" % (a.out, C.estimate_tokens(text)))
    else:
        ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
