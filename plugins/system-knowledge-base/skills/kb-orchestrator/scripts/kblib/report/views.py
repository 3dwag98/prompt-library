"""Report sections for the estate context: context map, lifecycles and risks, schedules and
pipelines, cloud infrastructure, and the engineering guide.

Mixed into the Report class (build.py). Everything is rendered from kb.json; diagrams use
the same layered-graph renderer and role palette as the rest of the report (role hues for
systems, neutral grey for resources and channels, status colours only for evidence and risk)."""

import re
from collections import Counter, defaultdict

from . import diagrams as D
from .diagrams import esc

FINDING_LABEL = {
    "confirmed": ("Confirmed risk", "!", "Every step of the failing sequence was traced in code."),
    "likely": ("Likely risk", "?", "One step could not be confirmed (runtime configuration, another repository, broker behaviour)."),
    "smell": ("Fragile", "~", "Correct today only because of a convention or a guarantee held elsewhere."),
}
IMPACT_ORDER = {"money": 0, "data-integrity": 1, "security": 2, "user-visible": 3, "ops-only": 4, "cosmetic": 5}
DEP_CODE = [("http", "H", "HTTP / gRPC / SOAP call"), ("message", "E", "event or message"), ("file", "F", "file or bucket"),
            ("database", "D", "shared database or table"), ("invoke", "I", "direct invocation (function, job, workflow)"),
            ("dependency", "P", "pipeline dependency"), ("contract", "C", "contract")]
KIND_TO_CODE = {"http": "H", "grpc": "H", "soap": "H", "message": "E", "file": "F", "database": "D", "invoke": "I", "dependency": "P", "contract": "C"}
WIRING_LABEL = {"triggers": "triggers", "notifies": "notifies", "subscribes": "delivers to", "targets": "runs", "routes": "routes to",
                "integrates": "calls", "dead-letter": "dead letters to", "orchestrates": "orchestrates", "runs": "runs"}


# --------------------------------------------------------------------------
# schedule parsing for the timeline
# --------------------------------------------------------------------------

def _field_values(f, lo, hi):
    """Values of one cron field, or None when it is not a fixed list (e.g. '*')."""
    if f in ("*", "?"):
        return None
    out = set()
    for part in f.split(","):
        m = re.match(r"^(\d+)(?:-(\d+))?(?:/(\d+))?$", part)
        if m:
            a = int(m.group(1))
            b = int(m.group(2)) if m.group(2) else (hi if m.group(3) else a)
            step = int(m.group(3) or 1)
            out.update(range(a, b + 1, step))
            continue
        m = re.match(r"^\*/(\d+)$", part)
        if m:
            out.update(range(lo, hi + 1, int(m.group(1))))
            continue
        return None
    return sorted(x for x in out if lo <= x <= hi)


def schedule_times(expr):
    """Minutes of the day at which a schedule fires, plus a note; ([], note) when not time-of-day based."""
    if not expr:
        return [], "no schedule"
    e = str(expr).strip()
    e = re.sub(r"^cron\s*=\s*", "", e)
    presets = {"@hourly": list(range(0, 1440, 60)), "@daily": [0], "@midnight": [0], "@weekly": [0], "@monthly": [0], "@yearly": [0],
               "@annually": [0]}
    if e in presets:
        return presets[e], {"@weekly": "weekly", "@monthly": "monthly", "@yearly": "yearly", "@annually": "yearly"}.get(e, "")
    m = re.match(r"^(?:rate\()?\s*(\d+)\s*(minute|hour|day)s?\)?$", e, re.I)
    if m:
        n, unit = int(m.group(1)), m.group(2).lower()
        step = n if unit == "minute" else (n * 60 if unit == "hour" else 1440)
        return list(range(0, 1440, max(step, 1))), ""
    m = re.match(r"^timedelta\(\s*(hours|minutes)\s*=\s*(\d+)", e)
    if m:
        step = int(m.group(2)) * (60 if m.group(1) == "hours" else 1)
        return list(range(0, 1440, max(step, 1))), ""
    m = re.match(r"^cron\((.*)\)$", e)
    aws = bool(m)
    if m:
        e = m.group(1)
    parts = e.split()
    if len(parts) == 6:
        # cloud scheduler: minute hour day month weekday year; Spring/Quartz: second minute hour day month weekday
        parts = parts[:5] if aws or re.match(r"^\d{4}$", parts[-1]) else parts[1:]
    if len(parts) != 5:
        return [], "not a time-of-day schedule"
    mins, hrs = _field_values(parts[0], 0, 59), _field_values(parts[1], 0, 23)
    if parts[1] in ("*", "?"):
        hrs = list(range(24))
    if mins is None:
        mins = list(range(0, 60, 5)) if parts[0] in ("*",) else None
    if mins is None or hrs is None:
        return [], "not a time-of-day schedule"
    note = ""
    if parts[2] not in ("*", "?") or parts[3] != "*":
        note = "on some days only"
    elif parts[4] not in ("*", "?"):
        note = "on some weekdays only"
    return sorted({h * 60 + mi for h in hrs for mi in mins}), note


class ContextViews(object):
    """Mixin: needs Report's items/get/resolve/label/ref/sys_ref/badge/cites/table/figure/sec/linkify/legend."""

    # ------------------------------------------------------------------ helpers
    def ctx(self):
        return self.kb.get("context") or {}

    def finding_chip(self, label):
        lab = str(label or "").lower()
        name, icon, tip = FINDING_LABEL.get(lab, (label or "-", "·", ""))
        return '<span class="fl fl-%s" data-tip="%s"><span class="bi">%s</span>%s</span>' % (esc(lab), esc(tip), esc(icon), esc(name))

    def _sys_short(self, key):
        eid = self.resolve("systems", key)
        return self.label(self.get(eid)) if eid else str(key or "?").replace("ext:", "")

    # ------------------------------------------------------------------ context map
    def owned_data_html(self, items):
        """Owned data as links to entities where they resolve, plain chips otherwise."""
        refs, plain = [], []
        for x in items[:10]:
            eid = self.resolve("entities", x)
            if eid:
                refs.append(self.ref(eid))
            else:
                plain.append(str(x))
        return "<br>".join(refs) + (("<br>" if refs and plain else "") + self.chips(plain) if plain else "")

    def contexts_svg(self, ctxs):
        nodes, edges = [], []
        ids = {}
        for c in ctxs:
            ids[c["key"].lower()] = c["id"]
            ids[(c.get("name") or "").lower()] = c["id"]
            n_sys = len(c.get("systems") or [])
            nodes.append(D.Node(c["id"], label=self.label(c), sub="%d system%s" % (n_sys, "" if n_sys == 1 else "s"), cls="n-core", w=190, h=56, ref=c["id"],
                                title=self.label(c)))
        for c in ctxs:
            for r in c.get("relations") or []:
                if not isinstance(r, dict):
                    continue
                other = ids.get(str(r.get("to") or "").lower()) or self.resolve("contexts", r.get("to"))
                if not other or other == c["id"]:
                    continue
                pat = r.get("pattern") or "relation"
                coup = r.get("coupling")
                downstream = str(r.get("direction") or "").lower() in ("upstream-of", "supplies", "downstream", "provides-to")
                src, dst = (c["id"], other) if downstream or not r.get("direction") else (other, c["id"])
                edges.append({"src": src, "dst": dst, "label": pat + (" · " + coup if coup else ""), "dashed": coup in ("data", "shared-data"),
                              "title": "%s → %s: %s" % (self.label(self.get(src)), self.label(self.get(dst)), pat)})
        return D.render_graph(nodes, edges, "Context map", "Bounded contexts and the relationship pattern between them.", kind="ctx", rank_gap=140)

    def dependency_matrix(self):
        pairs = defaultdict(Counter)
        for i in self.items("integrations"):
            a, b = self.resolve("systems", i.get("from")), self.resolve("systems", i.get("to"))
            if a and b and a != b:
                pairs[(a, b)][KIND_TO_CODE.get(i.get("kind"), "?")] += 1
        if not pairs:
            return ""
        deg = Counter()
        for (a, b), c in pairs.items():
            deg[a] += sum(c.values())
            deg[b] += sum(c.values())
        systems = [s for s in sorted(deg, key=lambda x: (-deg[x], self.label(self.get(x))))][:28]
        internal = [s for s in systems if (self.get(s) or {}).get("code_available") is not False]
        cols = systems
        head = "".join('<th class="rot"><span>%s</span></th>' % esc(self.label(self.get(s))) for s in cols)
        body = []
        for a in internal:
            cells = []
            for b in cols:
                c = pairs.get((a, b))
                if c:
                    codes = " ".join(k for k, _ in sorted(c.items()))
                    tip = "%s → %s: %s" % (self.label(self.get(a)), self.label(self.get(b)), ", ".join(
                        "%s ×%d" % (next(d for k, cc, d in DEP_CODE if cc == code), n) if any(cc == code for _k, cc, _d in DEP_CODE) else code for code, n in c.items()))
                    cells.append('<td class="mx" data-tip="%s">%s</td>' % (esc(tip), esc(codes)))
                else:
                    cells.append('<td class="mx"></td>')
            body.append("<tr><td>%s</td>%s</tr>" % (self.ref(a), "".join(cells)))
        legend = '<p class="muted mx-legend">%s</p>' % " &middot; ".join("<b>%s</b> %s" % (esc(c), esc(d)) for _k, c, d in DEP_CODE)
        return ('<h2>Who depends on whom</h2><p class="muted">Rows call or feed the columns. Derived from code and infrastructure wiring; open the '
                'integration catalog for evidence.</p><div class="dt-scroll"><table class="matrix"><thead><tr><th>From \\ To</th>%s</tr></thead><tbody>%s</tbody>'
                '</table></div>%s' % (head, "".join(body), legend))

    def ownership_matrix(self):
        stores = [s for s in self.ctx().get("data_stores") or [] if s.get("writers") or s.get("readers")]
        if not stores:
            return ""
        shared = [s for s in stores if len(s.get("writers") or []) > 1]
        stores.sort(key=lambda s: (0 if len(s.get("writers") or []) > 1 else 1, s["kind"], s["name"].lower()))
        stores = stores[:80]
        systems = []
        for s in stores:
            for x in (s.get("writers") or []) + (s.get("readers") or []):
                if x not in systems:
                    systems.append(x)
        head = "".join('<th class="rot"><span>%s</span></th>' % esc(self._sys_short(x)) for x in systems)
        body = []
        for s in stores:
            cells = []
            for x in systems:
                if x == s.get("owner"):
                    cells.append('<td class="mx own" data-tip="%s owns %s (%s)">O</td>' % (esc(self._sys_short(x)), esc(s["name"]), esc(s.get("owner_reason") or "")))
                elif x in (s.get("writers") or []):
                    cells.append('<td class="mx wr" data-tip="%s writes %s">W</td>' % (esc(self._sys_short(x)), esc(s["name"])))
                elif x in (s.get("readers") or []):
                    cells.append('<td class="mx rd" data-tip="%s reads %s">R</td>' % (esc(self._sys_short(x)), esc(s["name"])))
                else:
                    cells.append('<td class="mx"></td>')
            flag = ' <span class="chip warn">shared write</span>' if len(s.get("writers") or []) > 1 else ""
            body.append('<tr><td><span class="muted">%s</span> %s%s</td>%s</tr>' % (esc(s["kind"]), esc(s["name"]), flag, "".join(cells)))
        note = ("%d store(s) are written by more than one system: ownership of these is a decision for the business and architecture owners." % len(shared)) if shared else \
            "Every store has a single writer."
        return ('<h2>Data ownership</h2><p class="muted">O owner (declares or solely writes the data), W also writes, R reads. Tables, buckets, queues and topics '
                'are taken from code and Terraform. %s</p><div class="dt-scroll"><table class="matrix own-mx"><thead><tr><th>Store</th>%s</tr></thead><tbody>%s</tbody>'
                '</table></div>' % (esc(note), head, "".join(body)))

    def s_context(self):
        out = []
        ctxs = self.items("contexts")
        if ctxs:
            out.append(self.figure(self.contexts_svg(ctxs), "Bounded contexts. Arrows run from upstream (supplier) to downstream (consumer); dashed: coupled "
                                                            "through shared data.", fid="fig-contexts"))
            rows = []
            for c in ctxs:
                rows.append(([self.ref(c["id"]), self.sys_chips(c.get("systems") or [], 12), self.chips(c.get("capabilities") or [], "capabilities"),
                              self.owned_data_html(c.get("owned_data") or []), self.linkify(c.get("description") or ""),
                              self.badge(c.get("status"), True), self.cites(c.get("evidence"), 2)],
                             [self.label(c), "", "", "", "", c.get("status") or "", ""], c.get("status"),
                             " ".join([self.label(c), c.get("description") or ""] + [str(x) for x in c.get("systems") or []]), c["id"]))
            out.append("<h2>Contexts</h2>" + self.table("contexts", [("Context", "c-name"), ("Systems", ""), ("Capabilities", ""), ("Owns data", ""),
                                                                     ("Responsibility", "wide"), ("Status", ""), ("Evidence", "c-ev")], rows))
            rel_rows = []
            for c in ctxs:
                for r in c.get("relations") or []:
                    if not isinstance(r, dict):
                        continue
                    other = self.resolve("contexts", r.get("to"))
                    via = [self.ref(x) for x in (r.get("via") or []) if self.resolve("integrations", x)]
                    rel_rows.append(([self.ref(c["id"]), self.ref(other) if other else esc(r.get("to") or ""), esc(r.get("pattern") or ""),
                                      esc(r.get("direction") or ""), esc(r.get("coupling") or ""), "<br>".join(via) or esc(", ".join(map(str, r.get("via") or []))),
                                      self.linkify(r.get("notes") or "")],
                                     [self.label(c), str(r.get("to")), r.get("pattern") or "", "", "", "", ""], None,
                                     " ".join(str(x) for x in (self.label(c), r.get("to"), r.get("pattern"), r.get("notes"))), None))
            if rel_rows:
                out.append("<h2>Relationships between contexts</h2>" + self.table("ctx-rel", [("Context", ""), ("Related to", ""), ("Pattern", ""),
                                                                                              ("Direction", "nw"), ("Coupling", ""), ("Carried by", ""),
                                                                                              ("Notes", "wide")], rel_rows, status_col=False))
        else:
            out.append('<p class="muted">Bounded contexts are proposed by the context-map analysts. Until they have run, this section shows the dependency and '
                       'data-ownership views derived from code and infrastructure.</p>')
        out.append(self.dependency_matrix())
        out.append(self.ownership_matrix())
        return self.sec("context", "Context map", "".join(x for x in out if x),
                        "Business domains of the estate, who depends on whom, and who owns which data.")

    # ------------------------------------------------------------------ lifecycles & risks
    def s_lifecycles(self):
        out = []
        fnds = self.items("findings")
        sms = self.items("state_machines")
        if fnds:
            fnds = sorted(fnds, key=lambda f: ({"confirmed": 0, "likely": 1, "smell": 2}.get(str(f.get("label")).lower(), 3),
                                               IMPACT_ORDER.get(str(f.get("impact")).lower(), 9), f["id"]))
            cnt = Counter(str(f.get("label")).lower() for f in fnds)
            out.append('<div class="fl-sum">%s</div>' % " ".join("%s <b>%d</b>" % (self.finding_chip(k), cnt[k]) for k in ("confirmed", "likely", "smell") if cnt.get(k)))
            rows = []
            for f in fnds:
                lc = self.resolve("state_machines", f.get("lifecycle")) if f.get("lifecycle") else None
                rows.append(([self.ref(f["id"]), self.finding_chip(f.get("label")), esc(f.get("impact") or ""), esc((f.get("class") or "").replace("_", " ")),
                              self.ref(lc) if lc else esc(f.get("lifecycle") or ""), self.sys_ref(f.get("system")) if f.get("system") else "",
                              self.linkify(f.get("statement") or f.get("description") or ""), self.badge(f.get("status"), True), self.cites(f.get("evidence"), 2)],
                             [self.label(f), str(f.get("label")), str(IMPACT_ORDER.get(str(f.get("impact")).lower(), 9)), f.get("class") or "", "",
                              f.get("system") or "", "", f.get("status") or "", ""], f.get("status"),
                             " ".join(str(x) for x in (self.label(f), f.get("impact"), f.get("class"), f.get("statement"), f.get("description"))), f["id"]))
            out.append("<h2>Risk findings</h2>" + self.table("findings", [("Finding", "c-name"), ("Label", "nw"), ("Impact", ""), ("Kind", "tech-only"),
                                                                          ("Lifecycle", ""), ("System", ""), ("What can go wrong", "wide"), ("Status", ""),
                                                                          ("Evidence", "c-ev")], rows))
        if sms:
            out.append("<h2>Lifecycles</h2>")
            for sm in sms:
                svg = self.state_svg(sm)
                inv = "".join("<li>%s</li>" % self.linkify(x) for x in sm.get("invariants") or [])
                trs = [t for t in sm.get("transitions") or [] if isinstance(t, dict)]
                trows = "".join('<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>' % (
                    esc(t.get("from") or "start"), esc(t.get("to") or ""), self.linkify(t.get("trigger") or t.get("event") or ""),
                    self.linkify(t.get("guard") or t.get("guard_enforcement") or ""), self.cites(t.get("evidence") or t.get("writers_evidence"), 3)) for t in trs[:60])
                gaps = "".join("<li>%s</li>" % self.linkify(x) for x in (sm.get("anomalies_found") or sm.get("anomalies") or []) if isinstance(x, str))
                parts = sm.get("parts") or []
                prow = "".join("<li>%s <span class=\"muted\">%s</span> %s</li>" % (self.sys_ref(p.get("system")) if p.get("system") else "", esc(p.get("role") or ""),
                                                                                   esc(p.get("machine") or p.get("note") or "")) for p in parts if isinstance(p, dict))
                linked = [f for f in fnds if self.resolve("state_machines", f.get("lifecycle")) == sm["id"]]
                fl = "".join("<li>%s %s</li>" % (self.finding_chip(f.get("label")), self.ref(f["id"])) for f in linked)
                meta = " ".join(x for x in (('<span class="chip">%s</span>' % esc(sm["kind"])) if sm.get("kind") else "",
                                            self.sys_ref(sm.get("system")) if sm.get("system") else "") if x)
                out.append('<div class="card"><h3>%s %s %s</h3>%s%s%s%s%s%s</div>' % (
                    self.ref(sm["id"]), self.badge(sm.get("status"), True), meta,
                    self.figure(svg, "States and the changes between them found in code. The dot is creation; a double border marks a final state; "
                                     "'any state' means the code does not check the current state. Dashed: not confirmed in the provided code.") if svg else "",
                    ('<h4>What the code shows that needs a decision</h4><ul class="inv">%s</ul>' % gaps) if gaps else "",
                    ('<h4>Rules every change must keep</h4><ul class="inv">%s</ul>' % inv) if inv else "",
                    ('<details><summary>Transitions (%d)</summary><table class="mini"><thead><tr><th>From</th><th>To</th><th>Trigger</th><th>Current state checked</th>'
                     '<th>Where</th></tr></thead><tbody>%s</tbody></table></details>' % (len(trs), trows)) if trows else "",
                    ('<h4>Spans systems</h4><ul>%s</ul>' % prow) if prow else "",
                    ('<h4>Risks</h4><ul class="plain">%s</ul>' % fl) if fl else ""))
        if not out:
            out.append('<p class="empty">No lifecycles were found. The lifecycle audit phase traces status fields, flags, timestamps, retries and timers.</p>')
        return self.sec("lifecycles", "Lifecycles & risks", "".join(out),
                        "How key records move through their states, the rules that keep them consistent, and where that can break.")

    # ------------------------------------------------------------------ schedules & pipelines
    def timeline_svg(self, jobs):
        rows = []
        for j in jobs:
            times, note = schedule_times(j.get("schedule"))
            if times:
                rows.append((j, times, note))
        if not rows:
            return ""
        rows.sort(key=lambda r: (len(r[1]) > 24, r[1][0], self.label(r[0])))
        lw, cw, rh, top = 230, 720, 26, 34
        w, h = lw + cw + 30, top + rh * len(rows) + 30
        g = ['<svg class="kbd timeline" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" width="%d" height="%d" role="img" '
             'aria-label="24-hour schedule of jobs"><title>When scheduled work runs (24 hours)</title>' % (w, h, w, h)]
        for hr in range(0, 25, 3):
            x = lw + cw * hr / 24.0
            g.append('<line class="grid" x1="%.1f" y1="%d" x2="%.1f" y2="%d"/><text class="ax" x="%.1f" y="%d" text-anchor="middle">%02d:00</text>' % (
                x, top - 6, x, h - 22, x, top - 12, hr % 24 if hr < 24 else 24))
        for i, (j, times, note) in enumerate(rows):
            y = top + i * rh + rh / 2.0
            label = self.label(j)
            label = label if len(label) <= 30 else label[:29] + "…"
            g.append('<a href="#" data-ref="%s"><text class="tl-l" x="%d" y="%.1f" dominant-baseline="middle">%s</text></a>' % (esc(j["id"]), lw - 10, y, esc(label)))
            g.append('<line class="tl-row" x1="%d" y1="%.1f" x2="%d" y2="%.1f"/>' % (lw, y, lw + cw, y))
            desc = (j.get("schedule_human") or j.get("schedule") or "") + ((" (%s)" % note) if note else "")
            if len(times) > 24:
                g.append('<rect class="tl-band" x="%d" y="%.1f" width="%d" height="8" rx="4" data-tip="%s"/>' % (lw, y - 4, cw, esc("%s: %s" % (label, desc))))
            else:
                for t in times:
                    x = lw + cw * t / 1440.0
                    g.append('<circle class="tl-dot" cx="%.1f" cy="%.1f" r="5.5" data-tip="%s"/>' % (x, y, esc("%s at %02d:%02d - %s" % (label, t // 60, t % 60, desc))))
        g.append('<text class="ax" x="%d" y="%d">Times as written in the schedule expressions (time zone as configured for each scheduler).</text></svg>' % (lw, h - 6))
        return "".join(g)

    def dag_graph_svg(self):
        dg = self.ctx().get("dag_graph") or {}
        nodes_in = dg.get("nodes") or []
        if len(nodes_in) < 2 and not dg.get("edges"):
            return ""
        jobs = {}
        for j in self.items("jobs"):
            if j.get("dag_id"):
                jobs[j["dag_id"]] = j
        nodes, edges = [], []
        for n in nodes_in:
            j = jobs.get(n["dag_id"])
            sub = "not in the analysed code" if n.get("external") else (j.get("schedule_human") if j else None) or str(n.get("schedule") or "manual")
            nodes.append(D.Node("dag:" + n["dag_id"], label=n["dag_id"], sub=sub[:40], cls="n-external" if n.get("external") else "n-core", w=200, h=54,
                                ref=j["id"] if j else None, title=n["dag_id"]))
        for e in dg.get("edges") or []:
            lab = {"waits-for": "waited for by", "triggers": "triggers", "dataset": "dataset"}.get(e["kind"], e["kind"])
            edges.append({"src": "dag:" + e["from"], "dst": "dag:" + e["to"], "label": lab + ((" " + e["dataset"].rsplit("/", 2)[-2]) if e.get("dataset") and e["dataset"].count("/") > 2 else ""),
                          "dashed": e.get("external"), "title": "%s → %s (%s%s)" % (e["from"], e["to"], e["kind"], (", " + e["dataset"]) if e.get("dataset") else "")})
        return D.render_graph(nodes, edges, "Pipeline dependencies", "Airflow DAGs and how they wait for, trigger or feed each other.", kind="dag", rank_gap=130)

    def task_svg(self, j):
        tasks = [t for t in j.get("tasks") or [] if isinstance(t, dict)]
        if not tasks:
            return ""
        nodes = [D.Node("t:" + t["task_id"], label=t["task_id"], sub=str(t.get("operator") or "")[:32], cls="n-shared", w=190, h=48) for t in tasks]
        ids = {"t:" + t["task_id"] for t in tasks}
        edges = [{"src": "t:" + a, "dst": "t:" + b, "label": ""} for a, b in j.get("task_edges") or [] if "t:" + a in ids and "t:" + b in ids]
        return D.render_graph(nodes, edges, "Tasks of %s" % self.label(j), kind="tasks", rank_gap=70, node_gap=20)

    def pipelines_html(self):
        out = []
        jobs = self.items("jobs")
        tl = self.timeline_svg(jobs)
        if tl:
            out.append("<h2>When scheduled work runs</h2>" + self.figure(tl, "Each dot is a run on a typical day; a bar means it runs more often than hourly. "
                                                                             "Data- and event-triggered jobs are not on the timeline.", fid="fig-timeline"))
        triggered = [j for j in jobs if j.get("schedule_kind") in ("dataset", "manual") or (j.get("schedule") and not schedule_times(j.get("schedule"))[0])]
        if triggered:
            out.append('<p class="muted">Not time based: %s</p>' % ", ".join("%s (%s)" % (self.ref(j["id"]), esc(j.get("schedule_kind") or "triggered"))
                                                                              for j in triggered))
        dsvg = self.dag_graph_svg()
        if dsvg:
            out.append("<h2>Pipelines</h2>" + self.figure(dsvg, "DAG-to-DAG dependencies found in code: sensors, triggers and datasets. Dashed: the other DAG "
                                                                "is not in the analysed repositories.", fid="fig-dags"))
        cards = []
        for j in jobs:
            svg = self.task_svg(j)
            if svg:
                cards.append('<details class="er"><summary>%s <span class="muted">%d tasks · %s</span></summary>%s</details>' % (
                    self.ref(j["id"]), len(j.get("tasks") or []), esc(j.get("schedule_human") or j.get("schedule") or "manual"),
                    self.figure(svg, "Task order inside the DAG.")))
        if cards:
            out.append("<h3>Inside each pipeline</h3>" + "".join(cards))
        return "".join(out)

    # ------------------------------------------------------------------ cloud infrastructure
    def wiring_svg(self):
        res = self.items("resources")
        if not res:
            return ""
        by_addr = {r.get("address"): r for r in res}
        cloud = self.ctx().get("cloud") or {}
        raw = cloud.get("edges") or []
        out_by = defaultdict(list)
        for e in raw:
            out_by[e["from"]].append(e)

        def finals(addr, depth=0):
            if addr in by_addr or addr.startswith("external:") or depth > 3:
                return [addr]
            out = []
            for n in out_by.get(addr, []):
                out += finals(n["to"], depth + 1)
            return out

        nodes, edges, used = {}, [], set()

        def rnode(addr):
            if addr.startswith("external:"):
                nid = "x:" + addr
                if nid not in nodes:
                    host = re.sub(r"^[a-z]+://", "", addr[len("external:"):]).split("/")[0]
                    nodes[nid] = D.Node(nid, label=host, sub="external endpoint", cls="n-external", w=190, h=48)
                return nid
            r = by_addr.get(addr)
            if not r:
                return None
            if r["id"] not in nodes:
                compute = r.get("service") in ("lambda", "ecs", "batch", "glue", "airflow", "stepfunctions")
                nodes[r["id"]] = D.Node(r["id"], label=r.get("name") or r["key"], sub="%s %s" % (r.get("service"), r.get("kind")), w=200, h=50, ref=r["id"],
                                        cls="n-shared" if compute else "n-channel", title="%s (%s %s)" % (r.get("name"), r.get("service"), r.get("kind")))
            return r["id"]

        for e in raw:
            if e["from"] not in by_addr:
                continue
            for dst in finals(e["to"]):
                a, b = rnode(e["from"]), rnode(dst)
                if a and b and (a, b) not in used:
                    used.add((a, b))
                    edges.append({"src": a, "dst": b, "label": WIRING_LABEL.get(e["kind"], e["kind"]) + ((" " + e["detail"]) if e.get("detail") and e["kind"] == "notifies" else ""),
                                  "dashed": e["kind"] == "dead-letter"})
        # code -> resource (who sends / writes) and compute -> system (whose code runs)
        for i in self.items("integrations"):
            addr = i.get("resource")
            if not addr or addr not in by_addr:
                continue
            a = self.resolve("systems", i.get("from"))
            b = rnode(addr)
            if a and b and (a, b) not in used:
                used.add((a, b))
                if a not in nodes:
                    nodes[a] = self.sys_node(self.get(a), w=180, h=52)
                edges.append({"src": a, "dst": b, "label": {"message": "publishes", "file": "writes", "invoke": "invokes"}.get(i.get("kind"), "uses")})
        for r in res:
            if r.get("system") and r["id"] in nodes:
                s = self.resolve("systems", r["system"])
                if s and (r["id"], s) not in used:
                    used.add((r["id"], s))
                    if s not in nodes:
                        nodes[s] = self.sys_node(self.get(s), w=180, h=52)
                    edges.append({"src": r["id"], "dst": s, "label": "runs code of", "dashed": r.get("map_confidence") != "high"})
        if not edges:
            return ""
        return D.render_graph(list(nodes.values()), edges, "Event wiring", "Cloud resources, how they are wired, and whose code runs on them.", kind="cloud",
                              rank_gap=130)

    def s_cloud(self):
        res = self.items("resources")
        if not res:
            return self.sec("cloud", "Cloud infrastructure", '<p class="empty">No infrastructure-as-code (Terraform) was found in the analysed repositories.</p>',
                            "Managed cloud resources and how they are wired together.")
        out = []
        svg = self.wiring_svg()
        if svg:
            out.append(self.figure(svg, "Grey boxes are cloud resources (rounded: queues, topics, buckets, tables; square: compute). Coloured boxes are systems. "
                                        "Dashed 'runs code of': mapping inferred from names.", self.legend([("n-core", "core system"), ("n-adjacent", "adjacent system"),
                                                                                                          ("n-channel", "data / messaging resource"),
                                                                                                          ("n-shared", "compute resource"),
                                                                                                          ("n-external", "external endpoint")]), fid="fig-cloud"))
        rows = []
        for r in sorted(res, key=lambda x: (x.get("service") or "", x.get("name") or "")):
            wires = "; ".join("%s %s" % (WIRING_LABEL.get(w["kind"], w["kind"]) if w["direction"] == "out" else "from %s via %s" % (w["other"], w["kind"]),
                                         w["other"] if w["direction"] == "out" else "") for w in (r.get("wiring") or [])[:6])
            runs = self.sys_ref(r["system"]) + ('<span class="muted"> (%s)</span>' % esc(r.get("map_confidence") or "")) if r.get("system") else ""
            rows.append(([self.ref(r["id"]), esc(r.get("service") or ""), esc(r.get("kind") or ""), runs, esc(wires.strip()),
                          esc(", ".join(b["name"] for b in r.get("env_bindings") or [])), self.cites(r.get("evidence"), 1)],
                         [self.label(r), r.get("service") or "", r.get("kind") or "", r.get("system") or "", "", "", ""], r.get("status"),
                         " ".join(str(x) for x in (r.get("name"), r.get("service"), r.get("kind"), r.get("system"), r.get("address"))), r["id"]))
        out.append("<h2>Resources</h2>" + self.table("resources", [("Resource", ""), ("Service", ""), ("Kind", ""), ("Runs code of", ""),
                                                                   ("Wiring", "wide"), ("Environment variables", "tech-only"), ("Defined in", "c-ev")],
                                                     rows, status_col=False))
        roots = (self.ctx().get("cloud") or {}).get("roots") or []
        if roots:
            out.append('<p class="muted">Values were resolved with: %s. Names that depend on variables without a value are shown with the <code>${...}</code> '
                       'placeholder.</p>' % "; ".join("%s/%s using %s%s" % (esc(r["repo"]), esc(r["dir"]), esc(r.get("tfvars") or "variable defaults"),
                                                                       (" (other variable files: %s)" % esc(", ".join(v for v in r.get("tfvars_variants") or []
                                                                                                                       if v != r.get("tfvars"))))
                                                                       if len(r.get("tfvars_variants") or []) > 1 else "") for r in roots))
        return self.sec("cloud", "Cloud infrastructure", "".join(out),
                        "Managed cloud resources defined as code, how events flow between them, and which application code runs where.")

    # ------------------------------------------------------------------ engineering guide
    def module_svg(self, name, ri):
        me = ri.get("module_edges") or []
        if not me:
            return ""
        mods = {m["name"]: m["files"] for m in ri.get("modules") or []}
        cyc = {x for c in ri.get("module_cycles") or [] for x in c}
        names = sorted({e["from"] for e in me} | {e["to"] for e in me})
        nodes = [D.Node("m:%s:%s" % (name, m), label=m, sub="%d files%s" % (mods.get(m, 0), " · in a cycle" if m in cyc else ""),
                        cls="n-external" if m in cyc else "n-shared", w=170, h=46) for m in names]
        edges = [{"src": "m:%s:%s" % (name, e["from"]), "dst": "m:%s:%s" % (name, e["to"]), "label": str(e["imports"])} for e in me[:80]]
        return D.render_graph(nodes, edges, "Module dependencies of %s" % name, kind="mod", rank_gap=90, node_gap=20)

    def s_engineering(self):
        eng = self.ctx().get("engineering") or {}
        out = []
        hs = eng.get("hotspots") or []
        if hs:
            rows = []
            for h in hs[:30]:
                sig = ", ".join("%s ×%s" % (k, v) for k, v in sorted((h.get("signals") or {}).items()))
                rows.append(([self.sys_ref(h["repo"]), '<code>%s</code>' % esc(h["path"]), "%.0f" % h["score"], str(h.get("commits") or 0), str(h.get("facts") or 0),
                              esc(sig), "Yes" if h.get("has_test") else '<span class="chip warn">no</span>'],
                             [h["repo"], h["path"], "%012.2f" % h["score"], "%06d" % (h.get("commits") or 0), "%06d" % (h.get("facts") or 0), sig,
                              "1" if h.get("has_test") else "0"], None, "%s %s %s" % (h["repo"], h["path"], sig), None))
            out.append("<h2>Hotspots</h2><p class=\"muted\">Files where change frequency (last %s days), functional weight (facts found) and state handling meet. "
                       "Changes here carry the most risk; read them first and test them hardest.</p>" % esc(eng.get("window_days") or 365)
                       + self.table("hotspots", [("System", ""), ("File", "wide"), ("Score", "num"), ("Changes", "num"), ("Facts", "num"),
                                                 ("State signals", ""), ("Has a test", "")], rows, status_col=False))
        cards = []
        for s in self.items("systems"):
            ri = (eng.get("repos") or {}).get(s.get("repo") or s.get("key"))
            guide = [("conventions", "Conventions"), ("change_guide", "How to change it"), ("testing", "Tests"), ("operations", "Operations")]
            has_guide = any(s.get(k) for k, _ in guide)
            if not ri and not has_guide:
                continue
            parts = []
            if ri:
                sh = "".join("<li><code>%s</code> <span class=\"muted\">%s</span></li>" % (esc(x["path"]), esc(x["why"])) for x in ri.get("start_here") or [])
                if sh:
                    parts.append("<h4>Start reading here</h4><ol>%s</ol>" % sh)
                tests = "%s test files for %s source files; %s%% of source files have a test named after them%s." % (
                    ri.get("test_files"), ri.get("source_files"), int(100 * (ri.get("named_test_ratio") or 0)),
                    (" (frameworks: %s)" % ", ".join(ri.get("test_frameworks"))) if ri.get("test_frameworks") else "")
                parts.append("<h4>Test landscape</h4><p>%s</p>" % esc(tests))
                if ri.get("untested_important"):
                    parts.append('<p class="muted">Important files without a named test: %s</p>' % ", ".join("<code>%s</code>" % esc(x) for x in ri["untested_important"]))
                if ri.get("module_cycles"):
                    parts.append('<p><span class="chip warn">dependency cycle</span> %s</p>' % esc("; ".join(" ↔ ".join(c) for c in ri["module_cycles"])))
                msvg = self.module_svg(s.get("repo") or s["key"], ri)
                if msvg:
                    parts.append(self.figure(msvg, "Imports between modules (number of import statements). Highlighted: modules in a dependency cycle."))
                if ri.get("co_change"):
                    parts.append("<h4>Files that change together</h4><ul>%s</ul>" % "".join(
                        "<li><code>%s</code> + <code>%s</code> <span class=\"muted\">%d times</span></li>" % (esc(c["a"]), esc(c["b"]), c["together"])
                        for c in ri["co_change"][:8]))
            for k, lab in guide:
                if s.get(k):
                    parts.append("<h4>%s</h4>%s" % (esc(lab), self.value_html(s[k])))
            cards.append('<details class="er"%s><summary>%s <span class="muted">%s</span></summary><div class="card">%s</div></details>' % (
                " open" if has_guide and len(cards) < 2 else "", self.ref(s["id"]), esc(s.get("kind") or ""), "".join(parts)))
        if cards:
            out.append("<h2>Per system</h2>" + "".join(cards))
        decs = self.items("decisions")
        if decs:
            rows = []
            for d in decs:
                rows.append(([self.ref(d["id"]), self.sys_chips(d.get("systems") or ([d["system"]] if d.get("system") else []), 6), self.linkify(d.get("decision") or ""),
                              self.linkify(d.get("consequences") or ""), self.badge(d.get("status"), True), self.cites(d.get("evidence"), 2)],
                             [self.label(d), "", "", "", d.get("status") or "", ""], d.get("status"),
                             " ".join(str(x) for x in (self.label(d), d.get("decision"), d.get("consequences"))), d["id"]))
            out.append("<h2>Decisions a change could break</h2><p class=\"muted\">Architecture decisions inferred from the code (not from meeting notes). "
                       "Treat them as constraints until an owner says otherwise.</p>" + self.table(
                           "decisions", [("Decision", ""), ("Systems", ""), ("What was decided", "wide"), ("Consequences", "wide"), ("Status", ""),
                                         ("Evidence", "c-ev")], rows))
        if not out:
            out.append('<p class="empty">Run <code>kbtool insights</code> and the context phase to fill this section.</p>')
        return self.sec("engineering", "Engineering guide", "".join(out),
                        "Where change risk concentrates, how each system is built and tested, and the decisions a change must respect.")
