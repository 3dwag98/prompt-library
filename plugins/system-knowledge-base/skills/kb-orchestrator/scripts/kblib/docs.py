"""Phase 4a - business document ingestion.

Normalises SOPs, BRDs, policies, manuals, Confluence/wiki exports and in-repo
docs into section-addressable markdown so that analysts can cite
"DOC-007 s4 (L120-L141)". Supported without third-party packages:
.md .txt .rst .adoc .html/.htm (Confluence HTML export) .docx .xlsx .pptx
.csv .json; .pdf via the `pdftotext` binary when installed, otherwise the
document is queued for agents to read page by page."""

import csv
import html
import io
import os
import re
import shutil
import subprocess
import zipfile
from xml.etree import ElementTree as ET

from .common import now_iso, read_json, read_text, redact_text, write_json

AUTHORITY_RANK = {"approved": 1, "published": 1, "current": 2, "unknown": 3, "unspecified": 3, "draft": 4, "repo-doc": 4, "archived": 5}
TEXT_EXT = {".md", ".markdown", ".txt", ".rst", ".adoc", ".asciidoc", ".text"}
HTML_EXT = {".html", ".htm", ".xhtml"}
SKIP_EXT = {".png", ".jpg", ".jpeg", ".gif", ".svg", ".css", ".js", ".ico", ".woff", ".woff2", ".ttf", ".zip", ".map"}
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def _clean(text, redact_emails=True):
    t = redact_text(text)
    if redact_emails:
        t = EMAIL_RE.sub("<email>", t)
    return t


# --------------------------------------------------------------------------
# Format converters -> markdown text
# --------------------------------------------------------------------------


class _HTMLToMD(object):
    """Small HTML -> markdown converter tuned for Confluence page exports."""

    BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "table", "ul", "ol", "pre", "blockquote", "section", "article"}

    def convert(self, src):
        s = re.sub(r"(?is)<(script|style|noscript|head|nav|footer)\b.*?</\1>", " ", src)
        s = re.sub(r"(?is)<div[^>]*(id|class)=\"[^\"]*(breadcrumb|footer|page-metadata|navigation|sidebar)[^\"]*\"[^>]*>.*?</div>", " ", s)
        for lvl in range(1, 7):
            s = re.sub(r"(?is)<h%d[^>]*>(.*?)</h%d>" % (lvl, lvl), lambda m, l=lvl: "\n\n%s %s\n\n" % ("#" * l, self._inline(m.group(1))), s)
        s = re.sub(r"(?is)<table[^>]*>(.*?)</table>", lambda m: "\n\n" + self._table(m.group(1)) + "\n\n", s)
        s = re.sub(r"(?is)<li[^>]*>", "\n* ", s)
        s = re.sub(r"(?is)<br\s*/?>", "\n", s)
        s = re.sub(r"(?is)</(p|div|ul|ol|pre|blockquote|section|article)>", "\n\n", s)
        s = re.sub(r"(?is)<(strong|b)>(.*?)</\1>", r"**\2**", s)
        s = re.sub(r"(?is)<[^>]+>", "", s)
        s = html.unescape(s)
        s = re.sub(r"[ \t\xa0]+", " ", s)
        s = re.sub(r"\n\s*\n\s*\n+", "\n\n", s)
        return s.strip()

    def _inline(self, frag):
        return re.sub(r"\s+", " ", html.unescape(re.sub(r"(?is)<[^>]+>", "", frag))).strip()

    def _table(self, inner):
        rows = []
        for rm in re.finditer(r"(?is)<tr[^>]*>(.*?)</tr>", inner):
            cells = [self._inline(c.group(2)).replace("|", "/") for c in re.finditer(r"(?is)<(td|th)[^>]*>(.*?)</\1>", rm.group(1))]
            if cells:
                rows.append(cells)
        if not rows:
            return ""
        width = max(len(r) for r in rows)
        rows = [r + [""] * (width - len(r)) for r in rows]
        out = ["| " + " | ".join(rows[0]) + " |", "|" + "---|" * width]
        out += ["| " + " | ".join(r) + " |" for r in rows[1:]]
        return "\n".join(out)


def html_to_md(src):
    title = re.search(r"(?is)<title>(.*?)</title>", src)
    body = _HTMLToMD().convert(src)
    return (html.unescape(title.group(1)).strip() if title else None), body


def docx_to_md(path):
    with zipfile.ZipFile(path) as z:
        xml = z.read("word/document.xml")
    root = ET.fromstring(xml)
    body = root.find(W + "body")
    out = []
    title = None

    def para_text(p):
        return "".join((t.text or "") for t in p.iter(W + "t")).strip()

    for el in list(body) if body is not None else []:
        if el.tag == W + "p":
            txt = para_text(el)
            if not txt:
                continue
            style = el.find("./%spPr/%spStyle" % (W, W))
            sval = style.get(W + "val") if style is not None else ""
            m = re.match(r"(?i)heading\s*(\d)|^(title)$", sval or "")
            if m:
                lvl = int(m.group(1)) if m.group(1) else 1
                out.append("\n%s %s\n" % ("#" * min(lvl, 6), txt))
                if not title:
                    title = txt
            elif el.find(".//%snumPr" % W) is not None:
                out.append("* " + txt)
            else:
                out.append(txt)
        elif el.tag == W + "tbl":
            rows = []
            for tr in el.iter(W + "tr"):
                cells = [" ".join(para_text(p) for p in tc.iter(W + "p")).replace("|", "/") for tc in tr.iter(W + "tc")]
                rows.append(cells)
            if rows:
                width = max(len(r) for r in rows)
                rows = [r + [""] * (width - len(r)) for r in rows]
                out.append("")
                out.append("| " + " | ".join(rows[0]) + " |")
                out.append("|" + "---|" * width)
                out += ["| " + " | ".join(r) + " |" for r in rows[1:]]
                out.append("")
    return title, "\n".join(out)


def xlsx_to_md(path, max_rows=800):
    with zipfile.ZipFile(path) as z:
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            sroot = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in sroot.iter(S + "si"):
                shared.append("".join(t.text or "" for t in si.iter(S + "t")))
        wb = ET.fromstring(z.read("xl/workbook.xml"))
        names = [s.get("name") for s in wb.iter(S + "sheet")]
        sheets = sorted([n for n in z.namelist() if re.match(r"xl/worksheets/sheet\d+\.xml$", n)], key=lambda n: int(re.findall(r"\d+", n)[-1]))
        out = []
        for idx, sh in enumerate(sheets):
            root = ET.fromstring(z.read(sh))
            out.append("\n## Sheet: %s\n" % (names[idx] if idx < len(names) else sh))
            rows = []
            for r in root.iter(S + "row"):
                cells = []
                for c in r.iter(S + "c"):
                    v = c.find(S + "v")
                    t = c.get("t")
                    if t == "s" and v is not None:
                        val = shared[int(v.text)] if v.text and v.text.isdigit() and int(v.text) < len(shared) else ""
                    elif t == "inlineStr":
                        val = "".join(x.text or "" for x in c.iter(S + "t"))
                    else:
                        val = v.text if v is not None else ""
                    cells.append((val or "").replace("|", "/").replace("\n", " "))
                if any(cells):
                    rows.append(cells)
                if len(rows) >= max_rows:
                    break
            if rows:
                width = max(len(r) for r in rows)
                rows = [r + [""] * (width - len(r)) for r in rows]
                out.append("| " + " | ".join(rows[0]) + " |")
                out.append("|" + "---|" * width)
                out += ["| " + " | ".join(r) + " |" for r in rows[1:]]
    return None, "\n".join(out)


def pptx_to_md(path):
    with zipfile.ZipFile(path) as z:
        slides = sorted([n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)], key=lambda n: int(re.findall(r"\d+", n)[-1]))
        out = []
        title = None
        for i, s in enumerate(slides, 1):
            root = ET.fromstring(z.read(s))
            paras = []
            for p in root.iter(A + "p"):
                txt = "".join(t.text or "" for t in p.iter(A + "t")).strip()
                if txt:
                    paras.append(txt)
            head = paras[0] if paras else "Slide %d" % i
            if not title and paras:
                title = paras[0]
            out.append("\n## Slide %d: %s\n" % (i, head))
            out += ["* " + p for p in paras[1:]]
    return title, "\n".join(out)


def pdf_to_md(path):
    exe = shutil.which("pdftotext")
    if not exe:
        return None, None
    try:
        res = subprocess.run([exe, "-layout", path, "-"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300)
        txt = res.stdout.decode("utf-8", "replace")
    except (OSError, subprocess.TimeoutExpired):
        return None, None
    pages = txt.split("\f")
    out = []
    for i, pg in enumerate(pages, 1):
        if pg.strip():
            out.append("\n## Page %d\n" % i)
            out.append(pg.rstrip())
    return None, "\n".join(out)


def csv_to_md(path, max_rows=800):
    with open(path, newline="", encoding="utf-8", errors="replace") as fh:
        rows = [r for _, r in zip(range(max_rows), csv.reader(fh))]
    if not rows:
        return None, ""
    width = max(len(r) for r in rows)
    rows = [[c.replace("|", "/").replace("\n", " ") for c in r] + [""] * (width - len(r)) for r in rows]
    out = ["| " + " | ".join(rows[0]) + " |", "|" + "---|" * width] + ["| " + " | ".join(r) + " |" for r in rows[1:]]
    return None, "\n".join(out)


def convert(path):
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext in TEXT_EXT:
            return "text", None, read_text(path)
        if ext in HTML_EXT:
            t, body = html_to_md(read_text(path))
            return "html", t, body
        if ext == ".docx":
            t, body = docx_to_md(path)
            return "docx", t, body
        if ext in (".xlsx", ".xlsm"):
            t, body = xlsx_to_md(path)
            return "xlsx", t, body
        if ext == ".pptx":
            t, body = pptx_to_md(path)
            return "pptx", t, body
        if ext == ".pdf":
            t, body = pdf_to_md(path)
            return ("pdf", t, body) if body else ("pdf-unparsed", None, None)
        if ext in (".csv", ".tsv"):
            t, body = csv_to_md(path)
            return "csv", t, body
        if ext == ".json":
            return "json", None, read_text(path)[:400_000]
        if ext in (".doc", ".xls", ".ppt", ".rtf", ".vsdx", ".vsd", ".msg", ".eml"):
            return "legacy-unparsed", None, None
    except (zipfile.BadZipFile, ET.ParseError, KeyError, OSError, ValueError) as exc:
        return "error:%s" % type(exc).__name__, None, None
    return "unsupported", None, None


# --------------------------------------------------------------------------
# Sectioning
# --------------------------------------------------------------------------


def sections_of(text):
    """Split normalised markdown into sections (ATX '#' and setext headings)."""
    lines = text.split("\n")
    heads = []
    for i, ln in enumerate(lines):
        m = re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", ln)
        if m:
            heads.append((i + 1, len(m.group(1)), m.group(2).strip()))
            continue
        if (i + 1 < len(lines) and ln.strip() and len(ln) < 120 and not ln.lstrip().startswith(("|", "*", "-", "#", ">"))
                and re.match(r"^(={3,}|-{3,})\s*$", lines[i + 1])):
            heads.append((i + 1, 1 if lines[i + 1].startswith("=") else 2, ln.strip()))
    secs = []
    first = heads[0][0] - 1 if heads else len(lines)
    if any(x.strip() for x in lines[:first]):
        secs.append(("(preamble)", 0, 1, max(first, 1)))
    for k, (ln, lvl, title) in enumerate(heads):
        end = heads[k + 1][0] - 1 if k + 1 < len(heads) else len(lines)
        secs.append((title, lvl, ln, max(end, ln)))
    return [{"id": "s%d" % n, "title": t[:160], "level": l, "lines": [s, e]} for n, (t, l, s, e) in enumerate(secs, 1)]


# --------------------------------------------------------------------------
# Driver
# --------------------------------------------------------------------------


def _iter_sources(entries, kind_default):
    for e in entries or []:
        if isinstance(e, str):
            e = {"path": e}
        p = e.get("path")
        if not p:
            continue
        if os.path.isdir(p):
            for dp, dn, fns in os.walk(p):
                dn[:] = sorted(d for d in dn if not d.startswith(".") and d not in ("attachments", "images", "styles", "_static"))
                for fn in sorted(fns):
                    ap = os.path.join(dp, fn)
                    if os.path.splitext(fn)[1].lower() in SKIP_EXT or fn.startswith("."):
                        continue
                    yield dict(e, path=ap, source_root=p, source_kind=e.get("source_kind", kind_default))
        elif os.path.isfile(p):
            yield dict(e, source_kind=e.get("source_kind", kind_default))


def run_ingest_docs(ws):
    cfg = ws.config()
    redact_emails = cfg.get("redact_emails", True)
    prev = read_json(ws.p("docs", "index.json"), {}) or {}
    id_by_path = {d["path"]: d["id"] for d in prev.get("documents", [])}
    next_n = 1 + max([int(re.sub(r"\D", "", i) or 0) for i in id_by_path.values()] or [0])
    sources = list(_iter_sources(cfg.get("documents"), "business-doc")) + list(_iter_sources(cfg.get("wiki"), "wiki"))
    fetched = ws.p("docs", "fetched")
    if fetched.exists():
        sources += list(_iter_sources([{"path": str(fetched), "type": "wiki", "authority": "unknown"}], "wiki"))
    if cfg.get("include_repo_docs", True):
        for r in ws.repos():
            prof = read_json(ws.p("census", "repos", r["name"] + ".json"), {}) or {}
            for rel in prof.get("docs_in_repo", [])[:200]:
                sources.append({"path": os.path.join(r["path"], rel), "type": "repo-doc", "authority": "repo-doc",
                                "source_kind": "repo-doc", "repo": r["name"], "repo_path": rel})
    docs = []
    unparsed = []
    for src in sources:
        path = src["path"]
        fmt, title, body = convert(path)
        if body is None:
            unparsed.append({"path": path, "format": fmt, "type": src.get("type", "doc")})
            if fmt in ("pdf-unparsed", "legacy-unparsed"):
                did = id_by_path.get(path)
                if not did:
                    did = "DOC-%03d" % next_n
                    next_n += 1
                    id_by_path[path] = did
                docs.append({"id": did, "title": src.get("title") or os.path.basename(path), "type": src.get("type", "doc"),
                             "authority": src.get("authority", "unspecified"), "authority_rank": AUTHORITY_RANK.get(src.get("authority", "unspecified"), 3),
                             "path": path, "format": fmt, "parse_status": "needs-agent-read", "text_path": path, "chars": os.path.getsize(path) // 4,
                             "sections": [], "source_kind": src.get("source_kind"), "repo": src.get("repo")})
            continue
        src_url = src.get("url")
        if not src_url and fmt in ("text", "html", "markdown"):
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as fh:
                    m = re.search(r"<!--\s*source:\s*(\S+)\s*-->", fh.read(600))
                if m and re.match(r"^https?://", m.group(1)):
                    src_url = m.group(1)
            except OSError:
                pass
        body = _clean(body, redact_emails)
        if not body.strip():
            continue
        did = id_by_path.get(path)
        if not did:
            did = "DOC-%03d" % next_n
            next_n += 1
            id_by_path[path] = did
        heading = re.search(r"(?m)^#\s+(.+)$", body)
        doc_title = src.get("title") or title or (heading.group(1).strip() if heading else os.path.splitext(os.path.basename(path))[0])
        text_path = ws.p("docs", "text", did + ".md")
        text_path.parent.mkdir(parents=True, exist_ok=True)
        text_path.write_text(body, encoding="utf-8")
        secs = sections_of(body)
        docs.append({
            "id": did, "title": doc_title[:200], "type": src.get("type", "doc"), "authority": src.get("authority", "unspecified"),
            "authority_rank": AUTHORITY_RANK.get(src.get("authority", "unspecified"), 3), "owner": src.get("owner"),
            "version": src.get("version"), "date": src.get("date"), "path": path, "format": fmt, "parse_status": "parsed",
            "text_path": str(text_path), "chars": len(body), "sections": secs, "source_kind": src.get("source_kind"),
            "repo": src.get("repo"), "repo_path": src.get("repo_path"), "url": src_url,
        })
    docs.sort(key=lambda d: d["id"])
    write_json(ws.p("docs", "index.json"), {"generated_at": now_iso(), "documents": docs, "unparsed": unparsed})
    ws.mark_phase("ingest-docs", "done", documents=len(docs), unparsed=len(unparsed))
    print("ingest-docs: %d documents (%d sections), %d need an agent to read them, %d skipped (unsupported)" % (
        len(docs), sum(len(d["sections"]) for d in docs), sum(1 for d in docs if d["parse_status"] != "parsed"),
        sum(1 for u in unparsed if u["format"] not in ("pdf-unparsed", "legacy-unparsed"))))
    return docs
