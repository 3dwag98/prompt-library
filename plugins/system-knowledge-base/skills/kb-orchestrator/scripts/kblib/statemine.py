"""Implicit state machines mined from code (deterministic, read-only).

Most systems never declare a state machine: a `status` column or field is
assigned in many places, guarded by `if` checks, filtered in SQL. This pass
reconstructs the machine from those signals:

  states       enum values, values assigned, values compared, column defaults
  transitions  every assignment of a value (to), with the from-state taken from
               the guard in the same function (`if x.status == A` /
               `if x.status != A: raise` / `x.status in (A, B)`) or from the SQL
               WHERE clause (`UPDATE t SET status='B' WHERE status='A'`)
  initial      values set on insert/create, column defaults
  terminal     states with no outgoing transition
  anomalies    states declared but never set, values set but never declared,
               transitions whose from-state is unknown (no guard: can fire from any state),
               several systems writing the same status (distributed lifecycle)

Output: <workspace>/insights/state_machines.json (merged into the knowledge
base as state_machines of kind "implicit" or "explicit"; analysts confirm).
"""

import re
from collections import defaultdict

from .codemap import CodeMap
from .common import now_iso, write_json
from .datamodel import snake, table_key, _plural_variants

CREATE_FN = re.compile(r"(?i)(^|\.)(create|new|place|submit|open|register|init|__init__|constructor|insert|add|start|request)\w*$")


def _norm(v):
    if v is None:
        return None
    v = str(v).strip().strip("'\"")
    v = v.split(".")[-1]
    return v if re.match(r"^[A-Za-z][\w\-]*$", v) else None


def _guards(lines, start, stop, field, owner):
    """Guards on the current state between start and stop (1-based, inclusive).

    Returns (allowed, excluded): `if s == A: <change>` and `if s != A: raise` allow A;
    `if s == A: raise` and `if s in (A, B): return` exclude A and B (any other state may change)."""
    allowed, excluded = [], []
    f = re.escape(field)
    fc = re.escape(field[:1].upper() + field[1:])
    own = (re.escape(owner) + r"\s*\.\s*") if owner else r"(?:\w+\s*\.\s*)?"
    acc = r"(?:%s(?:%s\b|get%s\s*\(\s*\))|\b%s\b)" % (own, f, fc, f)
    val = r"(?:\w+\.)?['\"]?([A-Za-z][\w\-]*)['\"]?"
    pos = re.compile(acc + r"\s*(?:==|===|\bis\b(?!\s+not)|\.equals\s*\()\s*" + val)
    eq_rev = re.compile(r"(?:\w+\.)([A-Z][A-Z0-9_]*)\s*(?:==|===|\.equals\s*\()\s*" + acc)
    neg = re.compile(acc + r"\s*(?:!=|!==|\bis not\b)\s*" + val)
    inn = re.compile(acc + r"\s+(not\s+)?in\s*[\(\[\{]([^)\]\}]*)[\)\]\}]")
    inc = re.compile(r"(!?)\s*[\[\(]([^\]\)\[\(]*)[\]\)]\s*\.\s*(?:includes|contains)\s*\(\s*" + acc)
    cond = re.compile(r"\bif\b|\?|&&|\|\||\band\b|\bor\b|when|case|filter|where|unless")
    for i in range(max(1, start), min(len(lines), stop) + 1):
        ln = lines[i - 1]
        if not (cond.search(ln) or ln.strip().startswith(("if", "elif", "else if", "while", "assert", "require", "unless"))):
            continue
        body = ln.split(":", 1)[-1] if ln.strip().startswith(("if", "elif")) else ln
        follow = []
        for nx in lines[i:i + 3]:
            if re.search(r"\b(set%s\s*\(|%s\s*=[^=])" % (fc, f), nx):
                break
            follow.append(nx)
        exits = bool(re.search(r"\b(raise|throw|return|abort|continue|reject)\b", body + " " + " ".join(follow)))
        exits = exits or ln.strip().startswith(("assert", "require"))  # assert s == A: only A passes

        def negated(m):
            return bool(re.search(r"\bnot\b|!\s*\(|\bunless\b", ln[:m.start()]))

        for rx in (pos, eq_rev):
            for m in rx.finditer(ln):
                v, ng = m.group(1), negated(m)
                if ln.strip().startswith(("assert", "require")):
                    (excluded if ng else allowed).append(v)
                elif exits:
                    (allowed if ng else excluded).append(v)
                else:
                    (excluded if ng else allowed).append(v)
        for m in neg.finditer(ln):
            v = m.group(1)
            if ln.strip().startswith(("assert", "require")):
                excluded.append(v)
            else:
                (allowed if exits else excluded).append(v)
        for m in inn.finditer(ln):
            vals = [x for x in (_norm(y) for y in m.group(2).split(",")) if x]
            ng = bool(m.group(1)) != negated(m)
            if ln.strip().startswith(("assert", "require")):
                (excluded if ng else allowed).extend(vals)
            elif exits:
                (allowed if ng else excluded).extend(vals)
            else:
                (excluded if ng else allowed).extend(vals)
        for m in inc.finditer(ln):
            vals = [x for x in (_norm(y) for y in m.group(2).split(",")) if x]
            ng = bool(m.group(1))
            if exits:
                (allowed if ng else excluded).extend(vals)
            else:
                (excluded if ng else allowed).extend(vals)
    allowed = [v for v in allowed if v]
    excluded = [v for v in excluded if v and v not in allowed]
    return allowed, excluded


def mine_state_machines(ws, facts, data_model=None, codemap=None):
    cm = codemap or CodeMap(ws)
    dm = data_model or {"tables": []}
    enums = {}
    enum_ev = {}
    for f in facts:
        if f["category"] == "status_enum":
            enums[f["data"]["name"]] = f["data"].get("values") or []
            enum_ev[f["data"]["name"]] = f
    # entity / table resolution
    entity_tables = {}
    table_enum = {}
    for t in dm.get("tables", []):
        for e in t.get("entities", []):
            if e.get("name"):
                entity_tables[e["name"].lower()] = t["key"]
        for c in t.get("columns", []):
            if isinstance(c.get("enum"), str):
                table_enum[(t["key"], c["name"].lower())] = c["enum"]
    defaults = {}
    for t in dm.get("tables", []):
        for c in t.get("columns", []):
            if c.get("default"):
                defaults[(t["key"], c["name"].lower())] = _norm(c["default"])

    table_keys = {t["key"] for t in dm.get("tables", [])}

    def subject_of(d):
        if d.get("table"):
            k = table_key(d["table"])
            if k not in table_keys and d["table"].split(".")[-1].lower() in entity_tables:
                return entity_tables[d["table"].split(".")[-1].lower()]
            return k
        own = (d.get("owner") or "").lower()
        if own:
            if own in entity_tables:
                return entity_tables[own]
            for v in _plural_variants(d["owner"]):
                if v in {t["key"] for t in dm.get("tables", [])}:
                    return v
        if d.get("enum"):
            base = re.sub(r"(Status|State|Stage|Phase)$", "", d["enum"])
            if base.lower() in entity_tables:
                return entity_tables[base.lower()]
            return snake(base) or snake(d["enum"])
        return own or None

    machines = {}
    # state filters in queries, keyed by the function that runs them: (repo, function name, column) -> values
    query_filters = {}
    for f in facts:
        if f["category"] == "data_access" and f["data"].get("where_values"):
            fn = cm.enclosing(f["repo"], f["path"], f["line"])
            names = {f["data"].get("method")}
            if fn and fn.get("kind") in ("function", "method"):
                names.add(fn["name"])
            else:  # annotation above an interface method: @Query("...") List<Order> findStale(...)
                nxt = (cm.lines(f["repo"], f["path"]) or [])[f["line"]:f["line"] + 3]
                mm = re.search(r"\b(\w+)\s*\(", " ".join(nxt))
                if mm:
                    names.add(mm.group(1))
            for col, vals in f["data"]["where_values"].items():
                for n in names:
                    if n:
                        query_filters.setdefault((f["repo"], n, col.lower()), set()).update(_norm(v) for v in vals if _norm(v))

    def machine(subject, field, system):
        k = (subject, field.lower())
        if k not in machines:
            machines[k] = {"subject": subject, "field": field, "systems": set(), "states": [], "initial": set(), "transitions": {},
                           "enum": None, "evidence": [], "writers": set(), "compared": set()}
        m = machines[k]
        m["systems"].add(system)
        return m

    def add_state(m, s):
        if s and s not in m["states"]:
            m["states"].append(s)

    for f in facts:
        if f["category"] != "status_transition":
            continue
        d = f["data"]
        to = _norm(d.get("value"))
        field = (d.get("target") or "status").lower()
        subj = subject_of(d)
        if not to or not subj:
            continue
        m = machine(subj, field, f["repo"])
        m["writers"].add(f["repo"])
        enum = d.get("enum") or table_enum.get((subj, field))
        if enum and enum in enums:
            m["enum"] = enum
        add_state(m, to)
        fn = cm.enclosing(f["repo"], f["path"], f["line"])
        fname = (fn or {}).get("qual") or d.get("method") or "?"
        froms = [_norm(x) for x in (d.get("from") or [])]
        how = "sql-where" if froms else None
        excl = []
        if not froms:
            lines = cm.lines(f["repo"], f["path"]) or []
            lo = (fn or {}).get("line") or max(1, f["line"] - 30)
            froms, excl = _guards(lines, lo, f["line"] - 1, field, d.get("owner"))
            how = "code-guard" if froms else None
        if not froms and not excl and fn:
            # the rows were selected by a query that filters on the state: findStale() -> WHERE status = 'NEW'
            for callee in cm.calls_of(f["repo"], f["path"], fn["qual"]):
                vals = query_filters.get((f["repo"], callee, field))
                if vals:
                    froms, how = list(vals), "query-filter"
                    break
        froms = [x for x in froms if x and x != to] or ["*"]
        if froms == ["*"] and (CREATE_FN.search(fname) or d.get("via") in ("create", "insert") or str(d.get("via", "")).endswith("insert")):
            m["initial"].add(to)
            froms = ["(new)"]
        for fr in froms:
            if fr not in ("*", "(new)"):
                add_state(m, fr)
                m["compared"].add(fr)
            key = (fr, to)
            tr = m["transitions"].setdefault(key, {"from": fr, "to": to, "triggers": [], "systems": set(), "evidence": [], "except": set(),
                                                   "how": how or ("create" if fr == "(new)" else ("code-guard-except" if excl else "no-guard"))})
            if fr == "*" and excl:
                tr["except"] |= set(_norm(x) for x in excl)
            if fname not in tr["triggers"]:
                tr["triggers"].append(fname)
            tr["systems"].add(f["repo"])
            if len(tr["evidence"]) < 4:
                tr["evidence"].append({"type": "code", "repo": f["repo"], "path": f["path"], "lines": [f["line"], f.get("end_line") or f["line"]],
                                       "note": "%s sets %s=%s%s" % (fname, field, to, "" if fr in ("*", "(new)") else " when %s" % fr)})
        if len(m["evidence"]) < 6:
            m["evidence"].append({"type": "code", "repo": f["repo"], "path": f["path"], "lines": [f["line"], f["line"]], "note": "status assignment"})

    # enums that belong to a machine add their declared states; standalone enums with no writes stay explicit-only
    for (subj, field), m in machines.items():
        if not m["enum"]:
            cand = [e for e in enums if re.sub(r"(Status|State|Stage|Phase)$", "", e).lower() in (subj.rstrip("s"), subj, subj.replace("_", ""))]
            if cand:
                m["enum"] = cand[0]
        if m["enum"]:
            for s in enums[m["enum"]]:
                add_state(m, s)
            ef = enum_ev.get(m["enum"])
            if ef:
                m["evidence"].insert(0, {"type": "code", "repo": ef["repo"], "path": ef["path"], "lines": [ef["line"], ef.get("end_line") or ef["line"]],
                                         "note": "states declared in %s" % m["enum"]})
        dflt = defaults.get((subj, field))
        if dflt:
            m["initial"].add(dflt)
            add_state(m, dflt)

    # "allowed from any state except X": expand to the known states so the diagram shows real arrows
    for m in machines.values():
        for key, tr in list(m["transitions"].items()):
            if tr["from"] != "*" or not tr["except"]:
                continue
            cands = [x for x in m["states"] if x not in tr["except"] and x != tr["to"]]
            if not cands or len(cands) > 10:
                continue
            del m["transitions"][key]
            for fr in cands:
                nt = m["transitions"].setdefault((fr, tr["to"]), {"from": fr, "to": tr["to"], "triggers": [], "systems": set(), "evidence": [],
                                                                    "except": set(), "how": "code-guard-except", "blocked": sorted(tr["except"])})
                nt["triggers"] += [x for x in tr["triggers"] if x not in nt["triggers"]]
                nt["systems"] |= tr["systems"]
                nt["evidence"] += [e for e in tr["evidence"] if e not in nt["evidence"]][:4]
                nt.setdefault("blocked", sorted(tr["except"]))

    out = []
    for (subj, field), m in sorted(machines.items()):
        trans = list(m["transitions"].values())
        outgoing = {t["from"] for t in trans if t["from"] not in ("*", "(new)")}
        incoming = {t["to"] for t in trans}
        wildcard = any(t["from"] == "*" for t in trans)
        declared = set(enums.get(m["enum"], [])) if m["enum"] else set()
        terminal = [s for s in m["states"] if s not in outgoing and s in incoming and not wildcard] or \
                   [s for s in m["states"] if s not in outgoing and s in incoming]
        anomalies = []
        if declared:
            never = [s for s in m["states"] if s in declared and s not in incoming and s not in m["initial"]]
            if never:
                anomalies.append("declared but never set in the analysed code: %s" % ", ".join(never))
            undeclared = sorted(incoming - declared - {"*"})
            if undeclared:
                anomalies.append("set in code but not declared in %s: %s" % (m["enum"], ", ".join(undeclared)))
        nog = [t for t in trans if t["from"] == "*" and not t.get("except")]
        if nog:
            anomalies.append("%d transition(s) have no guard on the current state, so they can fire from any state: %s" % (
                len(nog), ", ".join("-> %s (%s)" % (t["to"], ", ".join(t["triggers"][:2])) for t in nog[:4])))
        if len(m["writers"]) > 1:
            anomalies.append("written by several systems (%s): a distributed lifecycle - check ownership and ordering" % ", ".join(sorted(m["writers"])))
        name = "%s %s" % (subj.replace("_", " "), field)
        out.append({
            "key": "%s %s.%s" % (sorted(m["systems"])[0], subj, field), "name": name[:1].upper() + name[1:], "kind": "implicit" if not m["enum"] else "explicit",
            "entity": subj, "field": field, "enum": m["enum"], "enum_system": enum_ev[m["enum"]]["repo"] if m["enum"] in enum_ev else None,
            "systems": sorted(m["systems"]), "system": sorted(m["systems"])[0],
            "states": [{"name": s, "initial": s in m["initial"], "terminal": s in terminal} for s in m["states"]],
            "transitions": [{"from": t["from"], "to": t["to"], "trigger": ", ".join(t["triggers"][:3]), "writers": sorted(t["systems"]),
                             "guard_enforcement": {"code-guard": "checked in code", "sql-where": "checked in SQL (atomic)", "no-guard": "not checked",
                                                   "create": "on creation", "query-filter": "rows selected by a query filtering on the state",
                                                   "code-guard-except": "checked in code: blocked only from %s" % ", ".join(t.get("blocked") or sorted(t.get("except") or [])),
                                                   }.get(t["how"], t["how"]),
                             "evidence": t["evidence"], "status": "CONFIRMED" if t["how"] in ("code-guard", "sql-where", "create", "code-guard-except") else "INFERRED"}
                            for t in sorted(trans, key=lambda t: (t["from"] in ("*",), t["from"], t["to"]))],
            "writers": sorted(m["writers"]), "anomalies": anomalies, "evidence": m["evidence"],
            "status": "CONFIRMED" if trans else "INFERRED",
            "reasoning": "Reconstructed from status assignments, guards and SQL in the analysis branch; transitions without a guard are listed as from '*'.",
        })
    write_json(ws.p("insights", "state_machines.json"), {"generated_at": now_iso(), "machines": out}, indent=1)
    return out
