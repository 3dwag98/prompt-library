"""Phase 4b - Jira ingestion (CSV, JSON REST/search export, XML/RSS export).

Normalises issues into jira/issues.json. Issues are *claims about intent*;
they are linked to code through commit messages (see gittrace.py) and by
the Jira analysts. Personal data (assignee/reporter names, e-mails) is not
kept."""

import csv
import json
import os
import re
from collections import Counter
from xml.etree import ElementTree as ET

from .common import now_iso, read_text, redact_text, write_json

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
FIELD_ALIASES = {
    "key": ["issue key", "key"],
    "summary": ["summary", "title"],
    "type": ["issue type", "issuetype", "type"],
    "status": ["status"],
    "resolution": ["resolution"],
    "priority": ["priority"],
    "created": ["created"],
    "updated": ["updated"],
    "resolved": ["resolved", "resolution date"],
    "description": ["description"],
    "epic": ["epic link", "custom field (epic link)", "parent epic", "epic"],
    "epic_name": ["custom field (epic name)", "epic name"],
    "parent": ["parent", "parent id", "parent key"],
    "labels": ["labels"],
    "components": ["component/s", "components"],
    "fix_versions": ["fix version/s", "fix versions"],
    "sprint": ["sprint"],
    "acceptance_criteria": ["custom field (acceptance criteria)", "acceptance criteria"],
    "story_points": ["custom field (story points)", "story points"],
}
MULTI = {"labels", "components", "fix_versions", "sprint"}


def _clean(t, limit=4000):
    if t is None:
        return None
    s = redact_text(str(t))
    s = EMAIL_RE.sub("<email>", s)
    s = re.sub(r"\[~[^\]]+\]", "<user>", s)  # Jira user mentions
    s = re.sub(r"\r\n?", "\n", s)
    return s[:limit]


def _adf_text(node):
    if isinstance(node, dict):
        if node.get("type") == "text":
            return node.get("text", "")
        sep = "\n" if node.get("type") in ("paragraph", "heading", "listItem", "tableRow", "codeBlock") else ""
        return sep.join(_adf_text(c) for c in node.get("content", []) or []) + sep
    if isinstance(node, list):
        return "".join(_adf_text(c) for c in node)
    return str(node or "")


def parse_csv(path):
    with open(path, newline="", encoding="utf-8-sig", errors="replace") as fh:
        reader = csv.reader(fh)
        header = next(reader, [])
        idx = {}
        low = [h.strip().lower() for h in header]
        for field, names in FIELD_ALIASES.items():
            cols = [i for i, h in enumerate(low) if h in names]
            if cols:
                idx[field] = cols
        issues = []
        for row in reader:
            it = {}
            for field, cols in idx.items():
                vals = [row[i].strip() for i in cols if i < len(row) and row[i].strip()]
                if field in MULTI:
                    it[field] = vals
                else:
                    it[field] = vals[0] if vals else None
            if it.get("key"):
                links = []
                for i, h in enumerate(low):
                    if h.startswith(("inward issue link", "outward issue link")) and i < len(row) and row[i].strip():
                        links.append({"type": header[i].split("(", 1)[-1].rstrip(")").strip(), "key": row[i].strip()})
                it["links"] = links
                issues.append(it)
    return issues


def parse_json(path):
    data = json.loads(read_text(path))
    raw = data.get("issues") if isinstance(data, dict) else data
    issues = []
    for r in raw or []:
        f = r.get("fields", {}) if isinstance(r, dict) else {}
        desc = f.get("description")
        if isinstance(desc, (dict, list)):
            desc = _adf_text(desc)
        epic = None
        for k, v in f.items():
            if k.startswith("customfield_") and isinstance(v, str) and re.match(r"^[A-Z][A-Z0-9]+-\d+$", v):
                epic = epic or v
        parent = (f.get("parent") or {}).get("key") if isinstance(f.get("parent"), dict) else None
        links = []
        for l in f.get("issuelinks", []) or []:
            other = l.get("outwardIssue") or l.get("inwardIssue") or {}
            if other.get("key"):
                links.append({"type": (l.get("type") or {}).get("outward" if l.get("outwardIssue") else "inward"), "key": other["key"]})
        issues.append({
            "key": r.get("key"), "summary": f.get("summary"), "type": (f.get("issuetype") or {}).get("name"),
            "status": (f.get("status") or {}).get("name"), "resolution": (f.get("resolution") or {}).get("name") if f.get("resolution") else None,
            "priority": (f.get("priority") or {}).get("name") if f.get("priority") else None, "created": f.get("created"),
            "updated": f.get("updated"), "resolved": f.get("resolutiondate"), "description": desc,
            "epic": epic or (parent if ((f.get("parent") or {}).get("fields", {}).get("issuetype", {}) or {}).get("name") == "Epic" else None),
            "parent": parent, "labels": f.get("labels") or [], "components": [c.get("name") for c in f.get("components") or []],
            "fix_versions": [v.get("name") for v in f.get("fixVersions") or []], "links": links,
        })
    return issues


def parse_xml(path):
    root = ET.parse(path).getroot()
    issues = []
    for item in root.iter("item"):
        def g(tag):
            el = item.find(tag)
            return el.text.strip() if el is not None and el.text else None
        cf = {}
        for c in item.iter("customfield"):
            name = (c.findtext("customfieldname") or "").strip().lower()
            vals = [v.text for v in c.iter("customfieldvalue") if v.text]
            if vals:
                cf[name] = vals
        desc = g("description")
        if desc:
            desc = re.sub(r"(?s)<[^>]+>", " ", desc)
        issues.append({
            "key": g("key"), "summary": g("summary"), "type": g("type"), "status": g("status"), "resolution": g("resolution"),
            "priority": g("priority"), "created": g("created"), "updated": g("updated"), "resolved": g("resolved"), "description": desc,
            "epic": (cf.get("epic link") or [None])[0], "parent": g("parent"),
            "labels": [l.text for l in item.iter("label") if l.text], "components": [c.text for c in item.findall("component") if c.text],
            "fix_versions": [v.text for v in item.findall("fixVersion") if v.text],
            "acceptance_criteria": (cf.get("acceptance criteria") or [None])[0], "links": [],
        })
    return issues


def run_ingest_jira(ws):
    cfg = ws.config()
    entries = cfg.get("jira") or []
    if isinstance(entries, dict):
        entries = [entries]
    paths = []
    for e in entries:
        p = e.get("path") if isinstance(e, dict) else e
        if p and os.path.isdir(p):
            paths += [os.path.join(p, f) for f in sorted(os.listdir(p)) if f.lower().endswith((".csv", ".json", ".xml"))]
        elif p and os.path.isfile(p):
            paths.append(p)
    fetched = ws.p("jira", "fetched")
    if fetched.exists():
        paths += [str(x) for x in sorted(fetched.iterdir()) if x.suffix.lower() in (".csv", ".json", ".xml")]
    issues = {}
    errors = []
    for p in paths:
        try:
            if p.lower().endswith(".csv"):
                got = parse_csv(p)
            elif p.lower().endswith(".json"):
                got = parse_json(p)
            else:
                got = parse_xml(p)
        except Exception as exc:  # keep going on malformed exports
            errors.append({"path": p, "error": str(exc)[:200]})
            continue
        for it in got:
            if not it.get("key"):
                continue
            it["description"] = _clean(it.get("description"))
            it["acceptance_criteria"] = _clean(it.get("acceptance_criteria"), 2000)
            it["summary"] = _clean(it.get("summary"), 300)
            it["source"] = os.path.basename(p)
            issues[it["key"]] = it
    epics = {k: v for k, v in issues.items() if (v.get("type") or "").lower() == "epic"}
    for it in issues.values():
        if not it.get("epic") and it.get("parent") in epics:
            it["epic"] = it["parent"]
        if it.get("epic") in epics:
            it["epic_summary"] = epics[it["epic"]].get("summary")
    projects = Counter(k.split("-")[0] for k in issues)
    out = {"generated_at": now_iso(), "issues": sorted(issues.values(), key=lambda x: (x["key"].split("-")[0], int(re.sub(r"\D", "", x["key"].split("-")[-1]) or 0))),
           "projects": dict(projects), "types": dict(Counter(i.get("type") for i in issues.values())),
           "statuses": dict(Counter(i.get("status") for i in issues.values())), "errors": errors}
    write_json(ws.p("jira", "issues.json"), out)
    ws.mark_phase("ingest-jira", "done", issues=len(issues))
    print("ingest-jira: %d issues from %d files (projects: %s)%s" % (len(issues), len(paths), ", ".join("%s=%d" % kv for kv in projects.most_common(10)),
                                                                     ("; %d files failed" % len(errors)) if errors else ""))
    return out
