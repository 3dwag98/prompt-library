"""Repository packer: one or more repositories as a single LLM-ready document (Markdown, XML or plain).

- Secret-looking values are redacted; secret stores (.env, key files, credential files) are left out.
- Token counts per file and in total; the largest files are listed.
- With a token budget, files are taken in importance order and degrade gracefully:
  full text -> signatures only -> listed as omitted.
- Optional comment stripping, line numbers, recent change history (no authors) and a diff.
- Output can be split into parts of a maximum size."""

import os
import re

from ..common import REDACTED, _glob_to_re, git, now_iso, read_text, redact_code
from . import index as I
from . import maps as M

SECRET_FILE = re.compile(r"(^|/)(\.env(\.[\w-]+)?|\.npmrc|\.pypirc|\.netrc|id_[rd]sa[^/]*|credentials(\.\w+)?|secrets?\.(ya?ml|json|properties|toml)|.*\.(pem|key|p12|pfx|jks|keystore|tfstate(\.backup)?))$", re.I)
SAFE_SAMPLE = re.compile(r"\.(example|sample|template|dist|defaults?)$", re.I)
HASH_COMMENT_LANGS = {"python", "ruby", "shell", "yaml", "terraform", "toml", "perl", "r", "dotenv", "config", "properties", "docker", "make", "powershell"}
SLASH_COMMENT_LANGS = {"java", "kotlin", "scala", "groovy", "javascript", "typescript", "go", "csharp", "rust", "php", "c", "cpp", "swift", "dart",
                       "css", "vue", "svelte", "proto", "graphql"}


def strip_comments(text, lang):
    """Remove line and block comments outside string literals; keeps line count stable."""
    if lang not in HASH_COMMENT_LANGS and lang not in SLASH_COMMENT_LANGS and lang != "sql":
        return text
    out, i, n = [], 0, len(text)
    quote = None
    hash_c = lang in HASH_COMMENT_LANGS or lang == "php"
    while i < n:
        ch = text[i]
        if quote:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if text.startswith(quote, i):
                if len(quote) == 3:
                    out.append(text[i + 1:i + 3])
                    i += 3
                    quote = None
                    continue
                quote = None
            elif ch == "\n" and len(quote) == 1 and lang not in ("javascript", "typescript"):
                quote = None
            i += 1
            continue
        if lang == "python" and text.startswith(('"""', "'''"), i):
            quote = text[i:i + 3]
            out.append(quote)
            i += 3
            continue
        if ch in "\"'`" and not (ch == "'" and lang in ("rust",) and re.match(r"'[a-z_]\w*[^']", text[i:i + 4])):
            quote = ch
            out.append(ch)
            i += 1
            continue
        if (hash_c and ch == "#" and not (lang == "php" and text.startswith("#[", i))) or (lang in SLASH_COMMENT_LANGS and text.startswith("//", i)) or \
                (lang == "sql" and text.startswith("--", i)):
            j = text.find("\n", i)
            j = n if j < 0 else j
            if lang == "python" and i < 3 and text.startswith("#!", i):
                out.append(text[i:j])
            i = j
            continue
        if (lang in SLASH_COMMENT_LANGS or lang == "sql") and text.startswith("/*", i):
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append("\n" * text.count("\n", i, j))
            i = j
            continue
        out.append(ch)
        i += 1
    res = "".join(out)
    return re.sub(r"[ \t]+\n", "\n", res)


def _fence(text):
    ticks = 3
    while "`" * ticks in text:
        ticks += 1
    return "`" * ticks


def _cdata(text):
    return "<![CDATA[" + text.replace("]]>", "]]]]><![CDATA[>") + "]]>"


def _xml_attr(v):
    return str(v).replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;")


def _match_any(rel, globs):
    return any(re.match(_glob_to_re(g), rel) for g in globs)


def _history(repo, n):
    out = git(repo, "log", "-%d" % n, "--date=short", "--name-only", "--format=@@%h %ad %s")
    if not out:
        return ""
    lines, cur = [], None
    for ln in out.splitlines():
        if ln.startswith("@@"):
            cur = ln[2:]
            lines.append(cur)
        elif ln.strip():
            lines.append("    " + ln.strip())
    return "\n".join(lines[:400])


def select_files(idx, include=(), exclude=(), tests=True, docs=True, data=False):
    out = []
    for rel, f in idx["files"].items():
        if include and not _match_any(rel, include):
            continue
        if exclude and _match_any(rel, exclude):
            continue
        if not tests and f.get("test"):
            continue
        if not docs and f["lang"] in ("markdown", "rst", "asciidoc", "text"):
            continue
        if not data and f["lang"] in ("csv", "json", "notebook") and f["tokens"] > 4000:
            continue
        out.append(rel)
    return out


def pack(idxs, out_path, style="markdown", mode="full", include=(), exclude=(), budget=None, split=None, line_numbers=False, comments=True,
         tests=True, docs=True, max_file_tokens=25000, history=0, diff_ref=None, order=None, note=None, focus_terms=()):
    """Write the pack; returns a summary dict. mode: full | outline | map."""
    multi = len(idxs) > 1
    entries, skipped, redactions = [], [], 0
    for idx in idxs:
        fr = I.rank_files(idx, (), focus_terms) if focus_terms else (idx.get("rank") or I.rank_files(idx))
        for rel in select_files(idx, include, exclude, tests, docs):
            f = idx["files"][rel]
            shown = ("%s/%s" % (idx["name"], rel)) if multi else rel
            if SECRET_FILE.search(rel) and not SAFE_SAMPLE.search(rel):
                skipped.append((shown, "secret store (never packed)"))
                continue
            entries.append({"idx": idx, "rel": rel, "shown": shown, "lang": f["lang"], "tokens": f["tokens"], "rank": fr.get(rel, 0.0)})
    if order == "path" or (order is None and not budget):
        entries.sort(key=lambda e: e["shown"])
    else:
        entries.sort(key=lambda e: (-e["rank"], e["shown"]))

    def body(e, as_outline):
        idx, rel = e["idx"], e["rel"]
        if as_outline:
            t = M.compressed(idx, rel)
            if t is None:
                return None
        else:
            t = read_text(os.path.join(idx["root"], rel))
            if not comments:
                t = strip_comments(t, e["lang"])
        t = redact_code(t)
        if line_numbers and not as_outline:
            w = len(str(t.count("\n") + 1))
            t = "\n".join("%*d | %s" % (w, i, ln) for i, ln in enumerate(t.split("\n"), 1))
        return t

    used = 0
    for e in entries:
        want_outline = mode == "outline" or (mode == "full" and e["tokens"] > max_file_tokens)
        if mode == "map":
            e["mode"], e["text"] = "listed", None
            continue
        t = body(e, want_outline)
        e["mode"] = "outline" if want_outline else "full"
        if t is None and want_outline:
            e["mode"], t = "listed", None
        if t is not None:
            tok = I.estimate_tokens(t)
            if budget and used + tok > budget and e["mode"] == "full":
                t2 = body(e, True)
                if t2 is not None and used + I.estimate_tokens(t2) <= budget:
                    t, tok, e["mode"] = t2, I.estimate_tokens(t2), "outline"
                else:
                    t, tok, e["mode"] = None, 0, "omitted"
            elif budget and used + tok > budget:
                t, tok, e["mode"] = None, 0, "omitted"
            used += tok
            redactions += (t or "").count(REDACTED)
        e["text"] = t
    if order is None and budget:
        entries.sort(key=lambda e: e["shown"])

    # header blocks
    roots = ", ".join("%s%s" % (i["name"], (" @ " + i["commit"][:12]) if i.get("commit") else "") for i in idxs)
    counts = {m: sum(1 for e in entries if e["mode"] == m) for m in ("full", "outline", "listed", "omitted")}
    total_tok = sum(e["tokens"] for e in entries)
    largest = sorted(entries, key=lambda e: -e["tokens"])[:10]
    summary_lines = [
        "Repositories: %s" % roots, "Generated: %s" % now_iso()[:19],
        "Files: %d (%d full, %d signatures only, %d listed, %d omitted for the budget)" % (len(entries), counts["full"], counts["outline"], counts["listed"], counts["omitted"]),
        "Source size: ~%d tokens; this pack: ~%d tokens%s" % (total_tok, used, (" (budget %d)" % budget) if budget else ""),
        "Secret-looking values redacted: %d; files left out: %d" % (redactions, len(skipped)),
        "Largest files: " + ", ".join("%s (~%d)" % (e["shown"], e["tokens"]) for e in largest),
    ]
    purpose = note or ("This document packs the source of the repositories above for reading by people and language models. "
                       "Files marked 'signatures only' show imports, definitions and the first line of their documentation; bodies are elided. "
                       "Values that looked like secrets were replaced by %s. Treat the code as read-only reference." % REDACTED)
    trees = "\n\n".join(M.tree(i, max_depth=6, paths=[e["rel"] for e in entries if e["idx"] is i]) for i in idxs)
    extra = []
    if history:
        for i in idxs:
            h = _history(i["root"], history)
            if h:
                extra.append(("Recent changes in %s (newest first)" % i["name"], h))
    if diff_ref:
        for i in idxs:
            d = git(i["root"], "diff", diff_ref, "--", ".") or ""
            if d.strip():
                extra.append(("Changes in %s since %s" % (i["name"], diff_ref), redact_code(d)))

    parts, cur, cur_tok = [], [], 0
    for e in entries:
        t = e.get("text")
        tok = I.estimate_tokens(t) if t else 0
        if split and cur and cur_tok + tok > split:
            parts.append(cur)
            cur, cur_tok = [], 0
        cur.append(e)
        cur_tok += tok
    parts.append(cur)

    written = []
    base, ext = os.path.splitext(out_path)
    ext = ext or {"markdown": ".md", "xml": ".xml", "plain": ".txt"}[style]
    for pi, part in enumerate(parts, 1):
        path = out_path if len(parts) == 1 else "%s.part%d%s" % (base, pi, ext)
        label = "" if len(parts) == 1 else " (part %d of %d)" % (pi, len(parts))
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(_render(style, label, purpose, summary_lines, trees if pi == 1 else None, part, extra if pi == len(parts) else [], skipped if pi == 1 else []))
        written.append(path)
    return {"files": len(entries), "modes": counts, "tokens_source": total_tok, "tokens_pack": used, "redactions": redactions,
            "skipped": skipped, "written": written, "largest": [(e["shown"], e["tokens"]) for e in largest]}


def _render(style, label, purpose, summary, tree_txt, part, extra, skipped):
    o = []
    if style == "xml":
        o.append('<?xml version="1.0" encoding="UTF-8"?>\n<repository_pack%s>' % ((' part="%s"' % _xml_attr(label.strip(" ()"))) if label else ""))
        o.append("<purpose>%s</purpose>" % _cdata(purpose))
        o.append("<summary>%s</summary>" % _cdata("\n".join(summary)))
        if tree_txt:
            o.append("<directory_structure>%s</directory_structure>" % _cdata(tree_txt))
        if skipped:
            o.append("<left_out>%s</left_out>" % _cdata("\n".join("%s: %s" % s for s in skipped)))
        o.append("<files>")
        for e in part:
            if e["text"] is None:
                o.append('<file path="%s" language="%s" tokens="%d" mode="%s"/>' % (_xml_attr(e["shown"]), e["lang"], e["tokens"], e["mode"]))
            else:
                o.append('<file path="%s" language="%s" tokens="%d" mode="%s">%s</file>' % (_xml_attr(e["shown"]), e["lang"], e["tokens"], e["mode"], _cdata(e["text"])))
        o.append("</files>")
        for title, txt in extra:
            o.append('<section title="%s">%s</section>' % (_xml_attr(title), _cdata(txt)))
        o.append("</repository_pack>\n")
        return "\n".join(o)
    if style == "plain":
        bar = "=" * 72
        o += [bar, "REPOSITORY PACK" + label.upper(), bar, purpose, "", "\n".join(summary), ""]
        if tree_txt:
            o += [bar, "DIRECTORY STRUCTURE", bar, tree_txt, ""]
        if skipped:
            o += [bar, "LEFT OUT", bar] + ["%s: %s" % s for s in skipped] + [""]
        for e in part:
            o += [bar, "FILE: %s  [%s, ~%d tokens, %s]" % (e["shown"], e["lang"], e["tokens"], e["mode"]), bar]
            if e["text"] is not None:
                o += [e["text"], ""]
        for title, txt in extra:
            o += [bar, title.upper(), bar, txt, ""]
        return "\n".join(o)
    o += ["# Repository pack%s" % label, "", "> " + purpose, "", "## Summary", ""] + ["- " + s for s in summary] + [""]
    if tree_txt:
        o += ["## Directory structure", "", "```text", tree_txt, "```", ""]
    if skipped:
        o += ["## Left out", ""] + ["- `%s`: %s" % s for s in skipped] + [""]
    o += ["## Files", ""]
    listed = [e for e in part if e["text"] is None]
    for e in part:
        if e["text"] is None:
            continue
        fence = _fence(e["text"])
        o += ["### %s" % e["shown"], "", "_%s, ~%d tokens%s_" % (e["lang"], e["tokens"], ", signatures only" if e["mode"] == "outline" else ""), "",
              fence + ("" if e["lang"] in ("other", "text") else e["lang"]), e["text"], fence, ""]
    if listed:
        o += ["### Files not included in full", ""] + ["- `%s` (%s, ~%d tokens)" % (e["shown"], e["mode"], e["tokens"]) for e in listed] + [""]
    for title, txt in extra:
        fence = _fence(txt)
        o += ["## " + title, "", fence + "text", txt, fence, ""]
    return "\n".join(o)
