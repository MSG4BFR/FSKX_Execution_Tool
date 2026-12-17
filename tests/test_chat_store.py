"""A "Talk to this model" conversation is saved per context and restored from there."""
import os
import sys
import tempfile
import zipfile

# `pytest tests` (tests/conftest.py) has already set the folders; a script run makes its own.
WORK = os.environ.get("FSKX_WORK_DIR") or tempfile.mkdtemp()
MODELS = os.environ.get("FSKX_MODELS_DIR") or tempfile.mkdtemp()
os.environ.update(FSKX_WORK_DIR=WORK, FSKX_MODELS_DIR=MODELS)
os.environ.setdefault("FSKX_ENV_LOGS", WORK)
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))

import chat_store  # noqa: E402
import engine  # noqa: E402
import server  # noqa: E402

with zipfile.ZipFile(os.path.join(MODELS, "m.fskx"), "w") as z:
    z.writestr("model.py", "x = 1\n")

server._api_key_usable = lambda: True
engine.chat_about_model = lambda *a, **k: "the answer"
engine.chat_about_pipeline = lambda *a, **k: "about the chain"
client = server.app.test_client()


def ask(url="/api/chat", **body):
    body["messages"] = [{"role": "user", "content": "why?"}]
    assert client.post(url, json=body).status_code == 200


def saved(**body):
    return [m["content"] for m in client.post("/api/chat/saved", json=body).json["messages"]]


def test_each_context_has_its_own_chat():
    ask(fskx="m.fskx", run_ids=["r1"])
    assert saved(fskx="m.fskx", run_ids=["r1"]) == ["why?", "the answer"]
    assert saved(fskx="m.fskx") == [] and saved(fskx="m.fskx", run_ids=["r2"]) == []
    ask(fskx="m.fskx", run_ids=["r2", "r1"])
    assert saved(fskx="m.fskx", run_ids=["r1", "r2"]) == ["why?", "the answer"]
    assert sorted(chat_store.run_chats("m.fskx")) == [["r1"], ["r1", "r2"]]


def test_pipeline_chat():
    items = [{"fskx": "m.fskx", "run_id": "r1"}]
    ask("/api/pipeline-chat", items=items)
    assert saved(items=items) == ["why?", "about the chain"]


def test_clear_and_cleanup():
    ask(fskx="m.fskx")
    assert saved(fskx="m.fskx", clear=True) == [] and saved(fskx="m.fskx") == []
    ask(fskx="m.fskx")
    chat_store.delete_for_model("m.fskx")
    assert saved(fskx="m.fskx") == [] and chat_store.run_chats("m.fskx") == []


def test_saved_chat_holds_no_key():
    key = "sk-proj-" + "A1b2" * 8
    sc = chat_store.scope("model", [("m.fskx", "")])
    chat_store.save(sc, [{"role": "user", "content": "my key is " + key}])
    assert key not in str(chat_store.load(sc))


if __name__ == "__main__":
    for fn in [v for k, v in list(globals().items()) if k.startswith("test_")]:
        fn()
        print("ok", fn.__name__)
