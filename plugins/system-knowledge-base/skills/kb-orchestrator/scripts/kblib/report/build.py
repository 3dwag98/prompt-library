"""Build the single-file HTML knowledge-base report from kb/kb.json.

The output is one self-contained, offline HTML file: inline CSS, inline JS,
inline SVG diagrams, no external fonts, scripts or images. Every entity has a
detail panel (rendered here as a <template>) that the page opens in a side
drawer; every statement carries its evidence status and citations.
"""

import json
import os
import re
from collections import Counter, defaultdict
from pathlib import Path

from ..common import make_id, read_json, redact_code, slugify, web_url_for
from . import diagrams as D
from .diagrams import esc
from .deep import DeepViews
from .views import ContextViews

ASSETS = Path(__file__).resolve().parent / "assets"

STATUS_ORDER = ["CORROBORATED", "CONFIRMED", "INFERRED", "DOC_ONLY", "CONFLICT", "UNRESOLVED"]
STATUS_INFO = {
    "CORROBORATED": ("Code + docs", "✓✓", "Found in code and also stated in documentation. Strongest evidence."),
    "CONFIRMED": ("Confirmed in code", "✓", "Seen directly in source code or configuration."),
    "INFERRED": ("Inferred", "~", "Reasoned from several code facts. Please confirm."),
    "DOC_ONLY": ("Docs only", "¶", "Stated in documents or Jira only. Not found in the code that was provided."),
    "CONFLICT": ("Conflict", "≠", "Documentation and code disagree. A decision is needed."),
    "UNRESOLVED": ("Unresolved", "?", "Could not be determined from the available sources."),
}
VERIFICATION_INFO = {
    "verified": ("Independently verified", "A verifier re-read the cited code and confirmed the statement."),
    "agent": ("Analyst reviewed", "An analyst read the code and wrote this entry with citations."),
    "scan": ("Machine extracted", "Extracted automatically by the code scanner; not yet reviewed by an analyst."),
    "refuted": ("Refuted", "A verifier found the statement wrong; see the notes."),
    "insufficient-evidence": ("Evidence insufficient", "A verifier could not confirm the statement from its citations."),
}
COLL_LABEL = {
    "systems": "System", "components": "Deployable component", "capabilities": "Capability", "processes": "Business process", "screens": "Screen",
    "apis": "API endpoint", "integrations": "Integration", "channels": "Message channel", "entities": "Data entity", "state_machines": "Lifecycle",
    "rules": "Business rule", "jobs": "Scheduled job", "roles": "Role", "reports": "Report / output", "configs": "Configuration", "glossary": "Term",
    "documents": "Document", "doc_claims": "Document claim", "jira": "Jira issue", "questions": "Open question", "anomalies": "Anomaly",
    "resources": "Cloud resource", "contexts": "Bounded context", "findings": "Risk finding", "decisions": "Decision (ADR)",
}
ROLE_CLASS = {"core": "n-core", "adjacent": "n-adjacent", "upstream": "n-adjacent", "downstream": "n-adjacent", "external": "n-external",
              "shared": "n-shared", "library": "n-shared", "shared-library": "n-shared", "infrastructure": "n-shared"}
KIND_LABEL = {"http": "HTTP", "grpc": "gRPC", "soap": "SOAP", "message": "event", "database": "shared DB", "file": "file", "contract": "contract",
              "invoke": "invokes", "dependency": "pipeline dependency"}

# per-collection detail fields: (field, label, tech_only)
DETAIL_FIELDS = {
    "systems": [("business_purpose", "Business purpose", 0), ("description", "Description", 0), ("role", "Role in scope", 0), ("kind", "Kind", 0),
                ("tech_stack", "Technology", 1), ("languages", "Languages", 1), ("loc", "Lines of code", 1), ("repo", "Repository", 1), ("hosts", "Hosts", 1),
                ("conventions", "Conventions", 1), ("change_guide", "How to change it", 1), ("testing", "Tests", 1), ("operations", "Operations", 1),
                ("extension_points", "Extension points", 1)],
    "capabilities": [("description", "Description", 0), ("level", "Level", 0), ("parent", "Parent", 0), ("systems", "Systems", 0), ("actors", "Actors", 0)],
    "processes": [("description", "Description", 0), ("trigger", "Trigger", 0), ("actors", "Actors", 0), ("systems", "Systems", 0), ("outcome", "Outcome", 0),
                  ("frequency", "Frequency", 0), ("sla", "Timing / SLA", 0)],
    "screens": [("purpose", "Purpose", 0), ("route", "Route", 0), ("system", "Application", 0), ("roles", "Who can use it", 0), ("component", "Component", 1),
                ("framework", "Framework", 1)],
    "apis": [("purpose", "Purpose", 0), ("method", "Method", 0), ("path", "Path", 0), ("system", "Owned by", 0), ("roles", "Required roles", 0),
             ("handler", "Handler", 1), ("framework", "Framework", 1), ("operation", "Contract operation", 1)],
    "integrations": [("description", "Description", 0), ("from", "From", 0), ("to", "To", 0), ("kind", "Kind", 0), ("trigger", "Trigger", 0),
                     ("direction", "Direction", 0), ("sync", "Caller waits for answer", 0),
                     ("data_exchanged", "Data exchanged", 0), ("error_handling", "Error handling", 0), ("frequency", "Frequency", 0), ("method", "Method", 1), ("path", "Path", 1),
                     ("channel", "Channel", 1), ("broker", "Broker", 1), ("via_system", "Via", 1), ("match", "Matched by", 1), ("confidence", "Match confidence", 1),
                     ("resource", "Cloud resource", 1), ("target_resource", "Target resource", 1), ("wiring", "Infrastructure wiring", 1), ("service", "Cloud service", 1),
                     ("filter", "Filter", 1)],
    "channels": [("description", "Description", 0), ("broker", "Broker", 0), ("producers", "Producers", 0), ("consumers", "Consumers", 0), ("payload", "Payload", 0)],
    "entities": [("business_meaning", "Business meaning", 0), ("system", "Owned by", 0), ("table", "Table / collection", 1), ("orm", "Defined by", 1)],
    "state_machines": [("entity", "Entity", 0), ("kind", "Kind", 0), ("field", "Field", 1), ("states", "States", 0), ("invariants", "Rules every change must keep", 0),
                       ("carriers", "Where the state is held", 1), ("parts", "Spans systems", 0), ("readers", "Who reads the state", 1), ("note", "Note", 0)],
    "rules": [("statement", "Rule", 0), ("category", "Category", 0), ("system", "System", 0), ("rationale", "Rationale", 0)],
    "jobs": [("does", "What it does", 0), ("schedule_human", "When", 0), ("schedule", "Schedule expression", 1), ("system", "System", 0),
             ("scheduler", "Scheduler", 1), ("handler", "Handler", 1), ("schedule_kind", "Triggered by", 0), ("datasets", "Datasets", 1),
             ("tasks", "Tasks", 1)],
    "roles": [("description", "Description", 0), ("systems", "Systems", 0), ("source", "Defined in", 1)],
    "reports": [("description", "Description", 0), ("kind", "Kind", 0), ("format", "Format", 0), ("audience", "Audience", 0), ("system", "System", 0),
                ("mechanism", "Mechanism", 1)],
    "configs": [("description", "Meaning", 0), ("key", "Key", 1), ("value", "Value", 1), ("system", "System", 0), ("kind", "Kind", 0)],
    "components": [("system", "System", 0), ("kind", "Kind", 0), ("image", "Image", 1), ("schedule", "Schedule", 1)],
    "glossary": [("definition", "Definition", 0), ("synonyms", "Synonyms", 0), ("code_identifiers", "Names in code", 1)],
    "documents": [("summary", "Summary", 0), ("type", "Type", 0), ("authority", "Authority", 0), ("topics", "Topics", 0), ("sections", "Sections", 0),
                  ("parse_status", "Parse status", 1), ("path", "Source", 1)],
    "doc_claims": [("statement", "Claim", 0), ("category", "Category", 0), ("doc", "Document", 0), ("quote", "Quote", 0), ("conflict", "Conflict", 0)],
    "jira": [("type", "Type", 0), ("status_text", "Status", 0), ("epic", "Epic", 0), ("epic_summary", "Epic summary", 0), ("labels", "Labels", 0),
             ("capability", "Capability", 0), ("note", "Analyst note", 0), ("code_repos", "Changed repositories", 1), ("code_dirs", "Changed areas", 1),
             ("commits", "Commits referencing it", 1)],
    "questions": [("question", "Question", 0), ("why", "Raised because", 0), ("priority", "Priority", 0), ("owner", "Suggested owner", 0),
                  ("detail", "Detail", 0), ("state", "State", 0)],
    "anomalies": [("description", "Description", 0)],
    "resources": [("service", "Service", 0), ("kind", "Kind", 0), ("system", "Runs code of", 0), ("map_confidence", "Mapping confidence", 1),
                  ("address", "Terraform address", 1), ("wiring", "Wiring", 1), ("env_bindings", "Environment variables", 1), ("attributes", "Settings", 1)],
    "contexts": [("description", "Responsibility", 0), ("systems", "Systems", 0), ("capabilities", "Capabilities", 0), ("owned_data", "Owns data", 0),
                 ("language", "Ubiquitous language", 0), ("relations", "Relationships", 0)],
    "findings": [("statement", "What can go wrong", 0), ("label", "Label", 0), ("impact", "Impact", 0), ("class", "Kind", 1), ("lifecycle", "Lifecycle", 0),
                 ("system", "System", 0), ("sequence", "How it happens", 0), ("unverified_step", "Step not confirmed", 0), ("fix", "Smallest fix", 0),
                 ("regression_test", "Test that would catch it", 1), ("detect_in_prod", "How to detect it in production", 1)],
    "decisions": [("decision", "What was decided", 0), ("context", "Why", 0), ("consequences", "Consequences", 0), ("systems", "Systems", 0),
                  ("alternatives", "Alternatives visible in code", 1)],
}

SECTIONS = [
    # id, title, group, level (business/functional/technical)
    ("overview", "Overview", "Summary", "business"),
    ("architecture", "Architecture", "Summary", "business"),
    ("landscape", "System landscape", "Summary", "business"),
    ("context", "Context map", "Summary", "business"),
    ("topics", "Topic deep-dives", "Summary", "business"),
    ("capabilities", "Capabilities", "Functional view", "business"),
    ("processes", "Business processes", "Functional view", "business"),
    ("explorer", "Functional drill-down", "Functional view", "functional"),
    ("screens", "Screens & journeys", "Functional view", "functional"),
    ("roles", "Roles & access", "Functional view", "functional"),
    ("rules", "Business rules", "Functional view", "business"),
    ("data", "Data model", "Functional view", "functional"),
    ("dictionary", "Data dictionary", "Functional view", "functional"),
    ("lifecycles", "Lifecycles & risks", "Functional view", "functional"),
    ("integrations", "Integrations & data flows", "Technical view", "functional"),
    ("apis", "API catalog", "Technical view", "technical"),
    ("jobs", "Schedules, pipelines & outputs", "Technical view", "functional"),
    ("cloud", "Cloud infrastructure", "Technical view", "technical"),
    ("config", "Configuration & flags", "Technical view", "technical"),
    ("engineering", "Engineering guide", "Technical view", "technical"),
    ("docs", "Documentation check", "Traceability", "business"),
    ("jira", "Jira traceability", "Traceability", "functional"),
    ("glossary", "Glossary", "Reference", "business"),
    ("questions", "Open questions", "Reference", "business"),
    ("repos", "Applications & repositories", "Reference", "technical"),
    ("memory", "Saved context & lessons", "Reference", "business"),
    ("method", "Method & coverage", "Reference", "business"),
]

ID_IN_TEXT = re.compile(r"\[([A-Z]{2,5}-[A-Za-z0-9][\w\-]*)\]")


def describe_cron(expr):
    """Plain-English description of common cron expressions."""
    if not expr:
        return ""
    e = str(expr).strip()
    presets = {"@hourly": "Every hour", "@daily": "Daily at midnight", "@midnight": "Daily at midnight", "@weekly": "Weekly (Sunday midnight)",
               "@monthly": "Monthly (1st, midnight)", "@yearly": "Yearly (1 January)", "@annually": "Yearly (1 January)", "@once": "Once"}
    if e in presets:
        return presets[e]
    m = re.match(r"^(?:rate|every)\(?\s*(\d+)\s*(minute|hour|day)s?\)?$", e, re.I)
    if m:
        return "Every %s %s%s" % (m.group(1), m.group(2).lower(), "s" if m.group(1) != "1" else "")
    m = re.match(r"^cron\((.*)\)$", e)
    aws = bool(m)
    if m:
        e = m.group(1)
    parts = e.split()
    if len(parts) == 6:
        # cloud scheduler: minute hour day month weekday year; Spring/Quartz: second minute hour day month weekday
        parts = parts[:5] if aws or re.match(r"^\d{4}$", parts[-1]) else parts[1:]
    if len(parts) != 5:
        return ""
    mi, hr, dom, mon, dow = parts
    dow_names = {"0": "Sunday", "1": "Monday", "2": "Tuesday", "3": "Wednesday", "4": "Thursday", "5": "Friday", "6": "Saturday", "7": "Sunday",
                 "MON": "Monday", "TUE": "Tuesday", "WED": "Wednesday", "THU": "Thursday", "FRI": "Friday", "SAT": "Saturday", "SUN": "Sunday",
                 "1-5": "weekdays", "MON-FRI": "weekdays"}

    def t(h, m_):
        return "%02d:%02d" % (int(h), int(m_))

    try:
        if mi.isdigit() and hr == "*" and dom in ("*", "?") and mon == "*" and dow in ("*", "?"):
            return "Every hour at minute %d" % int(mi)
        if mi.startswith("*/") and hr == "*" and dom in ("*", "?"):
            return "Every %s minutes" % mi[2:]
        if mi.isdigit() and hr.startswith("*/"):
            return "Every %s hours (at minute %d)" % (hr[2:], int(mi))
        if mi.isdigit() and hr.isdigit() and dom in ("*", "?") and mon == "*":
            if dow in ("*", "?"):
                return "Daily at %s" % t(hr, mi)
            return "Every %s at %s" % (dow_names.get(dow.upper(), dow), t(hr, mi))
        if mi.isdigit() and hr.isdigit() and dom.isdigit() and mon == "*":
            return "Monthly on day %s at %s" % (dom, t(hr, mi))
        if mi.isdigit() and "," in hr and all(x.isdigit() for x in hr.split(",")):
            return "Daily at %s" % ", ".join(t(h, mi) for h in hr.split(","))
    except ValueError:
        return ""
    return ""


class Report(DeepViews, ContextViews):
    def __init__(self, ws, kb, validation, stitch):
        self.ws = ws
        self.kb = kb
        self.meta = kb.get("meta", {})
        self.val = validation or {}
        self.stitch = stitch or {}
        self.cfg = ws.config()
        self.index = {}
        for coll, items in kb.items():
            if isinstance(items, list):
                for e in items:
                    if isinstance(e, dict) and e.get("id"):
                        self.index[e["id"]] = (coll, e)
        self.alias_ids = {}  # an entry folded into another (e.g. a mined lifecycle) still resolves
        for coll, items in kb.items():
            if isinstance(items, list):
                for e in items:
                    if isinstance(e, dict) and e.get("id"):
                        for a in e.get("aliases") or []:
                            aid = make_id(coll, a)
                            if aid not in self.index:
                                self.alias_ids[aid] = e["id"]
        self.repo_meta = {r["name"]: r for r in self.meta.get("repos", [])}
        self.repo_paths = {r["name"]: r.get("path") for r in self.ws.repos()} if hasattr(ws, "repos") else {}
        self.file_cache = {}
        self.sys_ids = {}
        for s in kb.get("systems", []):
            self.sys_ids[s.get("key")] = s["id"]
            self.sys_ids[s.get("name")] = self.sys_ids.get(s.get("name"), s["id"])
            if s.get("repo"):
                self.sys_ids[s["repo"]] = s["id"]
        self.docs = {d["id"]: d for d in kb.get("documents", [])}
        self.doc_sections = self._load_doc_sections()

    # ------------------------------------------------------------------ helpers
    def _load_doc_sections(self):
        idx = read_json(self.ws.p("docs", "index.json"), {}) or {}
        out = {}
        for d in idx.get("documents", []):
            out[d["id"]] = {s["id"]: s.get("title") for s in d.get("sections", [])}
            if d["id"] in self.docs and d.get("url"):
                self.docs[d["id"]].setdefault("url", d.get("url"))
        return out

    def items(self, coll):
        return self.kb.get(coll, []) or []

    def get(self, eid):
        return self.index.get(eid, (None, None))[1]

    def resolve(self, coll, key):
        if key is None:
            return None
        k = str(key)
        if k in self.index:
            return k
        if coll == "systems":
            return self.sys_ids.get(k) or (self.sys_ids.get(k[4:]) if k.startswith("ext:") else None) or (
                make_id("systems", k) if make_id("systems", k) in self.index else None)
        eid = make_id(coll, k)
        if eid in self.index:
            return eid
        return self.alias_ids.get(eid) or self.alias_ids.get(k)

    def label(self, e):
        if not e:
            return ""
        for f in ("name", "title", "statement", "question", "summary", "description"):
            v = e.get(f)
            if v:
                return str(v)
        return str(e.get("key") or e.get("id"))

    def sys_label(self, key):
        sid = self.resolve("systems", key)
        e = self.get(sid) if sid else None
        return self.label(e) if e else str(key)

    def ref(self, eid, text=None, cls="ref"):
        e = self.get(eid)
        if not e:
            return esc(text or eid)
        return '<a class="%s" href="#e/%s" data-ref="%s">%s</a>' % (cls, esc(eid), esc(eid), esc(text or self.label(e)))

    def sys_ref(self, key):
        sid = self.resolve("systems", key)
        return self.ref(sid, self.sys_label(key)) if sid else esc(key)

    def sys_chips(self, keys, limit=8):
        keys = [k for k in (keys or []) if k]
        if not keys:
            return '<span class="muted">-</span>'
        out = "".join('<span class="chip">%s</span>' % self.sys_ref(k) for k in keys[:limit])
        return out + ('<span class="more">+%d</span>' % (len(keys) - limit) if len(keys) > limit else "")

    def badge(self, status, small=False):
        if not status:
            return ""
        lab, icon, tip = STATUS_INFO.get(status, (status, "", ""))
        return '<span class="badge st-%s%s" title="%s"><span class="bi" aria-hidden="true">%s</span>%s</span>' % (
            status.lower(), " sm" if small else "", esc(tip), esc(icon), esc(lab))

    def vbadge(self, v):
        if not v:
            return ""
        lab, tip = VERIFICATION_INFO.get(v, (v, ""))
        return '<span class="vbadge v-%s" title="%s">%s</span>' % (esc(v), esc(tip), esc(lab))

    def linkify(self, text):
        """Escape text and turn [ID] references into links."""
        s = esc(text)

        def rep(m):
            eid = m.group(1)
            if eid in self.index:
                return self.ref(eid, eid, "ref idref")
            return m.group(0)
        return ID_IN_TEXT.sub(rep, s)

    def paras(self, text):
        if not text:
            return ""
        return "".join("<p>%s</p>" % self.linkify(p.strip()) for p in re.split(r"\n\s*\n", str(text)) if p.strip())

    def intro(self, sec):
        intros = (self.kb.get("narrative") or {}).get("intros") or {}
        t = intros.get(sec)
        return '<div class="intro">%s</div>' % self.paras(t) if t else ""

    def _snippet(self, ev):
        repo, path, lines = ev.get("repo"), ev.get("path"), ev.get("lines")
        root = self.repo_paths.get(repo)
        if not (root and path and lines):
            return None
        fp = os.path.join(root, path)
        if fp not in self.file_cache:
            try:
                with open(fp, "r", encoding="utf-8", errors="replace") as fh:
                    self.file_cache[fp] = fh.read().split("\n")
            except OSError:
                self.file_cache[fp] = None
        src = self.file_cache[fp]
        if not src:
            return None
        a = max(1, int(lines[0]))
        b = min(len(src), max(a, int(lines[-1])), a + 11)
        body = "\n".join(src[a - 1:b])
        return a, redact_code(body)

    def cite(self, ev, with_snippet=False):
        if not isinstance(ev, dict):
            return ""
        t = ev.get("type")
        if t in ("code", "config", "contract", "sql", "stitch"):
            repo, path, lines = ev.get("repo"), ev.get("path") or "", ev.get("lines") or []
            fname = path.rsplit("/", 1)[-1]
            ln = ""
            if lines:
                ln = ":%d" % lines[0] if len(lines) < 2 or lines[0] == lines[-1] else ":%d-%d" % (lines[0], lines[-1])
            rm = self.repo_meta.get(repo) or {}
            url = web_url_for(rm.get("remote"), rm.get("commit"), path, lines or None)
            tip = "%s/%s%s%s" % (repo, path, ln, (" - " + ev["note"]) if ev.get("note") else "")
            txt = '<span class="cr">%s</span>%s%s' % (esc(repo), esc(fname), esc(ln))
            chip = ('<a class="cite cite-code" href="%s" target="_blank" rel="noopener" title="%s">%s</a>' % (esc(url), esc(tip), txt) if url
                    else '<span class="cite cite-code" title="%s">%s</span>' % (esc(tip), txt))
            if with_snippet:
                sn = self._snippet(ev)
                if sn:
                    start, body = sn
                    chip += '<pre class="snip tech-only" data-start="%d"><code>%s</code></pre>' % (start, esc(body))
            return chip
        if t == "doc":
            did = ev.get("doc")
            sec = (self.doc_sections.get(did) or {}).get(ev.get("section"))
            d = self.docs.get(did)
            title = (d.get("name") if d else None) or did
            txt = "%s%s" % (did, (" § " + sec) if sec else "")
            tip = "%s%s" % (title, (' - "%s"' % ev["quote"]) if ev.get("quote") else "")
            chip = '<a class="cite cite-doc" href="#e/%s" data-ref="%s" title="%s">%s</a>' % (esc(did), esc(did), esc(tip), esc(txt)) if d else \
                '<span class="cite cite-doc" title="%s">%s</span>' % (esc(tip), esc(txt))
            if with_snippet and ev.get("quote"):
                chip += '<blockquote class="quote">%s</blockquote>' % esc(ev["quote"])
            return chip
        if t == "jira":
            k = ev.get("issue") or ev.get("key")
            return '<a class="cite cite-jira" href="#e/%s" data-ref="%s">%s</a>' % (esc(k), esc(k), esc(k)) if k in self.index else \
                '<span class="cite cite-jira">%s</span>' % esc(k)
        if t == "git":
            return '<span class="cite cite-git tech-only" title="%s">git %s</span>' % (esc(ev.get("note") or ""), esc((ev.get("commit") or "")[:8]))
        return '<span class="cite">%s</span>' % esc(ev.get("note") or t or "source")

    def cites(self, evs, limit=3):
        uniq, seen = [], set()
        for e in evs or []:  # the same place cited twice (different notes) shows once
            if not isinstance(e, dict):
                continue
            k = (e.get("type"), e.get("repo"), e.get("path"), json.dumps(e.get("lines")), e.get("doc"), e.get("section"), e.get("key"), e.get("url"))
            if k not in seen:
                seen.add(k)
                uniq.append(e)
        evs = uniq
        if not evs:
            return '<span class="muted">-</span>'
        out = "".join(self.cite(e) for e in evs[:limit])
        if len(evs) > limit:
            out += '<span class="more">+%d</span>' % (len(evs) - limit)
        return '<span class="cites">%s</span>' % out

    def chips(self, vals, coll=None):
        out = []
        for v in vals or []:
            if coll:
                eid = self.resolve(coll, v)
                out.append('<span class="chip">%s</span>' % (self.ref(eid, self.label(self.get(eid))) if eid else esc(v)))
            else:
                out.append('<span class="chip">%s</span>' % esc(v))
        return "".join(out) or '<span class="muted">-</span>'

    def value_html(self, v, field=None):
        if v is None or v == "" or v == []:
            return '<span class="muted">-</span>'
        if field in ("systems", "from", "to", "system", "producers", "consumers", "via_system"):
            return self.sys_chips(v if isinstance(v, list) else [v], 40)
        if field in ("actors", "roles"):
            vals = v if isinstance(v, list) else [v]
            return self.chips(vals, "roles")
        if field in ("capability", "parent"):
            eid = self.resolve("capabilities", v)
            return self.ref(eid) if eid else esc(v)
        if field == "epic":
            return self.ref(v, v) if v in self.index else esc(v)
        if field == "lifecycle":
            eid = self.resolve("state_machines", v)
            return self.ref(eid) if eid else esc(v)
        if field == "sequence" and isinstance(v, list):
            items = []
            for st in v:
                if isinstance(st, dict):
                    at = st.get("at")
                    items.append("<li>%s%s %s</li>" % (self.linkify(st.get("step") or st.get("action") or ""),
                                                      (' <span class="muted">(%s)</span>' % esc(at)) if at else "", self.cites(st.get("evidence"), 2)))
                else:
                    items.append("<li>%s</li>" % self.linkify(st))
            return '<ol class="seq">%s</ol>' % "".join(items)
        if field == "doc":
            return self.ref(v) if v in self.index else esc(v)
        if isinstance(v, bool):
            return "Yes" if v else "No"
        if isinstance(v, list):
            if all(not isinstance(x, (dict, list)) for x in v):
                return self.chips([str(x) for x in v])
            return self.mini_table(v)
        if isinstance(v, dict):
            if "fields" in v and isinstance(v["fields"], list):
                return self.mini_table(v["fields"])
            return '<dl class="kv">%s</dl>' % "".join("<dt>%s</dt><dd>%s</dd>" % (esc(k), self.value_html(x)) for k, x in v.items())
        return self.linkify(v)

    def mini_table(self, rows):
        rows = [r for r in rows if isinstance(r, dict)]
        if not rows:
            return '<span class="muted">-</span>'
        cols = []
        for r in rows:
            for k in r:
                if k not in cols and k not in ("evidence",):
                    cols.append(k)
        cols = cols[:7]
        head = "".join("<th>%s</th>" % esc(c.replace("_", " ")) for c in cols)
        body = ""
        for r in rows[:200]:
            cells = ""
            for c in cols:
                x = r.get(c)
                cells += "<td>%s</td>" % (esc(", ".join(map(str, x))) if isinstance(x, list) else esc("" if x is None else
                                                                                                        (json.dumps(x) if isinstance(x, dict) else x)))
            if r.get("evidence"):
                cells += "<td>%s</td>" % self.cites(r["evidence"], 2)
            body += "<tr>%s</tr>" % cells
        ev_head = "<th>Evidence</th>" if any(r.get("evidence") for r in rows) else ""
        return '<table class="mini"><thead><tr>%s%s</tr></thead><tbody>%s</tbody></table>' % (head, ev_head, body)

    # ------------------------------------------------------------------ detail panels
    def detail(self, coll, e):
        eid = e["id"]
        h = ['<div class="d-head"><div class="d-kind">%s <span class="d-id">%s</span></div><h2>%s</h2><div class="d-badges">%s %s</div></div>' % (
            esc(COLL_LABEL.get(coll, coll)), esc(eid), esc(self.label(e) if coll != "questions" else eid), self.badge(e.get("status")),
            self.vbadge(e.get("verification")))]
        rows = []
        for f, lab, tech in DETAIL_FIELDS.get(coll, []):
            v = e.get(f)
            if v in (None, "", [], {}):
                continue
            if f == "statement" and coll == "rules":
                rows.append('<div class="d-statement">%s</div>' % self.linkify(v))
                continue
            rows.append('<div class="d-row%s"><div class="d-lab">%s</div><div class="d-val">%s</div></div>' % (
                " tech-only" if tech else "", esc(lab), self.value_html(v, f)))
        if coll == "rules" and e.get("parameters"):
            rows.append('<div class="d-row"><div class="d-lab">Parameters</div><div class="d-val">%s</div></div>' % self.mini_table(e["parameters"]))
        if coll == "apis":
            for f, lab in (("request", "Request"), ("response", "Response"), ("errors", "Errors")):
                if e.get(f):
                    rows.append('<div class="d-row"><div class="d-lab">%s</div><div class="d-val">%s</div></div>' % (lab, self.value_html(e[f])))
        if coll == "screens":
            for f, lab in (("fields", "Fields"), ("actions", "Actions"), ("ui_elements", "UI elements"), ("messages", "Messages")):
                if e.get(f):
                    rows.append('<div class="d-row"><div class="d-lab">%s</div><div class="d-val">%s</div></div>' % (lab, self.value_html(e[f])))
        if coll == "entities" and e.get("fields"):
            rows.append('<div class="d-row"><div class="d-lab">Fields</div><div class="d-val">%s</div></div>' % self.mini_table(e["fields"]))
        if coll == "capabilities" and e.get("features"):
            fl = []
            for f in e["features"]:
                refs = f.get("refs") or {}
                links = " ".join(self.ref(self.resolve(rc, k), None) for rc, ks in refs.items() for k in (ks if isinstance(ks, list) else [ks])
                                 if self.resolve(rc, k))
                fl.append("<li><b>%s</b>%s %s</li>" % (esc(f.get("name")), (" - " + esc(f.get("description"))) if f.get("description") else "", links))
            rows.append('<div class="d-row"><div class="d-lab">Features</div><div class="d-val"><ul class="flist">%s</ul></div></div>' % "".join(fl))
        if coll == "state_machines":
            rows.append('<div class="d-row"><div class="d-lab">Transitions</div><div class="d-val">%s</div></div>' % self.mini_table(e.get("transitions") or []))
        if coll == "processes":
            rows.append('<div class="d-row"><div class="d-lab">Steps</div><div class="d-val">%s</div></div>' % self.steps_table(e, compact=True))
        if coll == "questions":
            about = e.get("about") or []
            if about:
                rows.append('<div class="d-row"><div class="d-lab">About</div><div class="d-val">%s</div></div>' % " ".join(
                    '<span class="chip">%s</span>' % self.ref(a) for a in about))
        if e.get("reasoning") and e.get("status") in ("INFERRED", "UNRESOLVED"):
            rows.append('<div class="d-row"><div class="d-lab">Reasoning</div><div class="d-val">%s</div></div>' % self.linkify(e["reasoning"]))
        if e.get("conflicts"):
            cl = "".join("<li>%s %s</li>" % (self.ref(c.get("claim")) if c.get("claim") in self.index else "", esc(c.get("detail") or ""))
                         for c in e["conflicts"])
            rows.append('<div class="d-row d-conflict"><div class="d-lab">Conflicts</div><div class="d-val"><ul>%s</ul></div></div>' % cl)
        if e.get("verification_notes"):
            rows.append('<div class="d-row"><div class="d-lab">Verifier notes</div><div class="d-val">%s</div></div>' % self.value_html(e["verification_notes"]))
        if e.get("questions"):
            ql = "".join("<li>%s %s</li>" % (self.ref(q, q), esc((self.get(q) or {}).get("question", ""))) for q in e["questions"] if q in self.index)
            if ql:
                rows.append('<div class="d-row d-questions"><div class="d-lab">Open questions</div><div class="d-val"><ul>%s</ul></div></div>' % ql)
        h.append('<div class="d-body">%s</div>' % "".join(rows))
        # evidence
        evs = [x for x in (e.get("evidence") or []) if isinstance(x, dict)]
        if evs:
            items = "".join('<li>%s%s</li>' % (self.cite(x, with_snippet=True), ('<span class="enote">%s</span>' % esc(x.get("note"))) if x.get("note")
                                                and x.get("type") not in ("code", "config", "sql", "contract", "stitch") else "") for x in evs[:25])
            more = '<li class="muted">+%d more citations</li>' % (len(evs) - 25) if len(evs) > 25 else ""
            h.append('<div class="d-sec"><h3>Evidence</h3><ul class="evlist">%s%s</ul></div>' % (items, more))
        else:
            h.append('<div class="d-sec"><h3>Evidence</h3><p class="muted">No citation recorded.</p></div>')
        # links
        for title, key in (("Related", "links"), ("Referenced by", "backlinks")):
            groups = e.get(key) or {}
            parts = []
            for rc, ids in sorted(groups.items()):
                ids = [i for i in ids if i in self.index and i != eid]
                if not ids:
                    continue
                parts.append('<div class="lgrp"><span class="lg-t">%s</span>%s</div>' % (
                    esc(COLL_LABEL.get(rc, rc)), "".join('<span class="chip">%s</span>' % self.ref(i) for i in ids[:40])))
            if parts:
                h.append('<div class="d-sec"><h3>%s</h3>%s</div>' % (title, "".join(parts)))
        if e.get("sources"):
            h.append('<div class="d-foot tech-only">Sources: %s</div>' % esc(", ".join(e["sources"])))
        return '<template id="d-%s">%s</template>' % (esc(eid), "".join(h))

    # ------------------------------------------------------------------ tables
    def table(self, tid, columns, rows, filters=True, page=25, empty="Nothing was found for this catalog in the provided sources.", status_col=True):
        """columns: list of (label, cls) ; rows: list of (cells(list of html), sortkeys, status, search_text, ref)"""
        if not rows:
            return '<p class="empty">%s</p>' % esc(empty)
        head = "".join('<th class="%s" data-col="%d">%s</th>' % (esc(cls or ""), i, esc(lab)) for i, (lab, cls) in enumerate(columns))
        body = []
        for cells, keys, st, txt, ref in rows:
            tds = "".join('<td class="%s" data-k="%s">%s</td>' % (esc(columns[i][1] or ""), esc(keys[i] if i < len(keys) else ""), c)
                          for i, c in enumerate(cells))
            body.append('<tr data-st="%s" data-q="%s"%s>%s</tr>' % (esc(st or ""), esc((txt or "").lower()[:600]),
                                                                    (' data-row-ref="%s"' % esc(ref)) if ref else "", tds))
        counts = Counter(r[2] for r in rows if r[2])
        fbar = ""
        if filters:
            chips = "".join('<button class="fchip st-%s" data-st="%s" aria-pressed="false"><span class="dot"></span>%s <b>%d</b></button>' % (
                s.lower(), s, esc(STATUS_INFO[s][0]), counts[s]) for s in STATUS_ORDER if counts.get(s)) if status_col else ""
            fbar = ('<div class="tbar"><input type="search" class="tfilter" placeholder="Filter %d rows..." aria-label="Filter rows">'
                    '<div class="fchips">%s</div><button class="tcsv" title="Download as CSV">CSV</button></div>' % (len(rows), chips))
        return ('<div class="dt-wrap" id="t-%s" data-page="%d">%s<div class="dt-scroll"><table class="dt"><thead><tr>%s</tr></thead><tbody>%s</tbody></table></div>'
                '<div class="pager"></div></div>' % (esc(tid), page, fbar, head, "".join(body)))

    def steps_table(self, p, compact=False):
        rows = []
        for s in p.get("steps") or []:
            who = []
            if s.get("actor"):
                rid = self.resolve("roles", s["actor"])
                who.append(self.ref(rid, s["actor"]) if rid else esc(s["actor"]))
            if s.get("system"):
                who.append(self.sys_ref(s["system"]))
            links = []
            for f, coll in (("screen", "screens"), ("api", "apis"), ("rule", "rules"), ("integration", "integrations"), ("entity", "entities"),
                            ("job", "jobs"), ("report", "reports")):
                vals = s.get(f)
                for v in (vals if isinstance(vals, list) else [vals]) if vals else []:
                    eid = self.resolve(coll, v)
                    if eid:
                        links.append('<span class="chip">%s</span>' % self.ref(eid))
            act = self.linkify(s.get("action") or "")
            if s.get("decision"):
                act += '<div class="decision">◇ %s</div>' % esc(s["decision"])
            for b in s.get("branches") or []:
                act += '<div class="branch">if <b>%s</b>: %s</div>' % (esc(b.get("condition")), self.linkify(b.get("outcome") or b.get("goto") or ""))
            if s.get("note"):
                act += '<div class="snote">%s</div>' % self.linkify(s["note"])
            rows.append("<tr><td class=\"num\">%s</td><td>%s</td><td>%s%s</td><td>%s</td><td>%s</td></tr>" % (
                esc(s.get("n", "")), " &rarr; ".join(who) or '<span class="muted">-</span>', act, ("<div>%s</div>" % "".join(links)) if links else "",
                self.badge(s.get("status") or p.get("status"), True), self.cites(s.get("evidence"), 2 if compact else 3)))
        if not rows:
            return '<p class="muted">No steps recorded.</p>'
        return ('<table class="steps"><thead><tr><th>#</th><th>Who / where</th><th>What happens</th><th>Status</th><th>Evidence</th></tr></thead>'
                '<tbody>%s</tbody></table>' % "".join(rows))

    # ------------------------------------------------------------------ diagrams
    def sys_node(self, s, w=176, h=58):
        role = s.get("role") or "adjacent"
        cls = ROLE_CLASS.get(role, "n-adjacent")
        if s.get("code_available") is False:
            cls = "n-external"
        sub = role if role else ""
        if s.get("kind") and s.get("kind") not in ("external-system",):
            sub = "%s · %s" % (role, s["kind"])
        return D.Node(s["id"], label=self.label(s), sub=sub, cls=cls, w=w, h=h, ref=s["id"], title="%s (%s)" % (self.label(s), sub))

    def landscape_svg(self):
        systems = self.items("systems")
        if not systems:
            return ""
        pairs = defaultdict(Counter)
        for i in self.items("integrations"):
            a, b = self.resolve("systems", i.get("from")), self.resolve("systems", i.get("to"))
            via = self.resolve("systems", i.get("via_system")) if i.get("via_system") else None
            k = KIND_LABEL.get(i.get("kind"), i.get("kind") or "link")
            if a and b and via and via not in (a, b):
                pairs[(a, via)][k] += 1
                pairs[(via, b)]["routes " + k] += 1
            elif a and b and a != b:
                pairs[(a, b)][k] += 1
        nodes = [self.sys_node(s) for s in systems]
        edges = []
        for (a, b), c in pairs.items():
            lab = " · ".join("%s%s" % (k, (" ×%d" % n) if n > 1 else "") for k, n in c.most_common())
            dashed = set(c) == {"shared DB"}
            edges.append({"src": a, "dst": b, "label": lab, "dashed": dashed, "cls": "e-db" if dashed else "",
                          "title": "%s → %s: %s" % (self.label(self.get(a)), self.label(self.get(b)), lab)})
        return D.render_graph(nodes, edges, "System landscape", "Systems in scope and how they connect, derived from code.", kind="land", rank_gap=120)

    def messaging_svg(self):
        chans = self.items("channels")
        if not chans:
            return ""
        nodes, edges, seen = [], [], set()
        for c in chans:
            nodes.append(D.Node(c["id"], label=c.get("name") or c["key"], sub=c.get("broker") or "channel", cls="n-channel", w=170, h=46, ref=c["id"]))
            for p in c.get("producers") or []:
                sid = self.resolve("systems", p)
                if sid:
                    seen.add(sid)
                    edges.append({"src": sid, "dst": c["id"], "label": "publishes"})
            for p in c.get("consumers") or []:
                sid = self.resolve("systems", p)
                if sid:
                    seen.add(sid)
                    edges.append({"src": c["id"], "dst": sid, "label": "consumed by"})
        for sid in seen:
            nodes.append(self.sys_node(self.get(sid), w=170, h=52))
        return D.render_graph(nodes, edges, "Event and messaging flows", kind="msg", rank_gap=90)

    def _step_target(self, s):
        """System a step hands over to: the owner of the API it calls, or the
        receiving end of the integration it uses."""
        for f, coll, fld in (("integration", "integrations", "to"), ("api", "apis", "system")):
            v = s.get(f)
            if not v:
                continue
            eid = self.resolve(coll, v[0] if isinstance(v, list) else v)
            e = self.get(eid) if eid else None
            if e and e.get(fld):
                return e[fld]
        return None

    def process_svg(self, p):
        parts, order = [], []

        def add(pid, label, sub, cls, ref):
            if pid not in order:
                order.append(pid)
                parts.append({"id": pid, "label": label, "sub": sub, "cls": cls, "ref": ref})

        def add_sys(key):
            sid = self.resolve("systems", key)
            se = self.get(sid) if sid else None
            cls = ROLE_CLASS.get((se or {}).get("role"), "n-adjacent") if se else "n-external"
            if se and se.get("code_available") is False:
                cls = "n-external"
            add("s:" + key, self.label(se) if se else key, (se or {}).get("role") or "system", cls, sid)

        steps = p.get("steps") or []
        for s in steps:
            if s.get("actor"):
                add("a:" + s["actor"], s["actor"], "actor", "n-actor", self.resolve("roles", s["actor"]))
        for s in steps:
            if s.get("system"):
                add_sys(s["system"])
            tgt = self._step_target(s)
            if tgt:
                add_sys(tgt)
        msgs = []
        here = None  # participant where control currently is
        for s in steps:
            act = ("a:" + s["actor"]) if s.get("actor") else None
            sysp = ("s:" + s["system"]) if s.get("system") else None
            tgt = self._step_target(s)
            tgtp = ("s:" + tgt) if tgt else None
            lab = "%s. %s" % (s.get("n", ""), s.get("action") or "")
            if s.get("decision"):
                lab += "  \u25c7 " + s["decision"]
            st = s.get("status") or p.get("status") or ""
            dashed = st in ("INFERRED", "UNRESOLVED", "DOC_ONLY")
            ref = None
            for f, coll in (("api", "apis"), ("integration", "integrations"), ("screen", "screens"), ("rule", "rules"), ("entity", "entities")):
                if s.get(f):
                    v = s[f][0] if isinstance(s[f], list) else s[f]
                    ref = self.resolve(coll, v)
                    if ref:
                        break
            m = {"label": lab, "dashed": dashed, "cls": "st-%s" % st.lower() if st else "", "ref": ref}
            if act and sysp:
                src, dst = act, sysp
            elif sysp and tgtp and tgtp != sysp:
                src, dst = sysp, tgtp          # the step calls / sends to another system
            elif sysp:
                src = here if (here and here != sysp and not here.startswith("a:")) else sysp
                dst = sysp
            elif act:
                src = dst = act
            elif order:
                src = dst = here or order[0]
            else:
                continue
            m.update(src=src, dst=dst)
            msgs.append(m)
            here = dst if dst else here
            if sysp and tgtp and tgtp != sysp and s.get("integration") and not s.get("api"):
                here = sysp  # fire-and-forget / outbound call: control stays with the caller
        if not msgs:
            return ""
        lane_w = 200 if len(parts) <= 5 else 170
        return D.render_sequence(parts, msgs, "Process: %s" % self.label(p), lane_w=lane_w)

    def state_svg(self, sm):
        """Lifecycle diagram, read left to right: creation (dot) first, then each state in the
        column of its longest path from creation; changes back to an earlier state run right to
        left. Double border: final state. 'any state': the code does not check the current one.
        Dashed: not confirmed in the provided code. One arrow per pair of states."""
        trans = [t for t in sm.get("transitions") or [] if isinstance(t, dict)]
        meta = {}
        states = []
        for x in sm.get("states") or []:
            n = x.get("name") if isinstance(x, dict) else x
            if n and str(n) not in states:
                states.append(str(n))
                if isinstance(x, dict):
                    meta[str(n)] = x
        START = ("(start)", "(new)", None, "")
        for t in trans:
            for k in ("from", "to"):
                v = t.get(k)
                if v and v not in states and v not in START and v != "*":
                    states.append(v)
        if not states:
            return ""
        has_start = any(t.get("from") in START for t in trans) or any(m.get("initial") for m in meta.values())
        has_any = any(t.get("from") == "*" for t in trans)
        nodes = []
        if has_start:
            nodes.append(D.Node("st:(start)", label="start", cls="n-start", w=20, h=20, title="record created"))
        if has_any:
            nodes.append(D.Node("st:*", label="any state", sub="not checked", cls="n-state n-any", w=120, h=44,
                                title="The code changes the state without checking the current one"))
        for s_ in states:
            cls = "n-state" + (" n-terminal" if (meta.get(s_) or {}).get("terminal") else "")
            nodes.append(D.Node("st:" + s_, label=s_, cls=cls, w=max(112, int(D.text_width(s_, 13)) + 34), h=42,
                                title=s_ + (" (final)" if "n-terminal" in cls else "")))
        agg = defaultdict(list)
        weak = defaultdict(list)
        for t in trans:
            a = "st:" + ("(start)" if t.get("from") in START else t["from"])
            b = "st:" + (t.get("to") or "")
            trig = (t.get("trigger") or t.get("event") or "").strip()
            if trig.lower().startswith("not found"):
                trig = "? not in code"
            elif trig and " " not in trig.split(",")[0].strip():  # function names: short form
                trig = ", ".join(sorted({x.strip().split(".")[-1] for x in trig.split(",") if x.strip()}))
            agg[(a, b)].append(trig)
            weak[(a, b)].append(t.get("status") in ("UNRESOLVED", "INFERRED") or not t.get("evidence"))
        for s_, m in meta.items():
            if m.get("initial") and not any(b == "st:" + s_ and a == "st:(start)" for a, b in agg):
                agg[("st:(start)", "st:" + s_)].append("default")
                weak[("st:(start)", "st:" + s_)].append(False)
        ids = [n.id for n in nodes]
        succ = defaultdict(list)
        for a, b in agg:
            if a != b and a in ids and b in ids:
                succ[a].append(b)
        # columns: longest path from creation over the graph without its back edges
        roots = [i for i in ids if i in ("st:(start)", "st:*")] + [i for i in ids if i not in ("st:(start)", "st:*") and
                                                                    not any(i in v for k, v in succ.items() if k != i)]
        back, colour = set(), {}

        def dfs(u):
            colour[u] = 1
            for v in succ[u]:
                if colour.get(v) == 1:
                    back.add((u, v))
                elif not colour.get(v):
                    dfs(v)
            colour[u] = 2
        for r in roots + ids:
            if not colour.get(r):
                dfs(r)
        rank = {i: 0 for i in ids}
        base = 1 if has_start else 0
        for i in ids:
            if i not in ("st:(start)", "st:*") and i in roots:
                rank[i] = base
        for _ in range(len(ids)):
            changed = False
            for a in ids:
                for b in succ[a]:
                    if (a, b) not in back and rank[b] < rank[a] + 1:
                        rank[b] = rank[a] + 1
                        changed = True
            if not changed:
                break
        linked = {x for k in agg for x in k}
        last = max(rank.values() or [0])
        for i in ids:  # declared states nothing moves into or out of: last column, so they read as unreached
            if i not in linked and i not in ("st:(start)", "st:*"):
                rank[i] = max(last, base)
        edges = []
        for (a, b), labs in agg.items():
            lab = ", ".join(sorted(set(x for x in labs if x)))
            edges.append({"src": a, "dst": b, "label": lab[:120], "label_lines": 3, "dashed": all(weak[(a, b)]),
                          "title": "%s -> %s: %s" % (a[3:], b[3:], ", ".join(x for x in labs if x))})
        longest = max([D.text_width(e["label"], 11.5) for e in edges] or [0])
        gap = int(max(120, min(230, longest / 2.6 + 30)))
        used = sorted(set(rank.values()))
        remap = {r: k for k, r in enumerate(used)}
        return D.render_lanes(nodes, edges, [""] * len(used), {i: remap[rank[i]] for i in ids}, "Lifecycle: %s" % self.label(sm),
                              kind="sm", col_gap=gap, node_gap=26, head=12, label_max=120)

    def er_svg(self, ents):
        if not ents:
            return ""
        by_table = {}
        for e in ents:
            by_table[(e.get("table") or e.get("name") or "").lower()] = e["id"]
            by_table[(e.get("name") or "").lower()] = e["id"]
        nodes = [D.entity_node(e["id"], self.label(e) + ((" (%s)" % e["table"]) if e.get("table") and e.get("table") != self.label(e) else ""),
                               e.get("fields") or [], ref=e["id"]) for e in ents]
        edges, seen = [], set()
        for e in ents:
            targets = [r.get("table") for r in e.get("references") or [] if isinstance(r, dict)]
            targets += [f.get("target") for f in e.get("fields") or [] if isinstance(f, dict) and f.get("target")]
            for t in targets:
                tid = by_table.get(str(t or "").lower())
                if tid and tid != e["id"] and (e["id"], tid) not in seen:
                    seen.add((e["id"], tid))
                    edges.append({"src": e["id"], "dst": tid, "label": ""})
        return D.render_graph(nodes, edges, "Entity relationships", kind="er", rank_gap=70, node_gap=22)

    def legend(self, items):
        return '<div class="legend">%s</div>' % "".join('<span class="lg"><span class="sw %s"></span>%s</span>' % (c, esc(t)) for c, t in items)

    def figure(self, svg, caption, legend=None, fid=None):
        if not svg:
            return ""
        return ('<figure class="diagram"%s><div class="dg-tools"><button data-z="in" title="Zoom in" aria-label="Zoom in">+</button>'
                '<button data-z="out" title="Zoom out" aria-label="Zoom out">&minus;</button><button data-z="fit" title="Readable size" aria-label="Readable size">Fit</button>'
                '<button data-z="all" title="Whole diagram" aria-label="Show the whole diagram">All</button>'
                '<button data-z="full" title="Full screen" aria-label="Full screen">&#x26F6;</button>'
                '<button data-z="svg" title="Download as SVG" aria-label="Download as SVG">SVG</button></div><div class="dg-view">%s</div>'
                '<figcaption>%s%s</figcaption></figure>' % ((' id="%s"' % esc(fid)) if fid else "", svg, esc(caption), legend or ""))

    # ------------------------------------------------------------------ sections
    def sec(self, sid, title, body, lead=None):
        level = dict((s[0], s[3]) for s in SECTIONS).get(sid, "business")
        return ('<section id="%s" class="sec lvl-%s"><header class="sec-h"><h1>%s</h1>%s</header>%s%s</section>' % (
            sid, level, esc(title), ('<p class="lead">%s</p>' % esc(lead)) if lead else "", self.intro(sid), body))

    def kpis(self):
        c = self.meta.get("counts", {})
        qs = self.items("questions")
        high = sum(1 for q in qs if q.get("priority") == "high")
        tiles = [("Systems in scope", c.get("systems", 0), "landscape"), ("Capabilities", c.get("capabilities", 0), "capabilities"),
                 ("Business processes", c.get("processes", 0), "processes"), ("Screens", c.get("screens", 0), "screens"),
                 ("API endpoints", c.get("apis", 0), "apis"), ("Integrations", c.get("integrations", 0), "integrations"),
                 ("Business rules", c.get("rules", 0), "rules"), ("Open questions", len(qs), "questions")]
        out = []
        for lab, v, sec in tiles:
            extra = '<span class="kpi-sub">%d high priority</span>' % high if sec == "questions" and high else ""
            out.append('<a class="kpi" href="#%s"><span class="kpi-l">%s</span><span class="kpi-v">%s</span>%s</a>' % (sec, esc(lab), "{:,}".format(v), extra))
        return '<div class="kpis">%s</div>' % "".join(out)

    def confidence_chart(self):
        colls = ["capabilities", "processes", "rules", "screens", "apis", "integrations", "entities", "jobs", "doc_claims"]
        sc = self.meta.get("status_counts", {})
        rows, trows = [], []
        for coll in colls:
            counts = {k: v for k, v in (sc.get(coll) or {}).items() if k in STATUS_INFO}
            total = sum(counts.values())
            if not total:
                continue
            segs = []
            for s in STATUS_ORDER:
                n = counts.get(s, 0)
                if not n:
                    continue
                pct = 100.0 * n / total
                segs.append('<span class="seg st-%s" style="flex:%d 1 0" tabindex="0" data-tip="%s: %d of %d (%.0f%%)"></span>' % (
                    s.lower(), n, esc(STATUS_INFO[s][0]), n, total, pct))
            rows.append('<div class="cbar"><span class="cb-l">%s</span><span class="cb-bar" role="img" aria-label="%s">%s</span><span class="cb-n">%d</span></div>' % (
                esc(COLL_LABEL.get(coll, coll) + ("s" if not COLL_LABEL.get(coll, coll).endswith("s") else "")), esc(
                    ", ".join("%s %d" % (STATUS_INFO[s][0], counts[s]) for s in STATUS_ORDER if counts.get(s))), "".join(segs), total))
            trows.append("<tr><td>%s</td>%s<td class=\"num\">%d</td></tr>" % (esc(COLL_LABEL.get(coll, coll)), "".join(
                '<td class="num">%s</td>' % (counts.get(s) or "") for s in STATUS_ORDER), total))
        if not rows:
            return ""
        legend = '<div class="legend">%s</div>' % "".join('<span class="lg"><span class="sw st-%s"></span>%s</span>' % (s.lower(), esc(STATUS_INFO[s][0]))
                                                          for s in STATUS_ORDER)
        table = ('<details class="tview"><summary>Show as table</summary><table class="mini"><thead><tr><th>Catalog</th>%s<th>Total</th></tr></thead>'
                 '<tbody>%s</tbody></table></details>' % ("".join("<th>%s</th>" % esc(STATUS_INFO[s][0]) for s in STATUS_ORDER), "".join(trows)))
        return '<div class="card"><h3>How well is each catalog evidenced?</h3>%s<div class="cbars">%s</div>%s</div>' % (legend, "".join(rows), table)

    def status_guide(self):
        rows = "".join('<div class="sg">%s<span>%s</span></div>' % (self.badge(s), esc(STATUS_INFO[s][2])) for s in STATUS_ORDER)
        return ('<div class="card guide"><h3>How to read this document</h3><p>Every statement carries an evidence label. The code is treated as the source of '
                'truth; documents and Jira are checked against it.</p><div class="sgs">%s</div><p class="muted">Click any highlighted name, diagram box or '
                'citation to open its details, evidence and related items. Use the <b>Business / Functional / Technical</b> switch at the top to change the '
                'level of detail.</p></div>' % rows)

    def s_overview(self):
        nar = self.kb.get("narrative") or {}
        body = []
        purpose = nar.get("system_purpose")
        es = nar.get("executive_summary")
        if purpose:
            body.append('<div class="card purpose"><h3>What the system does</h3>%s</div>' % self.paras(purpose))
        if es:
            body.append('<div class="card exec"><h3>Executive summary</h3>%s</div>' % self.paras(es))
        else:
            core = [s for s in self.items("systems") if s.get("role") == "core"]
            body.append('<div class="card exec"><h3>Executive summary</h3><p>This knowledge base describes <b>%s</b> as implemented in %d repositories '
                        '(%d core). It was produced from the source code first; documents and Jira were reconciled against the code.</p></div>' % (
                            esc(self.meta.get("system_name")), len(self.meta.get("repos", [])), len(core)))
        body.append(self.kpis())
        if nar.get("highlights"):
            body.append('<div class="card"><h3>Key findings</h3><ul class="hl">%s</ul></div>' % "".join("<li>%s</li>" % self.linkify(h) for h in nar["highlights"]))
        # decisions needed
        qs = [q for q in self.items("questions") if q.get("priority") == "high"][:8]
        if qs:
            body.append('<div class="card attention"><h3>Decisions and confirmations needed</h3><ol class="qlist">%s</ol><a class="more-link" href="#questions">'
                        'All open questions &rarr;</a></div>' % "".join(
                            '<li>%s <span class="qtext">%s</span>%s</li>' % (self.ref(q["id"], q["id"], "ref qid"), self.linkify(q.get("question")),
                                                                            ('<span class="qdet">%s</span>' % esc(q["detail"])) if q.get("detail") else "")
                            for q in qs))
        # start here: most connected systems
        deg = Counter()
        for i in self.items("integrations"):
            for k in (i.get("from"), i.get("to")):
                sid = self.resolve("systems", k)
                if sid:
                    deg[sid] += 1
        if deg:
            top = deg.most_common(5)
            body.append('<div class="card"><h3>Start here</h3><p class="muted">The most connected systems - understanding these first gives the fastest '
                        'overview.</p><ol class="start">%s</ol></div>' % "".join(
                            "<li>%s <span class=\"muted\">%d connections</span></li>" % (self.ref(sid), n) for sid, n in top))
        body.append('<div class="grid2">%s%s</div>' % (self.status_guide(), self.confidence_chart()))
        return self.sec("overview", "Overview", "".join(body))

    def s_landscape(self):
        body = []
        legend = self.legend([("n-core", "Core system"), ("n-adjacent", "Connected system in scope"), ("n-external", "External system (no code provided)"),
                              ("n-shared", "Shared / infrastructure")]) + '<span class="lg-note">Dashed line: shared database (no direct call).</span>'
        body.append(self.figure(self.landscape_svg(), "Systems in scope and their connections, derived from code and configuration. Click a box for details.",
                                legend, "fig-landscape"))
        # upstream / downstream of core
        core = [s for s in self.items("systems") if s.get("role") == "core"] or self.items("systems")[:5]
        ud = []
        for s in core:
            up, down = Counter(), Counter()
            for i in self.items("integrations"):
                f, t = self.resolve("systems", i.get("from")), self.resolve("systems", i.get("to"))
                k = KIND_LABEL.get(i.get("kind"), i.get("kind") or "link")
                if t == s["id"] and f and f != s["id"]:
                    up[(f, k)] += 1
                if f == s["id"] and t and t != s["id"]:
                    down[(t, k)] += 1
            fmt = lambda c: "".join('<span class="chip">%s <span class="muted">%s%s</span></span>' % (self.ref(x), esc(k), (" ×%d" % n) if n > 1 else "")
                                    for (x, k), n in sorted(c.items(), key=lambda kv: self.label(self.get(kv[0][0])))) or '<span class="muted">none found</span>'
            ud.append("<tr><td>%s</td><td>%s</td><td>%s</td></tr>" % (self.ref(s["id"]), fmt(up), fmt(down)))
        body.append('<div class="card"><h3>Upstream and downstream</h3><p class="muted">Upstream systems call or send data into the system; downstream systems '
                    'are called by it or receive its data.</p><table class="mini wide"><thead><tr><th>System</th><th>Upstream (callers / senders)</th>'
                    '<th>Downstream (called / receivers)</th></tr></thead><tbody>%s</tbody></table></div>' % "".join(ud))
        rows = []
        for s in self.items("systems"):
            rows.append(([self.ref(s["id"]), esc(s.get("role") or ""), esc(s.get("kind") or ""), self.linkify(s.get("business_purpose") or s.get("description") or ""),
                          '<span class="tech-only">%s</span>' % esc(", ".join((s.get("tech_stack") or [])[:6])), self.badge(s.get("status"), True)],
                         [self.label(s), s.get("role") or "", s.get("kind") or "", "", "", s.get("status") or ""], s.get("status"),
                         " ".join([self.label(s), s.get("role") or "", s.get("kind") or "", s.get("description") or ""]), s["id"]))
        body.append('<h2>All systems</h2>' + self.table("systems", [("System", ""), ("Role", ""), ("Kind", ""), ("Purpose", "wide"), ("Technology", "tech-only"),
                                                                     ("Evidence", "")], rows))
        return self.sec("landscape", "System landscape", "".join(body), "Every application, service and external system found in scope, and how they connect.")

    def s_capabilities(self):
        caps = self.items("capabilities")
        if not caps:
            return self.sec("capabilities", "Capabilities", '<p class="empty">No capabilities have been synthesised yet. Run the capability phase.</p>')
        by_parent = defaultdict(list)
        for c in caps:
            by_parent[c.get("parent") or ""].append(c)
        cards = []
        for c in sorted(by_parent.get("", []) or caps, key=lambda x: self.label(x)):
            feats = "".join("<li>%s</li>" % esc(f.get("name")) for f in (c.get("features") or [])[:8])
            subs = "".join('<span class="chip">%s</span>' % self.ref(x["id"]) for x in by_parent.get(c.get("key"), []) + by_parent.get(c["id"], []))
            procs = (c.get("links") or {}).get("processes", [])
            cards.append('<article class="cap" data-ref="%s" tabindex="0"><header><h3>%s</h3>%s</header><p>%s</p>%s%s<div class="cap-meta">'
                         '<div><span class="ml">Systems</span>%s</div><div><span class="ml">Actors</span>%s</div>%s</div></article>' % (
                             esc(c["id"]), esc(self.label(c)), self.badge(c.get("status"), True), self.linkify(c.get("description") or ""),
                             ('<ul class="feat">%s</ul>' % feats) if feats else "", ('<div class="subs">%s</div>' % subs) if subs else "",
                             self.sys_chips(c.get("systems")), self.chips(c.get("actors"), "roles"),
                             ('<div><span class="ml">Processes</span>%s</div>' % "".join('<span class="chip">%s</span>' % self.ref(p) for p in procs)) if procs else ""))
        # capability x system matrix
        systems = [s for s in self.items("systems")]
        used = [s for s in systems if any(self.resolve("systems", x) == s["id"] for c in caps for x in (c.get("systems") or []))]
        matrix = ""
        if used:
            head = "".join('<th class="rot"><span>%s</span></th>' % esc(self.label(s)) for s in used)
            body = ""
            for c in sorted(caps, key=lambda x: self.label(x)):
                cs = {self.resolve("systems", x) for x in c.get("systems") or []}
                body += "<tr><td>%s</td>%s</tr>" % (self.ref(c["id"]), "".join('<td class="mx">%s</td>' % ("●" if s["id"] in cs else "") for s in used))
            matrix = ('<div class="card"><h3>Which systems support which capability</h3><div class="dt-scroll"><table class="matrix"><thead><tr><th></th>%s</tr>'
                      '</thead><tbody>%s</tbody></table></div></div>' % (head, body))
        return self.sec("capabilities", "Capabilities", '<div class="caps">%s</div>%s' % ("".join(cards), matrix),
                        "What the system enables the business to do, grouped as a capability map.")

    def s_processes(self):
        procs = self.items("processes")
        if not procs:
            return self.sec("processes", "Business processes", '<p class="empty">No processes have been traced yet. Run the process phase.</p>')
        rows = []
        for p in procs:
            rows.append(([self.ref(p["id"]), self.linkify(p.get("trigger") or ""), self.chips(p.get("actors"), "roles"),
                          self.sys_chips(p.get("systems"), 6), str(len(p.get("steps") or [])), self.badge(p.get("status"), True)],
                         [self.label(p), p.get("trigger") or "", "", "", "%05d" % len(p.get("steps") or []), p.get("status") or ""], p.get("status"),
                         " ".join([self.label(p), p.get("description") or "", p.get("trigger") or ""]), p["id"]))
        out = [self.table("processes", [("Process", ""), ("Trigger", "wide"), ("Actors", ""), ("Systems", ""), ("Steps", "num"), ("Evidence", "")], rows)]
        ordered = sorted(procs, key=lambda x: (0 if x.get("steps") else 1, STATUS_ORDER.index(x.get("status")) if x.get("status") in STATUS_ORDER else 9, self.label(x)))
        for pi, p in enumerate(ordered):
            svg = self.process_svg(p)
            exc = ""
            if p.get("exceptions"):
                exc = '<h4>Exceptions and alternative paths</h4><ul class="exc">%s</ul>' % "".join(
                    "<li><b>%s</b> &ndash; %s %s %s</li>" % (esc(x.get("condition") or x.get("when")), self.linkify(x.get("handling") or x.get("outcome") or ""), self.badge(x.get("status"), True) if x.get("status") else "",
                                                          self.cites(x.get("evidence"), 2) if x.get("evidence") else "") for x in p["exceptions"] if isinstance(x, dict))
            sc = ""
            if p.get("state_changes"):
                sc = '<h4>Data state changes</h4><ul class="exc">%s</ul>' % "".join(
                    "<li>%s: <b>%s</b> &rarr; <b>%s</b></li>" % (esc(x.get("entity")), esc(x.get("from") or "(new)"), esc(x.get("to"))) for x in p["state_changes"] if isinstance(x, dict))
            qs = "".join('<li>%s %s</li>' % (self.ref(q, q, "ref qid"), esc((self.get(q) or {}).get("question", ""))) for q in p.get("questions") or [] if q in self.index)
            meta = '<dl class="pmeta"><dt>Trigger</dt><dd>%s</dd><dt>Actors</dt><dd>%s</dd><dt>Outcome</dt><dd>%s</dd></dl>' % (
                self.linkify(p.get("trigger") or "-"), self.chips(p.get("actors"), "roles"), self.linkify(p.get("outcome") or "-"))
            out.append('<details class="proc" id="p-%s"%s><summary><span class="ptitle">%s</span>%s<span class="pid">%s</span></summary><div class="pbody">%s%s%s'
                       '<h4>Steps</h4>%s%s%s%s<p class="plink"><a href="#e/%s" data-ref="%s">Open details panel</a></p></div></details>' % (
                           esc(p["id"]), " open" if (len(procs) <= 3 or (p.get("steps") and pi < 2)) else "", esc(self.label(p)), self.badge(p.get("status"), True), esc(p["id"]),
                           self.paras(p.get("description")), meta,
                           self.figure(svg, "Sequence of steps across actors and systems. Dashed: inferred or unresolved. Click a step to open the linked item.") if svg else "",
                           self.steps_table(p), exc, sc, ('<div class="card attention"><h4>Open questions</h4><ul>%s</ul></div>' % qs) if qs else "",
                           esc(p["id"]), esc(p["id"])))
        return self.sec("processes", "Business processes", "".join(out), "End-to-end flows traced through screens, services, rules and data.")

    def s_screens(self):
        rows = []
        for s in self.items("screens"):
            calls = []
            for coll in ("apis",):
                calls += (s.get("links") or {}).get(coll, [])
            caps = (s.get("backlinks") or {}).get("capabilities", [])
            rows.append(([self.ref(s["id"]), '<code>%s</code>' % esc(s.get("route") or ""), self.sys_ref(s.get("system")),
                          self.linkify(s.get("purpose") or ""), "".join('<span class="chip">%s</span>' % self.ref(c) for c in caps) or "-",
                          "".join('<span class="chip">%s</span>' % self.ref(c) for c in calls[:6]) or "-", self.badge(s.get("status"), True),
                          self.cites(s.get("evidence"), 2)],
                         [self.label(s), s.get("route") or "", s.get("system") or "", "", "", "", s.get("status") or "", ""], s.get("status"),
                         " ".join([self.label(s), s.get("route") or "", s.get("purpose") or "", s.get("system") or ""]), s["id"]))
        return self.sec("screens", "Screens & journeys", self.table("screens", [("Screen", ""), ("Route", "tech-only"), ("Application", ""), ("Purpose", "wide"),
                                                                                 ("Capability", ""), ("Calls", "tech-only"), ("Status", ""), ("Evidence", "c-ev")], rows),
                        "Every user-facing screen found in the front-end code.")

    def s_roles(self):
        roles = self.items("roles")
        rows = []
        for r in roles:
            rows.append(([self.ref(r["id"]), self.linkify(r.get("description") or ""), self.sys_chips(r.get("systems")),
                          self.badge(r.get("status"), True), self.cites(r.get("evidence"), 3)],
                         [self.label(r), "", "", r.get("status") or "", ""], r.get("status"), " ".join([self.label(r), r.get("description") or ""]), r["id"]))
        out = [self.table("roles", [("Role", ""), ("Description", "wide"), ("Systems", ""), ("Status", ""), ("Evidence", "c-ev")], rows,
                          empty="No roles or permissions were found in the code.")]
        # access matrix: roles x APIs/screens
        guarded = [(coll, e) for coll in ("screens", "apis") for e in self.items(coll) if e.get("roles")]
        if roles and guarded:
            rnames = [self.label(r) for r in roles]
            head = "".join('<th class="rot"><span>%s</span></th>' % esc(n) for n in rnames)
            body = ""
            for coll, e in guarded[:300]:
                have = {str(x).upper().replace("ROLE_", "") for x in e.get("roles") or []}
                body += "<tr><td>%s <span class=\"muted\">%s</span></td>%s</tr>" % (self.ref(e["id"]), esc(COLL_LABEL[coll]), "".join(
                    '<td class="mx">%s</td>' % ("●" if n.upper().replace("ROLE_", "") in have else "") for n in rnames))
            out.append('<div class="card"><h3>Access matrix</h3><p class="muted">Which role may use which screen or API, as enforced in code.</p>'
                       '<div class="dt-scroll"><table class="matrix"><thead><tr><th></th>%s</tr></thead><tbody>%s</tbody></table></div></div>' % (head, body))
        return self.sec("roles", "Roles & access", "".join(out), "User roles and permissions as enforced by the code.")

    def s_rules(self):
        rows = []
        for r in self.items("rules"):
            params = ", ".join("%s = %s" % (p.get("name"), p.get("value")) for p in r.get("parameters") or [] if isinstance(p, dict))
            conflict = ""
            if r.get("conflicts"):
                conflict = '<div class="rconf">≠ %s</div>' % esc("; ".join(str(c.get("detail")) for c in r["conflicts"]))
            rows.append(([self.ref(r["id"], r.get("name") or r["id"]) + '<div class="rid">%s</div>' % esc(r["id"]), '%s%s' % (self.linkify(r.get("statement") or ""), conflict),
                          esc(r.get("category") or ""), esc(params), self.badge(r.get("status"), True), self.cites(r.get("evidence"), 2)],
                         [self.label(r), r.get("statement") or "", r.get("category") or "", params, r.get("status") or "", ""], r.get("status"),
                         " ".join([r["id"], r.get("name") or "", r.get("statement") or "", r.get("category") or "", params]), r["id"]))
        return self.sec("rules", "Business rules", self.table("rules", [("Rule", "nm"), ("Statement", "wide"), ("Category", ""), ("Parameters", ""), ("Status", ""),
                                                                         ("Evidence", "c-ev")], rows),
                        "Validations, limits, eligibility, calculations and workflow rules found in code, reconciled with documents.")

    def s_data(self):
        out = []
        ents = self.items("entities")
        rows = []
        for e in ents:
            rows.append(([self.ref(e["id"]), esc(e.get("table") or ""), self.sys_ref(e.get("system")), self.linkify(e.get("business_meaning") or ""),
                          str(len(e.get("fields") or [])), self.badge(e.get("status"), True), self.cites(e.get("evidence"), 2)],
                         [self.label(e), e.get("table") or "", e.get("system") or "", "", "%05d" % len(e.get("fields") or []), e.get("status") or "", ""],
                         e.get("status"), " ".join([self.label(e), e.get("table") or "", e.get("business_meaning") or ""]), e["id"]))
        out.append(self.table("entities", [("Entity", ""), ("Table", "tech-only"), ("Owned by", ""), ("Business meaning", "wide"), ("Fields", "num"),
                                           ("Status", ""), ("Evidence", "c-ev")], rows, empty="No data entities were found."))
        by_sys = defaultdict(list)
        for e in ents:
            by_sys[e.get("system") or "?"].append(e)
        ers = []
        for sysname, es in sorted(by_sys.items()):
            svg = self.er_svg(es[:40])
            if svg:
                ers.append('<details class="er"%s><summary>Data model: %s <span class="muted">%d entities</span></summary>%s</details>' % (
                    " open" if len(by_sys) <= 4 else "", esc(self.sys_label(sysname)), len(es),
                    self.figure(svg, "Entities and their relationships (PK primary key, FK foreign key).")))
        if ers:
            out.append("<h2>Data models</h2>" + "".join(ers))
        return self.sec("data", "Data model", "".join(out), "Business data the system stores and how it relates. Status flows are under Lifecycles & risks.")

    def s_integrations(self):
        out = []
        msvg = self.messaging_svg()
        rows = []
        for i in self.items("integrations"):
            what = i.get("channel") or ("%s %s" % (i.get("method") or "", i.get("path") or "")).strip()
            if not what and i.get("kind") == "database":
                what = ("table %s" % i["table"]) if i.get("table") else ("database %s" % (i.get("database") or "?"))
            what = what or i.get("file") or i.get("name") or ""
            rows.append(([self.sys_ref(i.get("from")), self.sys_ref(i.get("to")), esc(KIND_LABEL.get(i.get("kind"), i.get("kind") or "")),
                          '<code>%s</code>' % esc(what), self.linkify(i.get("trigger") or i.get("description") or ""),
                          '<span class="tech-only">%s</span>' % esc("%s (%s)" % (i.get("match"), i.get("confidence")) if i.get("match") else ""),
                          self.badge(i.get("status"), True), self.ref(i["id"], "details")],
                         [self.sys_label(i.get("from")), self.sys_label(i.get("to")), i.get("kind") or "", what, "", i.get("match") or "", i.get("status") or "", ""],
                         i.get("status"), " ".join(str(x) for x in (i.get("from"), i.get("to"), i.get("kind"), what, i.get("trigger") or "")), i["id"]))
        out.append(self.table("integrations", [("From", ""), ("To", ""), ("Kind", ""), ("What", "tech"), ("Trigger / purpose", "wide"), ("Matched by", "tech-only"),
                                               ("Status", ""), ("", "")], rows, empty="No integrations were found."))
        if msvg:
            out.append("<h2>Event and messaging flows</h2>" + self.figure(msvg, "Who publishes and who consumes each topic or queue.",
                                                                          self.legend([("n-channel", "Topic / queue"), ("n-core", "Core system"),
                                                                                       ("n-adjacent", "Connected system")])))
        ext = [s for s in self.items("systems") if s.get("code_available") is False or s.get("role") == "external"]
        if ext:
            rows = []
            for s in ext:
                callers = sorted({self.sys_label(i.get("from")) for i in self.items("integrations") if self.resolve("systems", i.get("to")) == s["id"]})
                rows.append("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
                    self.ref(s["id"]), esc(", ".join(s.get("hosts") or [])), esc(", ".join(callers)) or "-",
                    "".join(self.ref(q, q, "ref qid") + " " for q in s.get("questions") or [] if q in self.index) or "-"))
            out.append('<div class="card"><h3>External systems</h3><p class="muted">Systems referenced by the code whose own code was not provided. Their '
                       'behaviour is outside this analysis.</p><table class="mini wide"><thead><tr><th>System</th><th>Host</th><th>Used by</th><th>Questions</th>'
                       '</tr></thead><tbody>%s</tbody></table></div>' % "".join(rows))
        un = self.stitch.get("unconsumed_endpoints") or []
        if un:
            out.append('<details class="card tech-only"><summary>Endpoints with no caller in the provided code (%d)</summary><table class="mini"><tbody>%s</tbody>'
                       '</table></details>' % (len(un), "".join("<tr><td>%s</td><td><code>%s %s</code></td></tr>" % (
                           esc(u.get("repo")), esc(u.get("method") or ""), esc(u.get("path") or "")) for u in un[:500])))
        return self.sec("integrations", "Integrations & data flows", "".join(out),
                        "Every connection between systems: calls, events, files and shared databases, with upstream and downstream products.")

    def s_apis(self):
        rows = []
        for a in self.items("apis"):
            callers = sorted({self.sys_label(i.get("from")) for iid in (a.get("backlinks") or {}).get("integrations", []) for i in [self.get(iid) or {}] if i})
            rows.append((['<span class="meth m-%s">%s</span>' % (esc((a.get("method") or "").lower()), esc(a.get("method") or "")), '<code>%s</code>' % esc(a.get("path") or ""),
                          self.sys_ref(a.get("system")), self.ref(a["id"], a.get("name") if a.get("name") and a.get("name") != "%s %s" % (a.get("method"), a.get("path")) else (a.get("purpose") or "details")),
                          self.chips(a.get("roles"), "roles") if a.get("roles") else '<span class="muted">-</span>', esc(", ".join(callers)) or '<span class="muted">none found</span>',
                          self.badge(a.get("status"), True), self.cites(a.get("evidence"), 1)],
                         [a.get("method") or "", a.get("path") or "", a.get("system") or "", a.get("name") or "", "", ", ".join(callers), a.get("status") or "", ""],
                         a.get("status"), " ".join(str(x) for x in (a.get("method"), a.get("path"), a.get("system"), a.get("name"), a.get("purpose") or "")), a["id"]))
        return self.sec("apis", "API catalog", self.table("apis", [("Method", ""), ("Path", ""), ("Owned by", ""), ("Name / purpose", "wide"), ("Roles", ""),
                                                                   ("Called by", ""), ("Status", ""), ("Evidence", "c-ev")], rows, page=50),
                        "Every endpoint exposed by the systems in scope, with who calls it.")

    def s_jobs(self):
        out = []
        rows = []
        for j in self.items("jobs"):
            when = j.get("schedule_human") or describe_cron(j.get("schedule")) or j.get("schedule") or ""
            if j.get("schedule_kind") == "dataset" and not j.get("schedule_human"):
                when = "When its input data is updated (%s)" % (", ".join(map(str, j.get("datasets") or [])) or j.get("schedule") or "dataset")
            rows.append(([self.ref(j["id"]), self.sys_ref(j.get("system")), esc(when), '<code class="tech-only">%s</code>' % esc(j.get("schedule") or ""),
                          self.linkify(j.get("does") or ""), self.badge(j.get("status"), True), self.cites(j.get("evidence"), 2)],
                         [self.label(j), j.get("system") or "", when, j.get("schedule") or "", "", j.get("status") or "", ""], j.get("status"),
                         " ".join([self.label(j), j.get("does") or "", when]), j["id"]))
        out.append("<h2>Scheduled jobs, pipelines and background processing</h2>" + self.table("jobs", [("Job", ""), ("System", ""), ("When", ""), ("Expression", "tech-only"),
                                                                                         ("What it does", "wide"), ("Status", ""), ("Evidence", "c-ev")], rows,
                                                                                        empty="No scheduled jobs were found."))
        out.append(self.pipelines_html())
        rows = []
        for r in self.items("reports"):
            rows.append(([self.ref(r["id"]), self.sys_ref(r.get("system")), esc(r.get("kind") or ""), esc(r.get("format") or ""), self.linkify(r.get("description") or ""),
                          self.badge(r.get("status"), True), self.cites(r.get("evidence"), 2)],
                         [self.label(r), r.get("system") or "", r.get("kind") or "", r.get("format") or "", "", r.get("status") or "", ""], r.get("status"),
                         " ".join([self.label(r), r.get("kind") or "", r.get("description") or ""]), r["id"]))
        out.append("<h2>Reports, notifications and files</h2>" + self.table("reports", [("Output", ""), ("System", ""), ("Kind", ""), ("Format", ""),
                                                                                         ("Description", "wide"), ("Status", ""), ("Evidence", "c-ev")], rows,
                                                                                        empty="No reports, notifications or file outputs were found."))
        comps = self.items("components")
        if comps:
            rows = []
            for c in comps:
                rows.append(([self.ref(c["id"]), self.sys_ref(c.get("system")), esc(c.get("kind") or ""), esc(c.get("image") or c.get("schedule") or ""),
                              self.cites(c.get("evidence"), 1)], [self.label(c), c.get("system") or "", c.get("kind") or "", "", ""], c.get("status"),
                             " ".join([self.label(c), c.get("kind") or ""]), c["id"]))
            out.append('<div class="tech-only"><h2>Deployable components</h2>%s</div>' % self.table(
                "components", [("Component", ""), ("System", ""), ("Kind", ""), ("Image / schedule", ""), ("Evidence", "c-ev")], rows, status_col=False))
        return self.sec("jobs", "Schedules, pipelines & outputs", "".join(out), "Work the system does on a schedule or in the background, and what it produces.")

    def s_config(self):
        rows = []
        for c in self.items("configs"):
            rows.append(([self.ref(c["id"]), self.sys_ref(c.get("system")), esc(c.get("kind") or ""), '<code>%s</code>' % esc(c.get("value") or ""),
                          self.linkify(c.get("description") or ""), self.badge(c.get("status"), True), self.cites(c.get("evidence"), 2)],
                         [self.label(c), c.get("system") or "", c.get("kind") or "", c.get("value") or "", "", c.get("status") or "", ""], c.get("status"),
                         " ".join(str(x) for x in (self.label(c), c.get("key"), c.get("description") or "")), c["id"]))
        return self.sec("config", "Configuration & flags", self.table("configs", [("Setting", ""), ("System", ""), ("Kind", ""), ("Value", ""), ("Meaning", "wide"),
                                                                                 ("Status", ""), ("Evidence", "c-ev")], rows,
                                                                                empty="No business-relevant configuration or feature flags were catalogued."),
                        "Feature flags and business-relevant settings that change behaviour without code changes. Secret values are never shown.")

    def s_docs(self):
        out = []
        claims = self.items("doc_claims")
        cs = Counter(c.get("status") for c in claims)
        if claims:
            total = len(claims)
            out.append('<div class="kpis small">%s</div>' % "".join(
                '<div class="kpi"><span class="kpi-l">%s</span><span class="kpi-v">%d</span><span class="kpi-sub">%.0f%% of claims</span></div>' % (
                    esc(lab), cs.get(st, 0), 100.0 * cs.get(st, 0) / total)
                for st, lab in (("CORROBORATED", "Confirmed by code"), ("CONFLICT", "Contradicted by code"), ("DOC_ONLY", "Not found in code"),
                                ("UNRESOLVED", "Could not be checked"))))
        rows = []
        for d in self.items("documents"):
            dc = Counter(c.get("status") for c in claims if c.get("doc") == d["id"])
            rows.append(([self.ref(d["id"], d["id"]), esc(self.label(d)), esc(d.get("type") or ""), esc(d.get("authority") or ""), self.linkify(d.get("summary") or ""),
                          " ".join('<span class="bc">%s <b>%d</b></span>' % (self.badge(s, True), dc[s]) for s in STATUS_ORDER if dc.get(s)) or '<span class="muted">-</span>'],
                         [d["id"], self.label(d), d.get("type") or "", d.get("authority") or "", "", ""], None,
                         " ".join(str(x) for x in (d["id"], self.label(d), d.get("summary") or "")), d["id"]))
        out.append("<h2>Documents reviewed</h2>" + self.table("documents", [("ID", "nw"), ("Title", ""), ("Type", ""), ("Authority", ""), ("Summary", "wide"),
                                                                             ("Claims", "")], rows, status_col=False, empty="No documents were provided."))
        rows = []
        for c in claims:
            linked = "".join('<span class="chip">%s</span>' % self.ref(x) for ids in (c.get("links") or {}).values() for x in ids)
            rows.append(([self.linkify(c.get("statement") or ""), self.cite({"type": "doc", "doc": c.get("doc"), "section": c.get("section"), "quote": c.get("quote")}),
                          self.badge(c.get("status"), True), esc(c.get("conflict") or ""), linked or '<span class="muted">-</span>'],
                         [c.get("statement") or "", c.get("doc") or "", c.get("status") or "", c.get("conflict") or "", ""], c.get("status"),
                         " ".join(str(x) for x in (c.get("statement"), c.get("doc"), c.get("conflict") or "")), c["id"]))
        out.append("<h2>What the documents say, checked against the code</h2>" + self.table(
            "claims", [("Claim in document", "wide"), ("Source", ""), ("Result", ""), ("Code says", "wide"), ("Linked to", "")], rows,
            empty="No document claims have been extracted yet."))
        return self.sec("docs", "Documentation check", "".join(out), "Each statement in the SOPs, business documents and wiki pages, checked against the code.")

    def s_jira(self):
        rows = []
        for j in self.items("jira"):
            linked = "".join('<span class="chip">%s</span>' % self.ref(x) for ids in (j.get("links") or {}).values() for x in ids)
            cap = self.resolve("capabilities", j.get("capability")) if j.get("capability") else None
            flag = ""
            if (j.get("status_text") or "").lower() in ("done", "closed", "resolved") and not j.get("code_repos") and (j.get("type") or "").lower() not in ("epic",):
                flag = '<span class="flag" title="Marked done but no commit references it">no code trace</span>'
            rows.append(([self.ref(j["id"], j["id"]), esc(j.get("name") or ""), esc(j.get("type") or ""), esc(j.get("status_text") or ""),
                          self.ref(cap) if cap else '<span class="muted">-</span>', (linked or '<span class="muted">-</span>'),
                          '<span class="tech-only">%s</span>%s' % (esc(", ".join(j.get("code_repos") or [])), flag)],
                         [j["id"], j.get("name") or "", j.get("type") or "", j.get("status_text") or "", "", "", ", ".join(j.get("code_repos") or [])], None,
                         " ".join(str(x) for x in (j["id"], j.get("name"), j.get("type"), j.get("status_text"), j.get("epic") or "")), j["id"]))
        return self.sec("jira", "Jira traceability", self.table("jira", [("Issue", "nw"), ("Summary", "wide"), ("Type", ""), ("Status", ""), ("Capability", ""),
                                                                         ("Linked items", ""), ("Code trace", "")], rows, status_col=False,
                                                                        empty="No Jira data was provided."),
                        "Tickets linked to capabilities, rules and the code that implements them (via commit messages).")

    def s_glossary(self):
        rows = []
        for g in sorted(self.items("glossary"), key=lambda x: self.label(x).lower()):
            rows.append(([self.ref(g["id"]), self.linkify(g.get("definition") or ""), esc(", ".join(g.get("synonyms") or [])),
                          '<span class="tech-only">%s</span>' % esc(", ".join(g.get("code_identifiers") or [])), self.badge(g.get("status"), True)],
                         [self.label(g).lower(), "", "", "", g.get("status") or ""], g.get("status"), " ".join([self.label(g), g.get("definition") or ""]), g["id"]))
        return self.sec("glossary", "Glossary", self.table("glossary", [("Term", ""), ("Definition", "wide"), ("Also called", ""), ("Names in code", "tech-only"),
                                                                       ("Status", "")], rows, page=60, empty="No glossary terms were recorded."),
                        "Business vocabulary and the names the code uses for it.")

    def s_questions(self):
        rows = []
        pr = {"high": "1", "medium": "2", "low": "3"}
        for q in self.items("questions"):
            about = "".join('<span class="chip">%s</span>' % self.ref(a) for a in (q.get("about") or [])[:4] if a in self.index)
            rows.append(([self.ref(q["id"], q["id"], "ref qid"), '<span class="prio p-%s">%s</span>' % (esc(q.get("priority")), esc(q.get("priority"))),
                          '%s%s' % (self.linkify(q.get("question") or ""), ('<div class="qdet">%s</div>' % esc(q["detail"])) if q.get("detail") else ""),
                          about or '<span class="muted">-</span>', esc(q.get("owner") or ""), esc(q.get("why") or ""), self.cites(q.get("evidence"), 2)],
                         [q["id"], pr.get(q.get("priority"), "9"), q.get("question") or "", "", q.get("owner") or "", q.get("why") or "", ""], None,
                         " ".join(str(x) for x in (q["id"], q.get("question"), q.get("owner"), q.get("why"), q.get("detail") or "")), q["id"]))
        out = [self.table("questions", [("ID", "nw"), ("Priority", "nw"), ("Question", "wide"), ("About", ""), ("Owner", ""), ("Raised because", ""), ("Evidence", "c-ev")],
                          rows, status_col=False, page=50, empty="No open questions.")]
        an = self.items("anomalies")
        if an:
            out.append('<div class="card"><h3>Anomalies noticed in the code</h3><ul class="anom">%s</ul></div>' % "".join(
                "<li>%s %s</li>" % (self.linkify(a.get("description") or a.get("key")), self.cites(a.get("evidence"), 2)) for a in an))
        return self.sec("questions", "Open questions", "".join(out),
                        "Everything that could not be confirmed from code, where documents disagree with code, or where an owner must decide. Download as CSV to track.")

    def s_repos(self):
        rows = []
        for r in self.meta.get("repos", []):
            rows.append(([esc(r["name"]), esc(r.get("role") or ""), esc(r.get("type") or ""), "{:,}".format(r.get("loc") or 0), "{:,}".format(r.get("files") or 0),
                          esc(r.get("branch") or ""), '<code>%s</code>' % esc((r.get("commit") or "")[:10]), esc((r.get("last_commit_date") or "")[:10]),
                          ('<span class="flag">uncommitted changes</span>' if r.get("dirty") else "")],
                         [r["name"], r.get("role") or "", r.get("type") or "", "%012d" % (r.get("loc") or 0), "%09d" % (r.get("files") or 0), r.get("branch") or "",
                          r.get("commit") or "", r.get("last_commit_date") or "", ""], None, " ".join(str(x) for x in (r["name"], r.get("role"), r.get("type"))), None))
        return self.sec("repos", "Applications & repositories", self.table("repos", [("Repository", ""), ("Role", ""), ("Type", ""), ("Lines of code", "num"),
                                                                                    ("Files", "num"), ("Branch", ""), ("Commit analysed", ""), ("Last commit", ""), ("", "")],
                                                                                   rows, status_col=False),
                        "The exact source snapshot this document describes.")

    def s_method(self):
        v = self.val.get("summary") or {}
        checks = self.val.get("checks") or {}
        phases = self.meta.get("phases") or {}
        prow = "".join("<tr><td>%s</td><td>%s</td><td class=\"num\">%s</td><td class=\"num\">%s</td><td class=\"num\">%s</td></tr>" % (
            esc(k), esc(p.get("status") or ""), p.get("packets") or "", p.get("done") or "", p.get("failed") or "") for k, p in phases.items())
        vrow = "".join("<tr><td>%s</td><td>%s</td></tr>" % (esc(k.replace("_", " ")), esc(json.dumps(x) if isinstance(x, (dict, list)) else x)) for k, x in checks.items())
        vc = Counter()
        for coll, d in (self.meta.get("verification_counts") or {}).items():
            for k, n in d.items():
                if k and k != "null":
                    vc[k] += n
        vlist = "".join('<li>%s <b>%d</b> &ndash; %s</li>' % (self.vbadge(k), vc[k], esc(VERIFICATION_INFO.get(k, ("", ""))[1])) for k in VERIFICATION_INFO if vc.get(k))
        body = ('<div class="grid2"><div class="card"><h3>How this document was produced</h3><ol class="method">'
                '<li><b>Inventory.</b> Every repository was profiled: languages, frameworks, entry points, contracts, deployables.</li>'
                '<li><b>Code scan.</b> A deterministic scanner extracted endpoints, client calls, events, jobs, entities, rules, screens and security checks '
                'with file and line references.</li>'
                '<li><b>Cross-repository stitching.</b> Calls, events, shared databases and contracts were matched across repositories to find upstream and '
                'downstream connections.</li>'
                '<li><b>Analyst swarm.</b> Parallel analysts read the code in work packets and described screens, rules, processes and capabilities, each '
                'statement with citations.</li>'
                '<li><b>Documents and Jira.</b> SOPs, business documents, wiki pages and tickets were read and every claim was checked against the code.</li>'
                '<li><b>Verification.</b> Independent verifiers re-read the cited code for a sample of high-impact statements; all citations were checked '
                'mechanically.</li></ol></div>'
                '<div class="card"><h3>Quality checks</h3><dl class="pmeta"><dt>Citations checked</dt><dd>%s</dd><dt>Citation accuracy</dt><dd>%s%%</dd>'
                '<dt>Errors</dt><dd>%s</dd><dt>Warnings</dt><dd>%s</dd><dt>Source repositories left unchanged</dt><dd>%s</dd></dl><h4>Review level</h4><ul class="vl">%s</ul>'
                '<details><summary>All checks</summary><table class="mini"><tbody>%s</tbody></table></details></div></div>'
                '<div class="card tech-only"><h3>Phases</h3><table class="mini"><thead><tr><th>Phase</th><th>Status</th><th>Packets</th><th>Done</th><th>Failed</th></tr></thead>'
                '<tbody>%s</tbody></table></div>'
                '<div class="card"><h3>Limitations</h3><ul><li>Behaviour that lives outside the provided repositories (external systems, manual steps, '
                'databases without code) is marked as such and listed as open questions.</li><li>Runtime configuration that differs per environment may change '
                'behaviour; values shown are those found in the repositories.</li><li>Statements marked Inferred or Docs only should be confirmed by the '
                'owners named in the open-questions register.</li></ul></div>') % (
            esc(v.get("citations_checked", "-")), esc(v.get("citation_accuracy_pct", "-")), esc(v.get("errors", "-")), esc(v.get("warnings", "-")),
            "yes" if v.get("read_only_respected", True) else "NO - see validation", vlist, vrow, prow)
        return self.sec("method", "Method & coverage", body)

    # ------------------------------------------------------------------ page
    def search_index(self):
        out = []
        for eid, (coll, e) in self.index.items():
            txt = " ".join(str(e.get(f) or "") for f in ("description", "statement", "purpose", "business_meaning", "definition", "question", "route", "path", "trigger"))
            out.append([eid, self.label(e)[:140], COLL_LABEL.get(coll, coll), txt[:300], e.get("status") or ""])
        return out

    def render(self):
        sections = [self.s_overview(), self.s_architecture(), self.s_landscape(), self.s_context(), self.s_topics(), self.s_capabilities(), self.s_processes(),
                    self.s_explorer(), self.s_screens(), self.s_roles(), self.s_rules(), self.s_data(), self.s_dictionary(), self.s_lifecycles(),
                    self.s_integrations(), self.s_apis(), self.s_jobs(), self.s_cloud(), self.s_config(),
                    self.s_engineering(), self.s_docs(), self.s_jira(), self.s_glossary(), self.s_questions(),
                    self.s_repos(), self.s_memory(), self.s_method()]
        counts = {"landscape": len(self.items("systems")), "capabilities": len(self.items("capabilities")), "processes": len(self.items("processes")),
                  "screens": len(self.items("screens")), "roles": len(self.items("roles")), "rules": len(self.items("rules")), "data": len(self.items("entities")),
                  "integrations": len(self.items("integrations")), "apis": len(self.items("apis")), "jobs": len(self.items("jobs")) + len(self.items("reports")),
                  "config": len(self.items("configs")), "docs": len(self.items("doc_claims")), "jira": len(self.items("jira")), "glossary": len(self.items("glossary")),
                  "questions": len(self.items("questions")), "repos": len(self.meta.get("repos", [])), "context": len(self.items("contexts")),
                  "lifecycles": len(self.items("state_machines")) + len(self.items("findings")), "cloud": len(self.items("resources")),
                  "engineering": len(((self.kb.get("context") or {}).get("engineering") or {}).get("hotspots") or []),
                  "dictionary": len(self.deep()["dm"].get("tables") or []), "topics": len(self.deep()["topics"])}
        nav, group = [], None
        for sid, title, grp, level in SECTIONS:
            if grp != group:
                if group is not None:
                    nav.append("</ul>")
                nav.append('<div class="ng">%s</div><ul>' % esc(grp))
                group = grp
            n = counts.get(sid)
            nav.append('<li class="lvl-%s"><a href="#%s">%s%s</a></li>' % (level, sid, esc(title), ('<span class="nc">%s</span>' % n) if n else ""))
        nav.append("</ul>")
        templates = "".join(self.detail(coll, e) for eid, (coll, e) in self.index.items())
        css = (ASSETS / "report.css").read_text(encoding="utf-8")
        js = (ASSETS / "report.js").read_text(encoding="utf-8")
        sidx = json.dumps(self.search_index(), ensure_ascii=False).replace("</", "<\\/")
        name = self.meta.get("system_name") or "System"
        gen = (self.meta.get("generated_at") or "")[:16].replace("T", " ")
        org = self.meta.get("organisation")
        repos = self.meta.get("repos", [])
        return """<!DOCTYPE html>
<html lang="en" data-depth="functional">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="generator" content="system-knowledge-base">
<title>{title}</title>
<style>{css}</style>
</head>
<body>
<a class="skip" href="#main">Skip to content</a>
<header class="top">
  <button class="navtoggle" aria-label="Toggle navigation">&#9776;</button>
  <div class="brand"><span class="b-name">{name}</span><span class="b-sub">Functional knowledge base</span></div>
  <div class="search"><input id="q" type="search" placeholder="Search systems, screens, rules, APIs..." aria-label="Search the knowledge base" autocomplete="off"><div id="qres" role="listbox"></div></div>
  <div class="depth" role="group" aria-label="Level of detail"><button data-depth="business">Business</button><button data-depth="functional">Functional</button><button data-depth="technical">Technical</button></div>
  <button class="icon" id="theme" title="Switch light / dark" aria-label="Switch light or dark theme"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="8"/><path d="M12 4a8 8 0 0 0 0 16z" fill="currentColor"/></svg></button>
  <button class="icon" id="print" title="Print or save as PDF" aria-label="Print"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 9V4h10v5"/><rect x="4" y="9" width="16" height="7" rx="2"/><path d="M7 14h10v6H7z"/></svg></button>
</header>
<nav class="side" aria-label="Sections">{nav}<div class="side-foot">Generated {gen}<br>{nrepos} repositories analysed</div></nav>
<main id="main">
<div class="cover"><div class="c-org">{org}</div><h1 class="c-title">{name}</h1><div class="c-sub">{subtitle}</div>
<div class="c-meta"><span>Audience: {audience}</span><span>Generated: {gen}</span><span>Scope: {nrepos} repositories, {ndocs} documents, {njira} Jira issues</span></div></div>
{sections}
<footer class="foot">Generated from source code at the commits listed under Applications &amp; repositories. Evidence labels: code is the source of truth.</footer>
</main>
<aside id="drawer" aria-hidden="true" aria-label="Details"><div class="dr-bar"><button id="dr-back" aria-label="Back">&larr;</button><span class="dr-crumb"></span><button id="dr-close" aria-label="Close">&times;</button></div><div class="dr-body"></div></aside>
<div id="tip" role="tooltip"></div>
<div id="templates" hidden>{templates}</div>
<script id="search-index" type="application/json">{sidx}</script>
<script>{js}</script>
</body>
</html>
""".format(title=esc("%s - Functional knowledge base" % name), css=css, name=esc(name), nav="".join(nav), gen=esc(gen), nrepos=len(repos),
           org=esc(org or ""), subtitle=esc(self.meta.get("subtitle") or "Holistic view of applications, processes, data and integrations"),
           audience=esc(self.meta.get("audience") or "Product Owners and SMEs"), ndocs=len(self.items("documents")), njira=len(self.items("jira")),
           sections="".join(sections), templates=templates, sidx=sidx, js=js)


def build_report(ws, out=None):
    kb = read_json(ws.p("kb", "kb.json"))
    if not kb:
        raise SystemExit("report: kb/kb.json not found - run `kbtool merge` first")
    validation = read_json(ws.p("kb", "validation.json"), {}) or {}
    stitch = read_json(ws.p("stitch", "links.json"), {}) or {}
    rep = Report(ws, kb, validation, stitch)
    html_text = rep.render()
    name = slugify(kb.get("meta", {}).get("system_name") or "system")
    out = Path(out) if out else ws.p("report", "%s-knowledge-base.html" % name)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html_text, encoding="utf-8")
    ws.mark_phase("report", "done", path=str(out), bytes=len(html_text.encode("utf-8")))
    print("report: %s (%.1f KB)" % (out, len(html_text.encode("utf-8")) / 1024.0))
    return out
