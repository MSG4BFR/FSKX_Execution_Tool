"""Static inspection of a single, local publication script and optional data."""
import ast
import base64
import importlib.util
import json
from pathlib import Path
import re
import sys

from .runtime import canonical, context, digest, normalize

# Avoid shadowing the managed controller's own app or depresolve modules.
_runner = importlib.util.spec_from_file_location(
    "runner_depresolve", Path(__file__).resolve().parents[1] / "app" / "depresolve.py")
resolver = importlib.util.module_from_spec(_runner)
_runner.loader.exec_module(resolver)

NAME = re.compile(r"[A-Za-z][A-Za-z0-9._-]{0,99}")
PIN = re.compile(r"[0-9][A-Za-z0-9.+_-]{0,63}")
FILE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,62}\.(?:csv|tsv|xlsx|json|txt)")
R_BASE = set("base compiler datasets graphics grDevices grid methods parallel splines stats "
             "stats4 tcltk tools translations utils".split())
R_TOKEN = re.compile(r"""#[^\n]*|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[a-zA-Z0-9._]+|:::?|\S""")
LIMIT = 4 * 1024 * 1024


def python_packages(code):
    roots = set()
    for node in ast.walk(ast.parse(code)):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                raise ValueError("Relative imports need a packaged model")
            roots.add(node.module.split(".")[0])
    roots -= resolver.PY_STDLIB | sys.stdlib_module_names
    return {resolver.PY_IMPORT_TO_PKG.get(root, root) for root in roots}


def r_packages(code):
    tokens = [x for x in R_TOKEN.findall(code) if not x.startswith("#")]
    found = set()
    for i, token in enumerate(tokens):
        if token in {"::", ":::"} and i:
            found.add(tokens[i - 1].strip("'\""))
        if token in {"library", "require", "requireNamespace", "loadNamespace"} and tokens[i+1:i+2] == ["("]:
            args = tokens[i+2:]
            if args[:2] == ["package", "="]:
                args = args[2:]
            if len(args) >= 2 and args[1] in {",", ")"}:
                end = args.index(")") if ")" in args else len(args)
                if not args[0].startswith(("'", '"')) and "character.only" in args[:end]:
                    continue
                found.add(args[0].strip("'\""))
    return found - R_BASE


def requirements(language, version, code, declarations=(), pypi=()):
    if language not in {"python", "r"} or not re.fullmatch(r"[0-9]{1,2}\.[0-9]{1,2}(?:\.[0-9]{1,3})?", version):
        raise ValueError("Expected language and major.minor or major.minor.patch")
    imports = python_packages(code) if language == "python" else r_packages(code)
    packages = {}
    seen = set()
    for item in declarations:
        name, sep, pin = item.partition("==")
        key = normalize(language, name)
        if key in seen or (sep and not PIN.fullmatch(pin)):
            raise ValueError("Duplicate declaration or invalid exact version")
        packages[name] = pin or None
        seen.add(key)
    for name in sorted(imports):
        key = normalize(language, name)
        if key not in seen:
            packages[name] = None
            seen.add(key)
    if len(packages) > 128 or any(not NAME.fullmatch(name) or ".." in name for name in packages):
        raise ValueError("Invalid package name or too many dependencies")
    if len(set(pypi)) != len(pypi) or any(language != "python" or not packages.get(p) for p in pypi):
        raise ValueError("Each PyPI package requires one exact Python declaration")
    return {"language": language, "version": version, "packages": packages, "pypi": sorted(pypi)}


def read(path, budget):
    if path.is_symlink() or not path.is_file() or budget < 0:
        raise ValueError("Expected a regular file within the input limits")
    with path.open("rb") as stream:
        raw = stream.read(budget + 1)
    if len(raw) > budget:
        raise ValueError("Input too large")
    return raw


def unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return data


def inspect_inputs(script, version, name=None, parameters=None, files=(), packages=(), pypi=()):
    language = {".r": "r", ".py": "python"}.get(script.suffix.lower())
    if not language or len(files) > 16:
        raise ValueError("Expected .R or .py with at most 16 companion files")
    name = script.stem if name is None else name
    if not re.fullmatch(r"[a-zA-Z0-9._ -]{1,80}", name):
        raise ValueError("Choose a short ASCII display name")
    raw = read(script, 32768)
    code = raw.decode("utf-8")
    if not code.strip() or "\0" in code or code.startswith("\ufeff"):
        raise ValueError("Expected non-empty UTF-8 script without BOM")
    req = requirements(language, version, code, packages, pypi)
    params = json.loads(read(parameters, 65536).decode("utf-8"), object_pairs_hook=unique) if parameters else {}
    encoded = canonical(params)
    if not isinstance(params, dict) or len(encoded) > 65536:
        raise ValueError("Parameters must be a small JSON object")
    remaining = LIMIT - len(raw) - len(encoded)
    data, hashes = {}, {}
    used = {"result.csv", "inputs.json"}
    for path in files:
        if not FILE.fullmatch(path.name) or path.name.lower() in used:
            raise ValueError("Invalid, duplicate or reserved companion name")
        used.add(path.name.lower())
        blob = read(path, remaining)
        remaining -= len(blob)
        hashes[path.name] = digest(blob)
        data[path.name] = base64.b64encode(blob).decode("ascii")
    plan = {"name": name, "requirements": req, "code_sha256": digest(raw),
            "parameters_sha256": digest(encoded), "files": hashes, "context_sha256": digest(context(req))}
    return plan, {"language": language, "code": code, "parameters": params, "files": data}
