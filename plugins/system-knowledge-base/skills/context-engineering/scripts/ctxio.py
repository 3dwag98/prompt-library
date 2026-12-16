#!/usr/bin/env python3
"""Read a context dump into segments, estimate tokens, and share small text helpers.

A context dump is whatever was (or will be) sent to a model:
  * JSON: a list of messages [{"role", "content"}], or an object with "messages"
    and optional "system" and "tools"; content may be a string or a list of
    blocks (text, tool_use / tool_call, tool_result, image, document);
  * JSONL: one message or event per line;
  * Markdown or plain text: split at headings, or at "User:", "Assistant:",
    "Tool:", "System:" role markers.

Each segment is a dict: {i, role, kind, name, text, tokens, start} where kind is
one of system, tools, user, assistant, tool_call, tool_result, document, memory,
other, and start is the token offset of the segment in the whole context.

Python 3.8+, standard library only.
"""

import json
import os
import re
import sys

TOKEN_RE = re.compile(r"[A-Za-z]+|\d+|\n+|[^\sA-Za-z\d]|[ \t]+")
WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]+")
STOP = set("""a an and are as at be been but by can could did do does for from had has have how i if in into is it its
just may me might more most must my no not of on or our out shall should so some such than that the their them then
there these they this those to too up us was we were what when where which while who why will with would you your""".split())


def estimate_tokens(text):
    """Approximate token count for current subword tokenizers: long words split
    every ~6 letters, numbers every 3 digits, punctuation one each."""
    n = 0.0
    for m in TOKEN_RE.finditer(text or ""):
        w = m.group(0)
        c = w[0]
        if c.isalpha():
            n += 1 + (len(w) - 1) // 6
        elif c.isdigit():
            n += 1 + (len(w) - 1) // 3
        elif c == "\n":
            n += 1 if len(w) > 1 else 0.5
        elif c in " \t":
            n += 0 if len(w) == 1 else 0.5
        else:
            n += 1
    return int(round(n))


def words(text):
    return [w.lower() for w in WORD_RE.findall(text or "")]


def content_words(text):
    return [w for w in words(text) if w not in STOP and len(w) > 2]


def sentences(text):
    parts = re.split(r"(?<=[.!?])\s+|\n\s*[-*]\s+|\n{2,}", text or "")
    return [p.strip() for p in parts if p and p.strip()]


# --------------------------------------------------------------------------
# Loading
# --------------------------------------------------------------------------

ROLE_KIND = {"system": "system", "developer": "system", "user": "user", "human": "user", "assistant": "assistant", "ai": "assistant",
             "model": "assistant", "tool": "tool_result", "function": "tool_result", "observation": "tool_result",
             "document": "document", "retrieval": "document", "memory": "memory"}


def _block_text(b):
    if isinstance(b, str):
        return b
    if not isinstance(b, dict):
        return json.dumps(b)
    t = b.get("type")
    if t in ("text", "input_text", "output_text"):
        return b.get("text") or ""
    if t in ("tool_use", "tool_call", "function_call"):
        args = b.get("input", b.get("arguments", b.get("args")))
        return "%s(%s)" % (b.get("name") or "tool", args if isinstance(args, str) else json.dumps(args, ensure_ascii=False))
    if t in ("tool_result", "function_result"):
        c = b.get("content")
        if isinstance(c, list):
            return "\n".join(_block_text(x) for x in c)
        return c if isinstance(c, str) else json.dumps(c, ensure_ascii=False)
    if t in ("image", "image_url"):
        return "[image]"
    if t == "document":
        return b.get("text") or json.dumps(b.get("source", ""))[:2000]
    return b.get("text") or json.dumps(b, ensure_ascii=False)


def _segments_from_message(m):
    """One message may hold several blocks of different kinds; split them."""
    role = str(m.get("role") or m.get("type") or "other").lower()
    kind = ROLE_KIND.get(role, "other")
    content = m.get("content", m.get("text", ""))
    name = m.get("name") or m.get("tool_name") or ""
    out = []
    if isinstance(content, list):
        buf = []
        for b in content:
            t = b.get("type") if isinstance(b, dict) else None
            if t in ("tool_use", "tool_call", "function_call"):
                if buf:
                    out.append((role, kind, name, "\n".join(buf)))
                    buf = []
                out.append((role, "tool_call", b.get("name") or "", _block_text(b)))
            elif t in ("tool_result", "function_result"):
                if buf:
                    out.append((role, kind, name, "\n".join(buf)))
                    buf = []
                out.append((role, "tool_result", b.get("name") or b.get("tool_use_id") or "", _block_text(b)))
            else:
                buf.append(_block_text(b))
        if buf:
            out.append((role, kind, name, "\n".join(buf)))
    else:
        text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
        out.append((role, kind, name, text))
    for tc in m.get("tool_calls") or []:
        fn = tc.get("function") or tc
        out.append((role, "tool_call", fn.get("name") or "", "%s(%s)" % (fn.get("name") or "tool", fn.get("arguments") or "")))
    return out


MARKER = re.compile(r"^(system|user|human|assistant|ai|tool|observation|document|memory)\s*:\s*", re.I | re.M)
HEADING = re.compile(r"^#{1,4}\s+(.+)$", re.M)


def _segments_from_text(text):
    if len(MARKER.findall(text)) >= 2:
        pieces = MARKER.split(text)
        out = []
        if pieces[0].strip():
            out.append(("other", "other", "", pieces[0]))
        for j in range(1, len(pieces) - 1, 2):
            role = pieces[j].lower()
            out.append((role, ROLE_KIND.get(role, "other"), "", pieces[j + 1]))
        return out
    heads = list(HEADING.finditer(text))
    if heads:
        out = []
        if heads[0].start() > 0 and text[:heads[0].start()].strip():
            out.append(("other", "other", "", text[:heads[0].start()]))
        for k, h in enumerate(heads):
            end = heads[k + 1].start() if k + 1 < len(heads) else len(text)
            title = h.group(1).strip()
            low = title.lower()
            kind = "system" if "system" in low or "instruction" in low else "tools" if "tool" in low else \
                "memory" if "memory" in low or "notes" in low else "document" if any(x in low for x in ("doc", "retriev", "source", "reference")) else \
                "user" if "user" in low or "task" in low else "other"
            out.append((kind, kind, title, text[h.start():end]))
        return out
    paras = [p for p in re.split(r"\n{2,}", text) if p.strip()]
    return [("other", "other", "", p) for p in paras]


def load(path):
    """Return the list of segments of a context dump (see module docstring)."""
    if path == "-":
        raw = sys.stdin.read()
    else:
        with open(path, encoding="utf-8", errors="replace") as fh:
            raw = fh.read()
    items = []
    data = None
    stripped = raw.lstrip()
    if stripped.startswith(("[", "{")):
        try:
            data = json.loads(raw)
        except ValueError:
            data = None
    if data is None and stripped.startswith("{") and "\n" in stripped:
        rows = []
        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except ValueError:
                rows = None
                break
        data = rows
    if isinstance(data, dict):
        if data.get("system"):
            s = data["system"]
            items.append(("system", "system", "", s if isinstance(s, str) else "\n".join(_block_text(b) for b in s)))
        if data.get("tools"):
            for t in data["tools"]:
                fn = t.get("function", t) if isinstance(t, dict) else {}
                items.append(("tools", "tools", fn.get("name", ""), json.dumps(t, ensure_ascii=False)))
        msgs = data.get("messages") or data.get("conversation") or data.get("events") or []
        for m in msgs:
            if isinstance(m, dict):
                items.extend(_segments_from_message(m))
    elif isinstance(data, list):
        for m in data:
            if isinstance(m, dict):
                items.extend(_segments_from_message(m))
            elif isinstance(m, str):
                items.append(("other", "other", "", m))
    else:
        items = _segments_from_text(raw)
    segs, pos = [], 0
    for i, (role, kind, name, text) in enumerate(items):
        tok = estimate_tokens(text)
        segs.append({"i": i, "role": role, "kind": kind, "name": name, "text": text, "tokens": tok, "start": pos})
        pos += tok
    return segs


def total_tokens(segs):
    return sum(s["tokens"] for s in segs)


def label(seg, width=60):
    first = (seg["name"] or seg["text"].strip().split("\n", 1)[0] if seg["text"].strip() else seg["name"]) or ""
    first = re.sub(r"\s+", " ", first)
    return "#%d %s %s" % (seg["i"], seg["kind"], (first[:width] + ("..." if len(first) > width else "")))


SHINGLE_RE = re.compile(r"[A-Za-z0-9_]+")


def shingles(text, k=5):
    """Overlapping k-token windows (numbers included, so changed values count as changes)."""
    w = [t.lower() for t in SHINGLE_RE.findall(text or "")]
    return {" ".join(w[i:i + k]) for i in range(max(0, len(w) - k + 1))}


def jaccard(a, b):
    if not a or not b:
        return 0.0
    return len(a & b) / float(len(a | b))


def bm25_scores(query, docs, k1=1.4, b=0.75):
    """Relevance of each doc (list of strings) to query; plain BM25 over content words."""
    import math
    toks = [content_words(d) for d in docs]
    n = len(toks) or 1
    avg = (sum(len(t) for t in toks) / float(n)) or 1.0
    df = {}
    for t in toks:
        for w in set(t):
            df[w] = df.get(w, 0) + 1
    q = set(content_words(query))
    out = []
    for t in toks:
        tf = {}
        for w in t:
            tf[w] = tf.get(w, 0) + 1
        s = 0.0
        for w in q:
            if w in tf:
                idf = math.log(1 + (n - df[w] + 0.5) / (df[w] + 0.5))
                s += idf * tf[w] * (k1 + 1) / (tf[w] + k1 * (1 - b + b * len(t) / avg))
        out.append(s)
    return out


def write_json(path, data):
    d = os.path.dirname(os.path.abspath(path))
    if d and not os.path.isdir(d):
        os.makedirs(d)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
