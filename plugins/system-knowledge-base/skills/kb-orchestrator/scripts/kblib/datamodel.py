"""Data dictionary: every table and column, where it is defined, and which code reads, writes or filters it.

Sources (all from the scan of the analysis branch):
  * DDL and migrations (CREATE TABLE, ALTER TABLE ADD COLUMN, Liquibase, Alembic)
  * ORM models (JPA/Hibernate, Django, SQLAlchemy, TypeORM, Mongoose, Sequelize, EF, GORM, ...)
  * SQL in code (columns selected, inserted, updated, filtered, with literal values)
  * repository and ORM query methods (Spring Data derived queries, Django filters)
  * status assignments on entities

Output: <workspace>/insights/data_model.json
  tables[]: key, name, schema, systems, entities, orm, columns[], references, readers, writers, shared_write, evidence
  columns[]: name, type, key, required, default, fk, enum, enum_values, values_seen, field, defined_in,
             read_by[], written_by[], filtered_by[]  (each: system, path, line, function, op, via)
Every column says where its definition was found; columns seen only in queries are marked "seen_in_code_only".
"""

import re
from collections import defaultdict

from .codemap import CodeMap
from .common import now_iso, write_json
from .scanner import load_facts

MAX_USES = 25


def snake(name):
    s = re.sub(r"(?<=[a-z0-9])([A-Z])", r"_\1", name or "")
    return re.sub(r"__+", "_", s).lower()


def table_key(name):
    n = (name or "").strip().strip("\"[]`").lower()
    return n.split(".")[-1]


def _plural_variants(name):
    n = name.lower()
    out = {n, snake(name)}
    for v in list(out):
        out |= {v + "s", v + "es", v[:-1] + "ies" if v.endswith("y") else v + "s"}
    return out


def _ev(f):
    return {"type": "code", "repo": f["repo"], "path": f["path"], "lines": [f["line"], f.get("end_line") or f["line"]], "note": f["category"]}


def build_data_model(ws, facts=None, codemap=None):
    facts = facts if facts is not None else load_facts(ws)
    cm = codemap or CodeMap(ws)
    tables = {}
    entity_to_table = {}
    enums = {}
    for f in facts:
        if f["category"] == "status_enum":
            enums.setdefault(f["data"]["name"], f["data"].get("values") or [])

    def table(name, display=None):
        k = table_key(name)
        if k not in tables:
            schema = name.split(".")[0] if "." in (name or "") else None
            tables[k] = {"key": k, "name": display or (name or "").split(".")[-1], "schema": schema, "systems": set(), "entities": [],
                         "orm": set(), "columns": {}, "references": [], "readers": set(), "writers": set(), "evidence": [], "inferred_name": False}
        return tables[k]

    def column(t, name):
        k = name.lower()
        if k not in t["columns"] and t["columns"]:
            # code names the mapped field (createdAt); the dictionary is keyed by column (created_at)
            alt = next((ck for ck, c in t["columns"].items() if (c.get("field") or "").lower() == k), None) or (
                snake(name).lower() if snake(name).lower() in t["columns"] else None)
            if alt:
                return t["columns"][alt]
        if k not in t["columns"]:
            t["columns"][k] = {"name": name, "defined_in": [], "read_by": [], "written_by": [], "filtered_by": [], "values_seen": set()}
        return t["columns"][k]

    # 1. definitions
    for f in facts:
        cat, d = f["category"], f["data"]
        if cat not in ("data_table", "data_entity"):
            continue
        tname = d.get("table")
        inferred = False
        if not tname and cat == "data_entity" and d.get("name"):
            tname, inferred = snake(d["name"]), True
        if not tname:
            continue
        t = table(tname)
        t["systems"].add(f["repo"])
        t["evidence"].append(_ev(f))
        if cat == "data_entity":
            t["entities"].append({"name": d.get("name"), "system": f["repo"], "orm": d.get("orm"), "path": f["path"], "line": f["line"]})
            if d.get("orm"):
                t["orm"].add(d["orm"])
            if d.get("name"):
                entity_to_table[d["name"].lower()] = t["key"]
            if inferred and not t["evidence"][:-1]:
                t["inferred_name"] = True
        else:
            t["orm"].add("DDL" if not d.get("source") else d["source"])
            t["inferred_name"] = False
        for ref in d.get("references") or []:
            if ref not in t["references"]:
                t["references"].append(ref)
        for fld in d.get("fields") or d.get("columns") or []:
            if not isinstance(fld, dict) or not fld.get("name"):
                continue
            rel = fld.get("relation")
            if rel in ("OneToMany", "ManyToMany", "relationship", "ManyToManyField", "has_many"):
                t["references"].append({"field": fld["name"], "relation": rel, "table": fld.get("target")})
                continue
            cname = fld.get("column") or (fld["name"] if cat == "data_table" else snake(fld["name"]))
            if rel in ("ManyToOne", "OneToOne", "ForeignKey", "OneToOneField") and not fld.get("column") and not cname.endswith("_id"):
                cname += "_id"
            c = column(t, cname)
            if cat == "data_entity":
                c["field"] = fld["name"]
            for k in ("type", "key", "required", "length", "default", "check"):
                if fld.get(k) not in (None, "") and not c.get(k):
                    c[k] = fld[k]
            if rel in ("ManyToOne", "OneToOne", "ForeignKey", "OneToOneField", "FK") and fld.get("target"):
                c["fk"] = fld["target"]
            if fld.get("enum") or (fld.get("type") in enums):
                c["enum"] = fld.get("type") if fld.get("type") in enums else True
            if fld.get("choices") and fld["choices"] in enums:
                c["enum"] = fld["choices"]
            if isinstance(c.get("enum"), str):
                c["enum_values"] = enums.get(c["enum"])
            c["defined_in"].append(_ev(f))

    def resolve(d):
        if d.get("table"):
            k = table_key(d["table"])
            # JPQL / HQL / ORM queries name the entity class, not the table
            if k not in tables and d["table"].split(".")[-1].lower() in entity_to_table:
                return entity_to_table[d["table"].split(".")[-1].lower()]
            return k
        ent = (d.get("entity") or "").lower()
        if ent and ent in entity_to_table:
            return entity_to_table[ent]
        if ent:
            for v in _plural_variants(d["entity"]):
                if v in tables:
                    return v
        return None

    def use(f, op, via):
        return {"system": f["repo"], "path": f["path"], "line": f["line"], "function": cm.function_at(f["repo"], f["path"], f["line"]) or f["data"].get("method"),
                "op": op, "via": via}

    def add_use(lst, u):
        if len(lst) < MAX_USES and not any(x["path"] == u["path"] and x["line"] == u["line"] and x["op"] == u["op"] for x in lst):
            lst.append(u)

    unmapped = []
    # 2. usage
    for f in facts:
        cat, d = f["category"], f["data"]
        if cat == "data_access":
            k = resolve(d)
            if not k:
                unmapped.append({"repo": f["repo"], "path": f["path"], "line": f["line"], "entity": d.get("entity"), "table": d.get("table")})
                continue
            t = table(k) if k not in tables else tables[k]
            op = d.get("op") or "read"
            u = use(f, op, d.get("via"))
            (t["writers"] if op in ("insert", "update", "delete", "merge", "seed") else t["readers"]).add(f["repo"])
            for c in d.get("columns") or []:
                col = column(t, c)
                add_use(col["written_by"] if op in ("insert", "update", "merge", "seed") else col["read_by"], u)
            for c in d.get("where") or []:
                add_use(column(t, c)["filtered_by"], u)
            for c, v in (d.get("set_values") or {}).items():
                column(t, c)["values_seen"].add(str(v))
            for c, vs in (d.get("where_values") or {}).items():
                for v in vs:
                    column(t, c)["values_seen"].add(str(v))
            if not d.get("columns") and not d.get("where"):
                t.setdefault("table_level_uses", [])
                add_use(t["table_level_uses"], u)
        elif cat == "status_transition":
            k = None
            if d.get("table"):
                k = table_key(d["table"])
            elif d.get("owner"):
                k = entity_to_table.get(d["owner"].lower()) or next((v for v in _plural_variants(d["owner"]) if v in tables), None)
            if not k or k not in tables:
                continue
            t = tables[k]
            col = column(t, d.get("target") or "status")
            if d.get("via", "").startswith("sql"):
                continue  # already counted through data_access
            add_use(col["written_by"], use(f, "update", "assignment"))
            t["writers"].add(f["repo"])
            if d.get("value"):
                col["values_seen"].add(str(d["value"]))

    out = []
    for k, t in sorted(tables.items()):
        cols = []
        for c in t["columns"].values():
            c = dict(c)
            c["values_seen"] = sorted(c["values_seen"])[:30]
            if not c["defined_in"]:
                c["seen_in_code_only"] = True
            cols.append(c)
        key_rank = {"PK": 0}
        cols.sort(key=lambda c: (key_rank.get(c.get("key"), 1), 0 if c.get("defined_in") else 1, c["name"]))
        rec = dict(t)
        rec.update({"systems": sorted(t["systems"]), "orm": sorted(t["orm"]), "readers": sorted(t["readers"]), "writers": sorted(t["writers"]),
                    "columns": cols, "evidence": t["evidence"][:8]})
        rec["owners"] = sorted(t["systems"] | t["writers"]) if t["systems"] else sorted(t["writers"])
        rec["shared_write"] = len(t["writers"]) > 1
        if not t["evidence"]:
            rec["defined"] = False
        out.append(rec)
    data = {"generated_at": now_iso(), "tables": out, "unmapped_access": unmapped[:300],
            "stats": {"tables": len(out), "columns": sum(len(t["columns"]) for t in out),
                      "columns_with_usage": sum(1 for t in out for c in t["columns"] if c["read_by"] or c["written_by"] or c["filtered_by"])}}
    write_json(ws.p("insights", "data_model.json"), data, indent=1)
    return data
