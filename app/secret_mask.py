"""
Keep credentials (API keys, tokens, passwords) out of everything the tool stores, shows or
sends to an AI backend.

A model needs the real value while it runs; nothing needs it afterwards. A parameter counts as
secret when its NAME says so (API_KEY, hf_token, dbPassword…) or its VALUE has the shape of a
well-known credential. Pure stdlib.
"""

import gzip
import html
import io
import json
import os
import re
import zipfile

MASK = "********"

_ALWAYS = {"password", "passwords", "passwd", "pwd", "passphrase", "secret", "secrets",
           "credential", "credentials", "apikey", "apikeys", "apitoken", "authorization"}
_KEY_QUALIFIERS = {"api", "access", "private", "secret", "auth", "client", "subscription",
                   "account"}
# "token" is also the unit LLM models count in (max_token, cost_per_token, token_limit).
_COUNTING = {"max", "min", "num", "n", "count", "limit", "per", "size", "length", "len",
             "budget", "cost", "price", "total", "input", "output", "prompt", "completion"}

_VALUE_PATTERNS = re.compile(
    r"(?<![A-Za-z0-9_-])(?:"
    r"sk-[A-Za-z0-9_-]{16,}"                      # OpenAI, Anthropic
    r"|AIza[A-Za-z0-9_-]{30,}"                    # Google
    r"|hf_[A-Za-z0-9]{30,}"                       # Hugging Face
    r"|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}"
    r"|gsk_[A-Za-z0-9]{30,}"                      # Groq
    r"|xox[baprs]-[A-Za-z0-9-]{10,}"              # Slack
    r"|AKIA[0-9A-Z]{16}"                          # AWS
    r"|eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"   # JWT
    r")")

# name = "literal" / name <- 'literal' in a script whose author hard-coded a credential.
_ASSIGNMENT = re.compile(
    r"""(?P<head>(?P<name>[A-Za-z_.][A-Za-z0-9_.]*)\s*(?:<-|=)\s*)"""
    r"""(?P<quote>["'])(?P<value>(?:(?!(?P=quote))[^\\\n]|\\.)+)(?P=quote)""")


def _words(name):
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", str(name))
    return [w.lower() for w in re.split(r"[^A-Za-z0-9]+", spaced) if w]


def is_secret_name(name):
    words = _words(name)
    if _ALWAYS.intersection(words):
        return True
    for i, word in enumerate(words):
        if word == "key" and i and words[i - 1] in _KEY_QUALIFIERS:
            return True
        if word.endswith(("apikey", "secretkey", "accesskey", "privatekey")):
            return True
        if word.endswith("token") and not _COUNTING.intersection(words):
            return True
    return False


def looks_secret_value(value):
    return isinstance(value, str) and bool(_VALUE_PATTERNS.search(value))


def _bare(value):
    """The value without the quotes of an R/Python string literal."""
    text = str(value).strip()
    if len(text) >= 2 and text[0] in "\"'" and text[-1] == text[0]:
        text = text[1:-1]
    return text


def is_placeholder(value):
    """An empty or obviously fill-me-in value: nothing to protect."""
    text = _bare(value)
    low = text.lower()
    return (not text or text == MASK or (text.startswith("<") and text.endswith(">"))
            or low.startswith("your") or low.endswith("...")
            or low in ("none", "null", "na", "true", "false", "changeme", "xxx"))


def is_secret(name, value):
    if value is None or is_placeholder(value):
        return False
    return is_secret_name(name) or looks_secret_value(str(value))


def mask_params(params):
    """A copy of ``{name: value}`` that is safe to store or display."""
    return {k: (MASK if is_secret(k, v) else v) for k, v in (params or {}).items()}


def secret_values(params):
    """The literal secret strings among ``{name: value}``, for scrubbing free text."""
    found = set()
    for name, value in (params or {}).items():
        if is_secret(name, value):
            bare = _bare(value)
            if len(bare) >= 4:  # shorter strings would blank out unrelated output
                found.add(bare)
    return found


def redact_text(text, values=()):
    """Remove known secret ``values``, well-known credential shapes and hard-coded
    credential assignments from free text (logs, script excerpts, prompts)."""
    if not text:
        return text
    for value in sorted(values, key=len, reverse=True):
        for form in (value, json.dumps(value)[1:-1]):
            text = text.replace(form, MASK)
    text = _VALUE_PATTERNS.sub(MASK, text)

    def _assignment(m):
        if not is_secret(m.group("name"), m.group("value")):
            return m.group(0)
        return m.group("head") + m.group("quote") + MASK + m.group("quote")

    return _ASSIGNMENT.sub(_assignment, text)


def _contains_packed(data, needles):
    """True if a compressed container (RData, xlsx, npz…) holds one of ``needles``."""
    try:
        if data[:2] == b"\x1f\x8b":
            payloads = [gzip.decompress(data)]
        elif data[:4] == b"PK\x03\x04":
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                payloads = [zf.read(n) for n in zf.namelist()]
        else:
            return False
    except Exception:  # noqa: BLE001
        return False
    return any(n in payload for payload in payloads for n in needles)


def scrub_tree(root, values):
    """
    Remove secret ``values`` from every file under ``root``. Text files are masked in place;
    binary or compressed files that contain a secret are deleted, since they can't be edited
    safely. Returns the relative paths of the deleted files.
    """
    needles = {form.encode("utf-8") for v in values for form in (v, json.dumps(v)[1:-1])}
    removed = []
    if not root or not os.path.isdir(root):
        return removed
    for folder, _dirs, names in os.walk(root):
        for name in names:
            path = os.path.join(folder, name)
            if os.path.islink(path):
                continue
            try:
                with open(path, "rb") as fh:
                    data = fh.read()
                hit = any(n in data for n in needles)
                if b"\x00" not in data:
                    clean = data
                    for needle in sorted(needles, key=len, reverse=True):
                        clean = clean.replace(needle, MASK.encode("ascii"))
                    clean = _VALUE_PATTERNS.sub(
                        MASK, clean.decode("utf-8", "surrogateescape")
                    ).encode("utf-8", "surrogateescape")
                    if clean != data:
                        with open(path, "wb") as fh:
                            fh.write(clean)
                elif hit or _contains_packed(data, needles):
                    os.remove(path)
                    removed.append(os.path.relpath(path, root).replace(os.sep, "/"))
            except OSError:
                continue
    return removed


def strip_pipeline(pipeline):
    """A copy of a pipeline definition without secret values, for saving and exporting."""
    if not isinstance(pipeline, dict):
        return pipeline
    clean = dict(pipeline)
    if isinstance(clean.get("nodes"), list):
        clean["nodes"] = [
            dict(n, params={k: v for k, v in n["params"].items() if not is_secret(k, v)})
            if isinstance(n, dict) and isinstance(n.get("params"), dict) else n
            for n in clean["nodes"]]
    if isinstance(clean.get("shared"), list):
        shared = []
        for entry in clean["shared"]:
            if isinstance(entry, dict) and entry.get("targets"):
                targets = [t for t in entry["targets"]
                           if not (is_secret_name(t.get("param"))
                                   or looks_secret_value(entry.get("value")))]
                if not targets:
                    continue
                entry = dict(entry, targets=targets)
            shared.append(entry)
        clean["shared"] = shared
    return clean


# Model archives bundled into an exported pipeline: credentials a model author left in the
# parameter defaults must not travel with it.
PLACEHOLDER = "<your-key>"
_CHANGE = re.compile(r"<(?:\w+:)?changeAttribute\b[^>]*>")
_ATTR = re.compile(r"""\b(target|newValue)\s*=\s*("[^"]*"|'[^']*')""")
_TEXT_MEMBERS = (".py", ".r", ".sedml", ".xml", ".json", ".rdf", ".txt", ".md", ".csv",
                 ".yaml", ".yml")


def _clean_change(match):
    tag = match.group(0)
    attrs = {m.group(1): m for m in _ATTR.finditer(tag)}
    if len(attrs) != 2:
        return tag
    target = attrs["target"].group(2)[1:-1]
    value = attrs["newValue"]
    if not is_secret(target, html.unescape(value.group(2)[1:-1])):
        return tag
    return (tag[:value.start(2)] + "'\"" + html.escape(PLACEHOLDER) + "\"'"
            + tag[value.end(2):])


def clean_metadata(text):
    """metaData.json with the default values of credential parameters replaced."""
    try:
        data = json.loads(text)
        params = data["modelMath"]["parameter"]
        hits = [p for p in params if is_secret(p.get("id"), p.get("value"))]
    except (ValueError, KeyError, TypeError, AttributeError):
        return text
    if not hits:
        return text
    for p in hits:
        p["value"] = '"' + PLACEHOLDER + '"'
    return json.dumps(data, indent=2)


def _clean_member(name, text):
    low = name.lower()
    text = _VALUE_PATTERNS.sub(PLACEHOLDER, text)
    if low.endswith(".sedml"):
        text = _CHANGE.sub(_clean_change, text)
    elif low.startswith("simulations/") and low.endswith((".py", ".r")):
        text = _ASSIGNMENT.sub(
            lambda m: m.group("head") + m.group("quote") + PLACEHOLDER + m.group("quote")
            if is_secret(m.group("name"), m.group("value")) else m.group(0), text)
    elif low.rsplit("/", 1)[-1] == "metadata.json":
        text = clean_metadata(text)
    return text


def sanitized_model(path):
    """The bytes of a model archive without credentials in it, or None if it holds none."""
    changed = False
    out = io.BytesIO()
    try:
        with zipfile.ZipFile(path) as source, zipfile.ZipFile(out, "w") as target:
            for info in source.infolist():
                data = source.read(info)
                if info.filename.lower().endswith(_TEXT_MEMBERS) and b"\x00" not in data:
                    text = data.decode("utf-8", "surrogateescape")
                    clean = _clean_member(info.filename, text)
                    if clean != text:
                        data, changed = clean.encode("utf-8", "surrogateescape"), True
                target.writestr(info, data)
    except (zipfile.BadZipFile, OSError):
        return None
    return out.getvalue() if changed else None
