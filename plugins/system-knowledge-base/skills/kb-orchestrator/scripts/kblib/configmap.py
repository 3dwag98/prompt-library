"""Read-only flatteners for configuration files (YAML subset, .properties,
.env, JSON) and a resolver for ${placeholder} references. No third-party
YAML parser is required; the YAML reader handles the block-style subset
used by application configuration, Kubernetes, Compose and Helm files."""

import json
import re

from .common import redact_value

_KEY_RE = re.compile(r"""^(?P<q>["']?)(?P<key>[^"'#]+?)(?P=q)\s*:(?:\s+(?P<val>.*))?$""")


def _strip_comment(val):
    if not val:
        return val
    if val[0] in "\"'":
        q = val[0]
        end = val.find(q, 1)
        if end > 0:
            return val[1:end]
        return val.strip(q)
    return re.split(r"\s+#", val, 1)[0].strip()


def flatten_yaml(text):
    """Flatten block YAML into {"a.b[0].c": "value"}. Multi-document files
    are merged (later documents win per key, earlier values kept in
    alternatives by the caller if needed)."""
    result = {}
    frames = []  # [indent, path, kind, counter]  kind: key|list|item
    block_indent = None
    for raw in text.splitlines():
        if "\t" in raw[: len(raw) - len(raw.lstrip())]:
            raw = raw.replace("\t", "  ")
        s = raw.rstrip()
        if not s.strip() or s.lstrip().startswith("#"):
            continue
        indent = len(s) - len(s.lstrip(" "))
        if block_indent is not None:
            if indent > block_indent:
                continue
            block_indent = None
        content = s.strip()
        if content in ("---", "..."):
            frames = []
            continue
        handled = False
        while content == "-" or content.startswith("- "):
            while frames and frames[-1][0] > indent:
                frames.pop()
            if frames and frames[-1][2] == "list" and frames[-1][0] == indent:
                frames[-1][3] += 1
            else:
                while frames and frames[-1][0] == indent and frames[-1][2] == "item":
                    frames.pop()
                parent = frames[-1][1] if frames else ""
                frames.append([indent, parent, "list", 0])
            item_path = "%s[%d]" % (frames[-1][1], frames[-1][3])
            content = content[1:].strip()
            new_indent = indent + 2
            if not content:
                frames.append([new_indent, item_path, "item", 0])
                handled = True
                break
            if not _KEY_RE.match(content) or content.startswith(("{", "[")) or re.match(r"^[\w.\-]+=", content):
                result[item_path] = _strip_comment(content)
                handled = True
                break
            frames.append([new_indent, item_path, "item", 0])
            indent = new_indent
        if handled or not content:
            continue
        m = _KEY_RE.match(content)
        if not m:
            continue
        key = m.group("key").strip()
        val = (m.group("val") or "").strip()
        while frames and (frames[-1][0] > indent or (frames[-1][0] == indent and frames[-1][2] in ("key", "list"))):
            frames.pop()
        parent = frames[-1][1] if frames else ""
        path = parent + "." + key if parent else key
        if val and val[0] in "|>":
            block_indent = indent
            result[path] = "<multiline>"
            continue
        if val and not val.startswith("&"):
            v = _strip_comment(val)
            if v.startswith("*"):
                v = "<alias %s>" % v[1:]
            result[path] = v
        else:
            frames.append([indent, path, "key", 0])
    return result


def flatten_properties(text):
    result = {}
    buf = ""
    for raw in text.splitlines():
        line = raw.strip()
        if buf:
            line = buf + line
            buf = ""
        if not line or line.startswith(("#", "!")):
            continue
        if line.endswith("\\"):
            buf = line[:-1]
            continue
        m = re.match(r"^([^=:\s]+)\s*[=:\s]\s*(.*)$", line)
        if m:
            result[m.group(1)] = m.group(2).strip()
    return result


def flatten_env(text):
    result = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        line = re.sub(r"^export\s+", "", line)
        m = re.match(r"^([A-Za-z_][\w.]*)\s*=\s*(.*)$", line)
        if m:
            result[m.group(1)] = _strip_comment(m.group(2).strip())
    return result


def flatten_json(text):
    try:
        data = json.loads(text)
    except ValueError:
        return {}
    out = {}

    def walk(node, prefix):
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, "%s.%s" % (prefix, k) if prefix else str(k))
        elif isinstance(node, list):
            for i, v in enumerate(node[:200]):
                walk(v, "%s[%d]" % (prefix, i))
        else:
            out[prefix] = "" if node is None else str(node)
    walk(data, "")
    return out


CONFIG_FILE_RE = re.compile(
    r"(?i)((^|/)(application|bootstrap)[\w\-]*\.(ya?ml|properties)$|(^|/)appsettings[\w\-.]*\.json$|"
    r"(^|/)\.env[\w.\-]*$|(^|/)config/[\w\-./]*\.(ya?ml|json|properties)$|(^|/)values[\w\-]*\.ya?ml$|"
    r"(^|/)(docker-)?compose[\w\-.]*\.ya?ml$|(^|/)settings[\w\-]*\.(py|ya?ml|json)$|(^|/)web\.config$|"
    r"(^|/)environment[\w.\-]*\.ts$|(^|/)[\w\-.]*\.conf$|(^|/)[\w\-]*config[\w\-]*\.(ya?ml|json)$)"
)


def flatten_config_file(rel, text):
    low = rel.lower()
    try:
        if low.endswith((".yml", ".yaml")):
            flat = flatten_yaml(text)
        elif low.endswith(".properties"):
            flat = flatten_properties(text)
        elif low.endswith(".json"):
            flat = flatten_json(text)
        elif "/.env" in "/" + low or low.startswith(".env"):
            flat = flatten_env(text)
        elif low.endswith(".py"):
            flat = {}
            for m in re.finditer(r"(?m)^([A-Z][A-Z0-9_]+)\s*=\s*['\"]([^'\"]*)['\"]", text):
                flat[m.group(1)] = m.group(2)
        elif low.endswith(".ts"):
            flat = {}
            for m in re.finditer(r"(?m)^\s*([A-Za-z_]\w*)\s*:\s*['\"`]([^'\"`]*)['\"`]", text):
                flat[m.group(1)] = m.group(2)
        else:
            flat = {}
    except Exception:  # defensive: never fail a scan on odd config
        flat = {}
    # docker-compose / k8s style "KEY=VALUE" list entries and env name/value pairs
    extra = {}
    for k, v in flat.items():
        mm = re.match(r"^([A-Z_][A-Z0-9_]*)=(.*)$", str(v))
        if mm and ("environment" in k or "env" in k.lower()):
            extra[mm.group(1)] = mm.group(2)
    for k, v in list(flat.items()):
        if k.endswith(".name"):
            base = k[: -len(".name")]
            vk = base + ".value"
            if vk in flat and re.match(r"^[A-Z_][A-Z0-9_]*$", str(v)):
                extra[str(v)] = flat[vk]
    flat.update(extra)
    return {k: redact_value(k, v) for k, v in flat.items()}


class ConfigResolver(object):
    """Resolve ${key}, ${key:default}, process.env.X, os.getenv('X') style
    references against all config files of a repository."""

    def __init__(self, entries):
        # entries: {key: [(value, file), ...]}
        self.entries = entries
        self.lower = {}
        for k in entries:
            self.lower.setdefault(self._norm(k), k)

    @staticmethod
    def _norm(k):
        return re.sub(r"[\-_:.]", "", str(k)).lower()

    def lookup(self, key):
        if key in self.entries:
            return self.entries[key]
        alt = self.lower.get(self._norm(key))
        if alt:
            return self.entries[alt]
        return None

    def resolve_placeholders(self, value, depth=0):
        """Return (resolved_value, unresolved_keys)."""
        unresolved = []
        if value is None:
            return None, unresolved

        def rep(m):
            body = m.group(1)
            key, _, default = body.partition(":")
            vals = self.lookup(key.strip())
            if vals:
                v = vals[0][0]
                if depth < 4 and "${" in v:
                    v, more = self.resolve_placeholders(v, depth + 1)
                    unresolved.extend(more)
                return v
            if default and not default.startswith("${"):
                return default
            unresolved.append(key.strip())
            return "${%s}" % key.strip()
        out = re.sub(r"\$\{([^}]+)\}", rep, str(value))
        return out, unresolved
