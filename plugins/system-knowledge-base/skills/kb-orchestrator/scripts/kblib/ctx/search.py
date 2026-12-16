"""Keyword search over code and documents (BM25 over definition-sized chunks).

Identifiers are split (camelCase, snake_case, kebab-case) so a query such as "refund approval"
finds approveRefund, REFUND_APPROVAL_LIMIT and refund_approval.py. Symbol names and paths weigh
more than body text."""

import math
import os
import re
from collections import Counter, defaultdict

from ..common import read_json, read_text, write_json

SPLIT = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")
WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|\d+")
STOP = {"the", "and", "for", "with", "this", "that", "from", "are", "was", "not", "but", "you", "all", "can", "has", "have", "its", "into", "def",
        "self", "return", "public", "private", "static", "void", "new", "null", "none", "true", "false", "var", "let", "const", "function", "import",
        "class", "string", "int", "get", "set", "value", "type", "data", "if", "else", "in", "is", "of", "to", "a", "an", "on", "or", "be", "by", "it"}
K1, B = 1.2, 0.75
SEARCH_VERSION = 2


def terms(text):
    out = []
    for m in WORD.finditer(text):
        w = m.group(0)
        low = w.lower()
        parts = [p.lower() for p in SPLIT.findall(w.replace("_", " "))] if not w.isdigit() else [w]
        if len(parts) > 1 and low not in STOP and len(low) > 2:
            out.append(low)
        for p in parts:
            if len(p) > 1 and p not in STOP:
                out.append(p)
    return out


def _stem(t):
    for suf in ("ations", "ation", "ings", "ing", "ies", "ers", "ed", "es", "er", "s"):
        if len(t) > len(suf) + 3 and t.endswith(suf):
            return t[: -len(suf)] + ("y" if suf == "ies" else "")
    return t


def chunks(idx, max_lines=160, window=60):
    out = []
    for rel, f in idx["files"].items():
        if f["lang"] in ("csv", "json", "notebook") and f["tokens"] > 4000:
            continue
        lines = None
        syms = sorted(f["symbols"], key=lambda s: s["line"])
        spans = []
        if syms:
            for s in syms:
                a = s["line"]
                b = s.get("end") or a
                kids = [o["line"] for o in syms if o.get("parent") == s["qual"]]
                if kids:
                    b = max(a, min(kids) - 1)  # a container contributes its header; members are their own chunks
                if f["lang"] == "markdown":
                    nxt = [o["line"] for o in syms if o["line"] > a]
                    b = (min(nxt) - 1) if nxt else f["lines"]
                spans.append((a, min(b, a + max_lines), s["qual"]))
            first = min(s["line"] for s in syms)
            if first > 3:
                spans.append((1, min(first - 1, window), "(file header)"))
        else:
            n = max(1, f["lines"])
            for a in range(1, n + 1, window - 10):
                spans.append((a, min(n, a + window - 1), "(lines %d-%d)" % (a, min(n, a + window - 1))))
                if a + window - 1 >= n:
                    break
        for a, b, title in spans:
            out.append((rel, a, b, title))
    return out


def build(idx, cache_path):
    old = read_json(cache_path)
    if old and old.get("built_from") == idx.get("built_at") and old.get("version") == SEARCH_VERSION:
        return old
    docs, postings, df = [], defaultdict(list), Counter()
    text_cache = {}
    for rel, a, b, title in chunks(idx):
        if rel not in text_cache:
            text_cache = {rel: read_text(os.path.join(idx["root"], rel)).split("\n")}
        seg = "\n".join(text_cache[rel][a - 1:b])
        tf = Counter(_stem(t) for t in terms(seg))
        boost = Counter(_stem(t) for t in terms(title + " " + rel.replace("/", " ").replace(".", " ")))
        for t, c in boost.items():
            tf[t] += 3 * c
        n = sum(tf.values())
        if not n:
            continue
        di = len(docs)
        docs.append([rel, a, b, title, n])
        for t, c in tf.items():
            postings[t].append([di, c])
            df[t] += 1
    avg = (sum(d[4] for d in docs) / float(len(docs))) if docs else 1.0
    data = {"version": SEARCH_VERSION, "built_from": idx.get("built_at"), "docs": docs, "postings": postings, "avg": avg}
    write_json(cache_path, data, indent=None)
    return data


def search(idx, data, query, k=10, kinds=None, tests=True):
    q = [_stem(t) for t in terms(query)]
    if not q:
        return []
    N = len(data["docs"]) or 1
    score = defaultdict(float)
    matched = defaultdict(set)
    for t in set(q):
        posts = data["postings"].get(t)
        if not posts:
            continue
        idf = math.log(1 + (N - len(posts) + 0.5) / (len(posts) + 0.5))
        for di, c in posts:
            dl = data["docs"][di][4]
            score[di] += idf * c * (K1 + 1) / (c + K1 * (1 - B + B * dl / data["avg"]))
            matched[di].add(t)
    # reward chunks that match more of the distinct query terms
    qn = len(set(q))
    ranked = sorted(score, key=lambda d: -(score[d] * (0.5 + len(matched[d]) / float(qn))))
    out, per_file = [], Counter()
    for di in ranked:
        rel, a, b, title, _n = data["docs"][di]
        f = idx["files"].get(rel, {})
        if not tests and f.get("test"):
            continue
        if per_file[rel] >= 3:
            continue
        per_file[rel] += 1
        out.append({"path": rel, "start": a, "end": b, "title": title, "score": round(score[di], 3), "matched": sorted(matched[di])})
        if len(out) >= k:
            break
    return out


def snippet(idx, hit, query, max_lines=6):
    lines = read_text(os.path.join(idx["root"], hit["path"])).split("\n")[hit["start"] - 1:hit["end"]]
    qs = set(_stem(t) for t in terms(query))
    picked = []
    for i, ln in enumerate(lines):
        if qs & set(_stem(t) for t in terms(ln)):
            picked.append((hit["start"] + i, ln.rstrip()))
        if len(picked) >= max_lines:
            break
    if not picked:
        picked = [(hit["start"] + i, ln.rstrip()) for i, ln in enumerate(lines[:3])]
    return picked
