"""
Saved "Talk to this model" conversations, one per chat context.

A context is what the chat is about: a model, one run of it, a comparison of runs, or a
selection of pipeline node runs. Opening the same page again continues its conversation.

    $FSKX_WORK_DIR/_chats/<key>.json

Kept apart from ``_results`` so a chat is never offered as a result download or packed into an
exported pipeline. Pure stdlib.
"""

import hashlib
import json
import os
import shutil
import tempfile
import time

import secret_mask

WORK_DIR = os.environ.get("FSKX_WORK_DIR", "/tmp/fskx_work")
CHATS_DIR = os.path.join(WORK_DIR, "_chats")


def scope(kind, pairs):
    """Identify a context. ``kind`` is "model", "runs" or "pipeline"; ``pairs`` are
    ``(fskx, run_id)`` with an empty run id for a model. Their order doesn't matter."""
    return {"kind": kind, "pairs": sorted({(f, r or "") for f, r in pairs})}


def _path(sc):
    key = hashlib.sha1(json.dumps([sc["kind"], sc["pairs"]]).encode("utf-8")).hexdigest()
    return os.path.join(CHATS_DIR, key + ".json")


def _read(path):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (ValueError, OSError):
        return {}


def load(sc):
    return _read(_path(sc)).get("messages", [])


def save(sc, messages):
    kept = [{"role": m["role"], "content": secret_mask.redact_text(m["content"])}
            for m in messages
            if m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str)]
    os.makedirs(CHATS_DIR, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=CHATS_DIR, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump({"kind": sc["kind"], "pairs": sc["pairs"], "messages": kept,
                   "modified": time.strftime("%Y-%m-%dT%H:%M:%S")}, fh)
    os.replace(tmp, _path(sc))


def clear(sc):
    try:
        os.remove(_path(sc))
    except OSError:
        pass


def _records():
    if not os.path.isdir(CHATS_DIR):
        return
    for name in os.listdir(CHATS_DIR):
        if name.endswith(".json"):
            path = os.path.join(CHATS_DIR, name)
            yield path, _read(path)


def run_chats(fskx):
    """The run ids behind each saved run or comparison chat of a model, newest chat first."""
    found = [(rec.get("modified", ""), [r for _f, r in rec["pairs"]])
             for _path_, rec in _records()
             if rec.get("kind") == "runs" and rec["pairs"][0][0] == fskx]
    return [ids for _when, ids in sorted(found, reverse=True)]


def delete_for_model(fskx):
    for path, rec in list(_records()):
        if any(f == fskx for f, _r in rec.get("pairs", [])):
            os.remove(path)


def delete_all():
    shutil.rmtree(CHATS_DIR, ignore_errors=True)
