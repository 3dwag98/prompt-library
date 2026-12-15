"""Views over a code index: ranked repository map, file outline, directory tree and overview."""

import os
from collections import Counter, defaultdict

from ..common import read_text
from . import index as I
from . import symbols as S

CODE_KINDS = {"function", "method", "class", "type", "impl", "constant", "resource", "data", "module", "variable", "output", "provider", "table",
              "view", "procedure", "trigger", "package", "object", "sequence", "index", "block"}


def _depth(s):
    return s["qual"].count(".") if s.get("parent") else 0


def _render_map(groups, idx, show_tokens=True):
    out = []
    for rel, syms in groups:
        f = idx["files"][rel]
        head = "%s%s" % (idx.get("_prefix", ""), rel)
        if show_tokens:
            head += "  [%s, ~%d tokens]" % (f["lang"], f["tokens"])
        out.append(head)
        prev_end = None
        for s in sorted(syms, key=lambda x: x["line"]):
            if prev_end is not None and s["line"] > prev_end + 1 and not (out and out[-1].endswith("...")):
                out.append("    ...")
            out.append("  %5d  %s%s" % (s.get("def_line", s["line"]), "  " * _depth(s), s["sig"] or s["name"]))
            prev_end = s.get("end", s["line"])
        out.append("")
    return "\n".join(out)


def repo_map(idx, budget=1500, focus_files=(), focus_terms=(), include_tests=False, include_docs=False):
    """Most important definitions first, as many as fit in the token budget, grouped by file."""
    fr = I.rank_files(idx, focus_files, focus_terms) if (focus_files or focus_terms) else (idx.get("rank") or I.rank_files(idx))
    score = I.rank_symbols(idx, fr)
    cands = []
    for rel, f in idx["files"].items():
        if f.get("test") and not include_tests:
            continue
        for s in f["symbols"]:
            if s["kind"] == "section" and not include_docs:
                continue
            if s["kind"] not in CODE_KINDS and s["kind"] != "section":
                continue
            bonus = 10.0 if rel in focus_files else 1.0
            cands.append((score.get((rel, s["qual"]), 0.0) * bonus, rel, s))
    cands.sort(key=lambda x: (-x[0], x[1], x[2]["line"]))

    def render(k):
        by_file = defaultdict(list)
        order = []
        for _sc, rel, s in cands[:k]:
            if rel not in by_file:
                order.append(rel)
            by_file[rel].append(s)
        return _render_map([(r, by_file[r]) for r in order], idx)

    lo, hi, best = 0, len(cands), ""
    while lo <= hi:
        mid = (lo + hi) // 2
        txt = render(mid)
        if I.estimate_tokens(txt) <= budget:
            best, lo = txt, mid + 1
        else:
            hi = mid - 1
    shown = len(set(l.split("  [")[0] for l in best.split("\n") if l and not l.startswith(" ")))
    fl = list(focus_files)
    focus = ", ".join(fl[:3] + list(focus_terms)[:6]) + ((" and %d more files" % (len(fl) - 3)) if len(fl) > 3 else "")
    hdr = "Repository map: %s (%d of %d files shown, ranked by how much the rest of the code depends on them%s)\n\n" % (
        idx["name"], shown, len(idx["files"]), ("; focused on " + focus) if focus else "")
    return hdr + best


def file_outline(idx, rel, with_body_lines=False):
    f = idx["files"].get(rel)
    if not f:
        return "No such file in the index: %s" % rel
    out = ["%s  [%s, %d lines, ~%d tokens, symbols by %s]" % (rel, f["lang"], f["lines"], f["tokens"], f.get("precision") or "n/a")]
    if f.get("doc"):
        out.append("  " + f["doc"])
    for s in sorted(f["symbols"], key=lambda x: x["line"]):
        span = "%d-%d" % (s.get("def_line", s["line"]), s.get("end", s["line"]))
        out.append("  %-9s %s%s%s" % (span, "  " * _depth(s), s["sig"] or s["name"], ("  -- " + s["doc"]) if s.get("doc") else ""))
    imps = idx.get("imports", {}).get(rel, [])
    rev = sorted(I.importers(idx).get(rel, ()))
    if imps:
        out.append("imports: " + ", ".join(imps[:20]))
    if rev:
        out.append("imported by: " + ", ".join(rev[:20]))
    tests = I.tests_for(idx, rel) if not f.get("test") else []
    if tests:
        out.append("tests: " + ", ".join(tests[:10]))
    for m in f.get("markers") or []:
        out.append("  ! line %d %s: %s" % (m["line"], m["kind"], m["text"]))
    return "\n".join(out)


def compressed(idx, rel):
    """Signatures-only text of a file (imports, definitions, first doc line)."""
    f = idx["files"][rel]
    text = read_text(os.path.join(idx["root"], rel))
    if not f["symbols"]:
        return None
    return "\n".join(S.outline_lines(text, f["lang"], f["symbols"]))


def tree(idx, max_depth=4, max_entries=60, with_tokens=True, paths=None):
    paths = sorted(paths if paths is not None else idx["files"].keys())
    toks = defaultdict(int)
    cnt = defaultdict(int)
    for p in paths:
        parts = p.split("/")
        for i in range(len(parts)):
            d = "/".join(parts[:i])
            toks[d] += idx["files"].get(p, {}).get("tokens", 0)
            cnt[d] += 1
    children = defaultdict(set)
    for p in paths:
        parts = p.split("/")
        for i in range(len(parts)):
            children["/".join(parts[:i])].add("/".join(parts[: i + 1]))
    lines = ["%s/%s" % (idx["name"], ("  (%d files, ~%d tokens)" % (cnt[""], toks[""])) if with_tokens else "")]

    def walk(d, prefix, depth):
        kids = sorted(children.get(d, ()), key=lambda x: (x not in children, x))
        shown = kids[:max_entries]
        for i, k in enumerate(shown):
            last = i == len(shown) - 1 and len(kids) <= max_entries
            name = k.rsplit("/", 1)[-1]
            is_dir = k in children
            meta = ""
            if with_tokens:
                meta = ("  (%d files, ~%d tok)" % (cnt[k], toks[k])) if is_dir else ("  (~%d tok)" % idx["files"].get(k, {}).get("tokens", 0))
            lines.append("%s%s%s%s%s" % (prefix, "`-- " if last else "|-- ", name, "/" if is_dir else "", meta))
            if is_dir and depth < max_depth:
                walk(k, prefix + ("    " if last else "|   "), depth + 1)
            elif is_dir and children.get(k):
                pass
        if len(kids) > max_entries:
            lines.append("%s`-- ... %d more" % (prefix, len(kids) - max_entries))

    walk("", "", 1)
    return "\n".join(lines)


def overview(idx, top=12):
    files = idx["files"]
    langs = Counter()
    ltok = Counter()
    for f in files.values():
        langs[f["lang"]] += 1
        ltok[f["lang"]] += f["tokens"]
    tests = [r for r, f in files.items() if f.get("test")]
    rank = idx.get("rank") or {}
    top_files = sorted((r for r in files if not files[r].get("test")), key=lambda r: -rank.get(r, 0))[:top]
    marks = Counter(m["kind"] for f in files.values() for m in f.get("markers") or [])
    cyc = I.cycles(idx)
    out = ["Repository %s%s" % (idx["name"], (" at commit %s" % idx["commit"][:12]) if idx.get("commit") else ""),
           "Files: %d (~%d tokens), symbols: %d, test files: %d" % (len(files), idx["stats"].get("tokens", 0), idx["stats"].get("symbols", 0), len(tests)),
           "Languages: " + ", ".join("%s %d files (~%d tok)" % (l, n, ltok[l]) for l, n in langs.most_common(8)),
           "", "Entry points:"]
    for e in I.entry_points(idx)[:top]:
        out.append("  %s  (%s)" % (e["path"], e["why"]))
    out.append("")
    out.append("Most depended-on files (start reading here):")
    for r in top_files:
        f = files[r]
        names = ", ".join(s["name"] for s in f["symbols"][:6] if s["kind"] != "section")
        out.append("  %s%s" % (r, ("  -- " + names) if names else ""))
    if cyc:
        out.append("")
        out.append("Import cycles: " + "; ".join(" <-> ".join(c[:5]) for c in cyc[:5]))
    if marks:
        out.append("")
        out.append("Markers in code: " + ", ".join("%s %d" % kv for kv in marks.most_common()))
    return "\n".join(out)
