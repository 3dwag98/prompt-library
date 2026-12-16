"""Symbol extraction: definitions (with signature, span, docstring), identifier references, calls,
and annotated markers, for one source file.

Python is parsed with the standard syntax tree (exact). Other languages use per-language patterns
plus brace or indentation matching for spans (good enough for navigation, flagged as heuristic)."""

import ast
import re

IDENT = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\b")
CALL = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\(")
MARKER = re.compile(r"(?:#|//|/\*|\*|--|<!--)\s*(TODO|FIXME|HACK|XXX|BUG|NOTE|INVARIANT|CONTRACT|SECURITY|DEPRECATED|WARNING|SAFETY|PERF)\b[:\s-]*(.{0,160})")
KEYWORDS = {
    "if", "for", "while", "switch", "catch", "return", "function", "new", "else", "elif", "try", "with", "await", "typeof", "sizeof", "super",
    "this", "self", "print", "assert", "lambda", "yield", "throw", "throws", "case", "do", "in", "not", "and", "or", "is", "import", "from",
    "class", "def", "async", "fn", "func", "match", "when", "using", "lock", "foreach", "synchronized", "require", "include", "echo", "list",
    "isset", "empty", "unset", "array", "defined", "until", "unless", "loop", "select", "where", "values", "exists", "begin", "end", "then",
}
# names a declaration pattern can never introduce (control flow); words such as list, values,
# select or match are ordinary method names in most languages and stay
DEF_STOP = {"if", "for", "while", "switch", "catch", "return", "function", "new", "else", "elif", "try", "with", "await", "typeof", "sizeof",
            "super", "this", "self", "throw", "throws", "case", "do", "in", "not", "and", "or", "is", "import", "from", "class", "def", "async",
            "fn", "func", "when", "using", "lock", "foreach", "synchronized", "until", "unless", "loop", "then"}
BRACE_LANGS = {"java", "kotlin", "scala", "groovy", "javascript", "typescript", "go", "csharp", "rust", "php", "c", "cpp", "swift", "dart", "vue",
               "svelte", "terraform", "shell"}

_MOD = r"(?:(?:public|private|protected|internal|static|final|abstract|synchronized|override|virtual|async|default|sealed|open|inline|suspend|data|partial|readonly|extern|unsafe|new|native|transient|strictfp|operator|infix|tailrec|lateinit|const)\s+)"
PATTERNS = {
    # used only when a Python file does not parse (for example legacy syntax)
    "python": [("class", re.compile(r"^[ \t]*class[ \t]+([A-Za-z_]\w*)", re.M)),
               ("function", re.compile(r"^[ \t]*(?:async[ \t]+)?def[ \t]+([A-Za-z_]\w*)", re.M))],
    "javascript": [
        ("function", re.compile(r"^[ \t]*(?:export[ \t]+(?:default[ \t]+)?)?(?:async[ \t]+)?function[ \t]*\*?[ \t]*([A-Za-z_$][\w$]*)[ \t]*\(", re.M)),
        ("class", re.compile(r"^[ \t]*(?:export[ \t]+(?:default[ \t]+)?)?(?:abstract[ \t]+)?class[ \t]+([A-Za-z_$][\w$]*)", re.M)),
        ("function", re.compile(r"^[ \t]*(?:export[ \t]+)?(?:const|let|var)[ \t]+([A-Za-z_$][\w$]*)[ \t]*(?::[^=\n]+)?=[ \t]*(?:async[ \t]+)?(?:\([^)\n]*\)|[A-Za-z_$][\w$]*)[ \t]*(?::[^=\n]+)?=>", re.M)),
        ("type", re.compile(r"^[ \t]*(?:export[ \t]+)?(?:declare[ \t]+)?(?:interface|type|enum)[ \t]+([A-Za-z_$][\w$]*)", re.M)),
        ("method", re.compile(r"^[ \t]+(?:(?:public|private|protected|static|async|readonly|override|get|set)[ \t]+)*([A-Za-z_$][\w$]*)[ \t]*\([^)\n]*\)[ \t]*(?::[^{\n]+)?\{", re.M)),
    ],
    "jvm": [
        ("class", re.compile(r"^[ \t]*(?:@[\w.]+(?:\([^)\n]*\))?[ \t]*)*" + _MOD + r"*(?:class|interface|enum|record|object|trait|struct|@interface)[ \t]+([A-Za-z_]\w*)", re.M)),
        ("method", re.compile(r"^[ \t]*" + _MOD + r"+(?:<[^>\n]+>[ \t]*)?[\w<>\[\],.? ]+?[ \t]+([A-Za-z_]\w*)[ \t]*\([^;{]*?\)[^;{]*\{", re.M)),
        ("method", re.compile(r"^[ \t]+(?:<[^>\n]+>[ \t]*)?(?!return\b|new\b|else\b|throw\b)(?:[A-Z][\w<>\[\],.?]*|void|int|long|boolean|double|float|char|byte|short)[ \t]+([a-z]\w*)[ \t]*\([^;{]*?\)[^;{]*\{", re.M)),
        # a method declared without a body (interface, abstract, repository query): ends at its ';'
        ("decl", re.compile(r"^[ \t]+" + _MOD + r"*(?:<[^>\n]+>[ \t]*)?(?!return\b|new\b|throw\b)(?:[A-Z][\w<>\[\],.? ]*?|void|int|long|boolean|double|float|char|byte|short)[ \t]+([a-z]\w*)[ \t]*\([^;{=]*\)[ \t]*(?:throws[ \t]+[\w., ]+)?;", re.M)),
        ("function", re.compile(r"^[ \t]*" + _MOD + r"*fun[ \t]+(?:<[^>\n]+>[ \t]*)?(?:[\w.]+\.)?([A-Za-z_]\w*)[ \t]*\(", re.M)),
        ("function", re.compile(r"^[ \t]*" + _MOD + r"*def[ \t]+([A-Za-z_]\w*)", re.M)),
    ],
    "go": [
        ("function", re.compile(r"^func[ \t]+(?:\([ \t]*\w*[ \t]*\*?[ \t]*([\w]+)[^)]*\)[ \t]*)?([A-Za-z_]\w*)[ \t]*[\[(]", re.M)),
        ("type", re.compile(r"^type[ \t]+([A-Za-z_]\w*)[ \t]+(?:struct|interface|func|\w)", re.M)),
    ],
    "ruby": [
        ("class", re.compile(r"^[ \t]*(?:class|module)[ \t]+([A-Z][\w:]*)", re.M)),
        ("method", re.compile(r"^[ \t]*def[ \t]+(?:self\.)?([A-Za-z_]\w*[?!=]?)", re.M)),
    ],
    "php": [
        ("class", re.compile(r"^[ \t]*(?:abstract[ \t]+|final[ \t]+)?(?:class|interface|trait|enum)[ \t]+([A-Za-z_]\w*)", re.M)),
        ("function", re.compile(r"^[ \t]*(?:(?:public|private|protected|static|abstract|final)[ \t]+)*function[ \t]+&?([A-Za-z_]\w*)[ \t]*\(", re.M)),
    ],
    "rust": [
        ("function", re.compile(r"^[ \t]*(?:pub(?:\([^)]*\))?[ \t]+)?(?:const[ \t]+)?(?:async[ \t]+)?(?:unsafe[ \t]+)?(?:extern[ \t]+\"\w+\"[ \t]+)?fn[ \t]+([A-Za-z_]\w*)", re.M)),
        ("type", re.compile(r"^[ \t]*(?:pub(?:\([^)]*\))?[ \t]+)?(?:struct|enum|trait|union|type)[ \t]+([A-Za-z_]\w*)", re.M)),
        ("impl", re.compile(r"^[ \t]*impl(?:<[^>\n]*>)?[ \t]+(?:[\w:<>]+[ \t]+for[ \t]+)?([A-Za-z_]\w*)", re.M)),
    ],
    "c": [
        ("function", re.compile(r"^(?!\s)(?:static[ \t]+|inline[ \t]+|extern[ \t]+|const[ \t]+|unsigned[ \t]+|struct[ \t]+)*[\w*]+[ \t*]+\**([A-Za-z_]\w*)[ \t]*\([^;]*\)[ \t]*\{?[ \t]*$", re.M)),
        ("type", re.compile(r"^[ \t]*(?:typedef[ \t]+)?(?:struct|union|enum|class)[ \t]+([A-Za-z_]\w*)[ \t]*[{:]", re.M)),
    ],
    "terraform": [
        ("resource", re.compile(r'^(resource|data)[ \t]+"([\w-]+)"[ \t]+"([\w-]+)"', re.M)),
        ("block", re.compile(r'^(module|variable|output|provider)[ \t]+"([\w-]+)"', re.M)),
    ],
    "sql": [
        ("object", re.compile(r"(?im)^[ \t]*create[ \t]+(?:or[ \t]+replace[ \t]+)?(?:temporary[ \t]+|temp[ \t]+|materialized[ \t]+)?(table|view|procedure|function|trigger|package(?:[ \t]+body)?|index|sequence|type)[ \t]+(?:if[ \t]+not[ \t]+exists[ \t]+)?([\w.\"`\[\]]+)")),
    ],
    "shell": [
        ("function", re.compile(r"^[ \t]*(?:function[ \t]+)?([A-Za-z_][\w-]*)[ \t]*\(\)[ \t]*\{", re.M)),
    ],
}
LANG_FAMILY = {"java": "jvm", "kotlin": "jvm", "scala": "jvm", "groovy": "jvm", "csharp": "jvm", "typescript": "javascript", "vue": "javascript",
               "svelte": "javascript", "cpp": "c", "swift": "jvm", "dart": "jvm"}
INDENT_LANGS = {"python", "ruby"}


def _line_starts(text):
    starts = [0]
    for i, ch in enumerate(text):
        if ch == "\n":
            starts.append(i + 1)
    return starts


def _line_of(starts, pos):
    lo, hi = 0, len(starts) - 1
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if starts[mid] <= pos:
            lo = mid
        else:
            hi = mid - 1
    return lo + 1


def _brace_end(text, pos, limit=400_000):
    """Line-independent: index just after the brace block that starts at or after pos; -1 if none."""
    i = text.find("{", pos, pos + 2000)
    semi = text.find(";", pos, i if i >= 0 else pos + 2000)
    if i < 0 or (0 <= semi < i):
        return -1
    depth, n, end = 0, len(text), min(len(text), pos + limit)
    quote = None
    while i < end:
        ch = text[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in "\"'`":
            quote = ch
        elif ch == "/" and i + 1 < n and text[i + 1] == "/":
            nl = text.find("\n", i)
            i = nl if nl >= 0 else n
            continue
        elif ch == "/" and i + 1 < n and text[i + 1] == "*":
            c = text.find("*/", i + 2)
            i = c + 2 if c >= 0 else n
            continue
        elif ch == "#" and i + 1 < n and text[i + 1] != "{" and (i == 0 or text[i - 1] in "\n \t"):
            nl = text.find("\n", i)
            i = nl if nl >= 0 else n
            continue
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i + 1
        elif ch == "\n" and quote is None:
            pass
        i += 1
    return -1


def _indent_end(lines, idx):
    """0-based index of the last line of the indented block whose header is lines[idx]."""
    head = lines[idx]
    base = len(head) - len(head.lstrip())
    last = idx
    for j in range(idx + 1, len(lines)):
        ln = lines[j]
        if not ln.strip():
            continue
        ind = len(ln) - len(ln.lstrip())
        if ind <= base and not ln.lstrip().startswith(("#", ")", "]", "}")):
            if ln.strip() == "end" and ind == base:
                return j
            break
        last = j
    return last


def _signature_from(lines, idx, lang, max_lines=6):
    sig = []
    depth = 0
    for j in range(idx, min(len(lines), idx + max_lines)):
        ln = lines[j].strip()
        sig.append(ln)
        depth += ln.count("(") - ln.count(")")
        if depth <= 0 and (ln.endswith(("{", ":", ")", "=>", "=")) or "{" in ln or lang not in BRACE_LANGS):
            break
    s = " ".join(sig)
    s = re.sub(r"\s*\{.*$", "", s) if lang in BRACE_LANGS else s
    s = re.sub(r"\s+", " ", s).strip()
    return s[:240]


def _comment_doc(lines, idx):
    """Leading comment block above a definition, first sentence only."""
    out = []
    j = idx - 1
    while j >= 0 and j >= idx - 12:
        ln = lines[j].strip()
        if ln.startswith("@") or not ln:
            if out or not ln:
                break
            j -= 1
            continue
        if ln.startswith(("//", "#", "*", "/**", "/*", "///", "--")):
            t = re.sub(r"^(/\*\*?|\*/|\*|///?|#+|--)\s?", "", ln).strip().rstrip("*/").strip()
            if t and not t.startswith("@"):
                out.insert(0, t)
            j -= 1
            continue
        break
    text = " ".join(out).strip()
    m = re.match(r"(.+?[.!?])(\s|$)", text)
    return (m.group(1) if m else text)[:200]


# --------------------------------------------------------------------------
# python
# --------------------------------------------------------------------------

def _py_header(lines, node):
    start = node.lineno - 1
    body0 = node.body[0].lineno - 1 if getattr(node, "body", None) else start
    end = max(start, body0 - 1) if body0 > start else start
    end = min(end, start + 8)
    seg = " ".join(l.strip() for l in lines[start:end + 1])
    seg = re.sub(r"\s+", " ", seg)
    m = re.match(r"^(.*?\)\s*(?:->\s*[^:]+)?|class\s+\w+(?:\([^)]*\))?)\s*:", seg)
    return (m.group(1) if m else seg.split(":")[0]).strip()[:240]


def _python(path, text, lines):
    tree = ast.parse(text, filename=path)
    syms, calls = [], []

    def visit(node, parent, cls_name):
        for ch in ast.iter_child_nodes(node):
            if isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                kind = "class" if isinstance(ch, ast.ClassDef) else ("method" if cls_name else "function")
                qual = "%s.%s" % (parent, ch.name) if parent else ch.name
                doc = ast.get_docstring(ch) or ""
                doc = re.split(r"(?<=[.!?])\s", doc.strip().split("\n\n")[0].replace("\n", " "), 1)[0][:200] if doc else ""
                decos = []
                for d in ch.decorator_list:
                    t = d.func if isinstance(d, ast.Call) else d
                    decos.append(t.attr if isinstance(t, ast.Attribute) else getattr(t, "id", ""))
                start = min([ch.lineno] + [d.lineno for d in ch.decorator_list])
                sym = {"name": ch.name, "qual": qual, "kind": kind, "line": start, "def_line": ch.lineno,
                       "end": getattr(ch, "end_lineno", None) or ch.lineno, "sig": _py_header(lines, ch), "doc": doc,
                       "parent": parent or None, "exported": not ch.name.startswith("_"), "decorators": [x for x in decos if x]}
                syms.append(sym)
                if kind != "class":
                    for sub in ast.walk(ch):
                        if isinstance(sub, ast.Call):
                            f = sub.func
                            name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", None)
                            if name:
                                calls.append((qual, name, sub.lineno))
                visit(ch, qual, ch.name if kind == "class" else cls_name)
            elif isinstance(ch, (ast.If, ast.Try, ast.With)) and parent is None:
                visit(ch, parent, cls_name)
            elif isinstance(ch, ast.Assign) and parent is None:
                for t in ch.targets:
                    if isinstance(t, ast.Name) and re.match(r"^[A-Z][A-Z0-9_]{2,}$", t.id):
                        syms.append({"name": t.id, "qual": t.id, "kind": "constant", "line": ch.lineno, "def_line": ch.lineno,
                                     "end": getattr(ch, "end_lineno", None) or ch.lineno, "sig": lines[ch.lineno - 1].strip()[:160], "doc": "",
                                     "parent": None, "exported": True})

    visit(tree, None, None)
    # module-level calls (scripts, DAG wiring)
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            for sub in ast.walk(node):
                if isinstance(sub, ast.Call):
                    f = sub.func
                    name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", None)
                    if name:
                        calls.append(("<module>", name, sub.lineno))
    refs = {}
    for node in ast.walk(tree):
        n = node.id if isinstance(node, ast.Name) else (node.attr if isinstance(node, ast.Attribute) else None)
        if n:
            refs[n] = refs.get(n, 0) + 1
    module_doc = ast.get_docstring(tree) or ""
    return syms, calls, refs, module_doc.strip().split("\n")[0][:200]


# --------------------------------------------------------------------------
# pattern-based languages
# --------------------------------------------------------------------------

def _generic(path, text, lines, lang):
    fam = LANG_FAMILY.get(lang, lang)
    pats = PATTERNS.get(fam)
    if not pats:
        return [], [], _idents(text), ""
    starts = _line_starts(text)
    found = {}
    for kind, rx in pats:
        for m in rx.finditer(text):
            if fam == "terraform":
                name = ".".join(g for g in m.groups()[1:] if g) if kind == "resource" else m.group(2)
                kind2 = m.group(1)
            elif fam == "go":
                name = m.group(2) if m.lastindex and m.lastindex >= 2 and kind == "function" else m.group(1)
                kind2 = "method" if kind == "function" and m.group(1) else kind
            elif fam == "sql":
                name, kind2 = m.group(2).strip('"`[]'), m.group(1).lower().split()[0]
            else:
                name, kind2 = m.group(m.lastindex or 1), kind
            if not name or name in DEF_STOP:
                continue
            pos = m.start()
            ln = _line_of(starts, pos + (len(m.group(0)) - len(m.group(0).lstrip("\n"))))
            if ln in found:
                continue
            found[ln] = (name, kind2, pos)
    syms = []
    for ln in sorted(found):
        name, kind, pos = found[ln]
        idx = ln - 1
        if kind == "decl":
            kind = "method"
            semi = text.find(";", pos)
            end = _line_of(starts, semi) if semi >= 0 else ln
        elif lang in INDENT_LANGS:
            end = _indent_end(lines, idx) + 1
        elif fam == "sql":
            semi = text.find(";", pos)
            end = _line_of(starts, semi) if semi >= 0 else ln
        else:
            e = _brace_end(text, pos)
            end = _line_of(starts, e - 1) if e > 0 else ln
        decos, j = [], idx - 1
        while j >= 0 and j >= idx - 8 and lines[j].strip().startswith(("@", "#[", "[")) and lang not in ("python", "ruby", "markdown", "sql", "terraform"):
            m2 = re.match(r"\s*(?:@|#\[|\[)([\w.]+)", lines[j])
            if m2:
                decos.append(m2.group(1).split(".")[-1])
            j -= 1
        m3 = re.match(r"\s*@([\w.]+)", lines[idx])
        if m3 and lang in BRACE_LANGS | {"java", "kotlin", "scala", "groovy", "csharp"}:
            decos.append(m3.group(1).split(".")[-1])
        sym = {"name": name, "qual": name, "kind": kind, "line": ln, "def_line": ln, "end": max(end, ln),
               "sig": _signature_from(lines, idx, lang), "doc": _comment_doc(lines, idx), "parent": None,
               "exported": _exported(lines[idx], name, lang)}
        if decos:
            sym["decorators"] = decos
        syms.append(sym)
    # nesting: the innermost enclosing class-like symbol becomes the parent
    containers = [s for s in syms if s["kind"] in ("class", "type", "impl", "resource", "module")]
    for s in syms:
        best = None
        for c in containers:
            if c is not s and c["line"] < s["line"] and c["end"] >= s["end"] and (best is None or c["line"] > best["line"]):
                best = c
        if best:
            s["parent"] = best["qual"]
            s["qual"] = "%s.%s" % (best["qual"], s["name"])
            if s["kind"] == "function":
                s["kind"] = "method"
    calls = []
    body_syms = [s for s in syms if s["kind"] in ("function", "method")]
    for s in body_syms:
        a = starts[s["line"] - 1]
        b = starts[s["end"]] if s["end"] < len(starts) else len(text)
        seg = text[a:b]
        first = True
        for m in CALL.finditer(seg):
            nm = m.group(1)
            if first and nm == s["name"]:
                first = False
                continue
            if nm not in KEYWORDS:
                calls.append((s["qual"], nm, s["line"] + seg.count("\n", 0, m.start())))
    # a call belongs to the innermost definition around it
    span = {s["qual"]: s["end"] - s["line"] for s in body_syms}
    best = {}
    for c in calls:
        k = (c[1], c[2])
        if k not in best or span.get(c[0], 1 << 30) < span.get(best[k][0], 1 << 30):
            best[k] = c
    calls = sorted(best.values(), key=lambda c: c[2])
    return syms, calls, _idents(text), ""


def _exported(line, name, lang):
    if lang in ("javascript", "typescript", "vue", "svelte"):
        return "export" in line or not line.startswith((" ", "\t"))
    if lang == "go":
        return name[:1].isupper()
    if lang in ("java", "kotlin", "scala", "groovy", "csharp", "php", "swift", "dart"):
        return "private" not in line
    if lang == "rust":
        return line.lstrip().startswith("pub")
    return not name.startswith("_")


def _idents(text):
    refs = {}
    for m in IDENT.finditer(text):
        w = m.group(0)
        if len(w) > 2 and w not in KEYWORDS:
            refs[w] = refs.get(w, 0) + 1
    return refs


def markers(text, limit=40):
    out = []
    for i, ln in enumerate(text.split("\n"), 1):
        m = MARKER.search(ln)
        if m:
            out.append({"line": i, "kind": m.group(1), "text": m.group(2).strip().rstrip("*/").strip()[:160]})
            if len(out) >= limit:
                break
    return out


def extract(path, text, lang):
    """Return {symbols, calls, refs, doc, precision} for one file."""
    lines = text.split("\n")
    precision = "pattern"
    if lang == "python":
        try:
            syms, calls, refs, doc = _python(path, text, lines)
            precision = "syntax-tree"
        except (SyntaxError, ValueError, RecursionError, MemoryError):
            syms, calls, refs, doc = _generic(path, text, lines, "python")
            for s in syms:
                s["end"] = _indent_end(lines, s["line"] - 1) + 1
    else:
        syms, calls, refs, doc = _generic(path, text, lines, lang)
    return {"symbols": syms, "calls": calls, "refs": refs, "doc": doc, "precision": precision}


def outline_lines(text, lang, syms, keep_doc=True):
    """Compressed view of a file: imports, signatures and first doc line; bodies elided."""
    lines = text.split("\n")
    keep = {}
    imp = re.compile(r"^\s*(import\b|from\s+\S+\s+import\b|using\s|package\s|require\(|const\s+\w+\s*=\s*require|#include|use\s)")
    for i, ln in enumerate(lines[:400]):
        if imp.match(ln):
            keep[i] = ln.rstrip()
    for s in sorted(syms, key=lambda x: x["line"]):
        i = s.get("def_line", s["line"]) - 1
        if 0 <= i < len(lines):
            indent = lines[i][: len(lines[i]) - len(lines[i].lstrip())]
            keep[i] = indent + s["sig"]
            if keep_doc and s.get("doc"):
                keep[i + 0.5] = indent + ("    " if lang in INDENT_LANGS else "  ") + ("# " if lang in ("python", "ruby", "shell", "terraform") else "// ") + s["doc"]
    out, prev = [], None
    for k in sorted(keep):
        if prev is not None and int(k) > int(prev) + 1 and (not out or out[-1].strip() != "..."):
            out.append("...")
        out.append(keep[k])
        prev = k
    return out
