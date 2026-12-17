"""Credentials entered for a run must not be stored, shown or sent to an AI backend."""
import gzip
import json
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

import aienv  # noqa: E402
import engine  # noqa: E402
import pipeline_store  # noqa: E402
import secret_mask as sm  # noqa: E402

KEY = "Zq81mNpL0vTt5cXb2RkY7wHd"  # no recognisable prefix: only its name gives it away


def test_names():
    for name in ("API_KEY", "apiKey", "OPENAI_APIKEY", "hf_token", "HFTOKEN", "db.password",
                 "client_secret", "aws_access_key", "authToken"):
        assert sm.is_secret_name(name), name
    for name in ("MAX_TOKENS", "max_token", "cost_per_token", "token_limit", "sort_key", "key",
                 "temperature", "MODEL_NAME", "keywords", "n_tokens"):
        assert not sm.is_secret_name(name), name
    assert sm.is_secret("note", "sk-ant-" + "a" * 30)
    assert not sm.is_secret("API_KEY", '"<your-ai-api-key>"')


def test_free_text():
    text = sm.redact_text('api_key = "%s"\nclient = C(api_key=API_KEY)\nsent %s' % (KEY, KEY), [KEY])
    assert KEY not in text and "api_key=API_KEY" in text
    assert KEY not in sm.redact_text('API_KEY <- "%s"' % KEY)


def test_scrub_tree():
    root = tempfile.mkdtemp()
    open(os.path.join(root, "a.json"), "w").write(json.dumps({"k": KEY}))
    open(os.path.join(root, "w.RData"), "wb").write(gzip.compress(KEY.encode()))
    open(os.path.join(root, "ok.png"), "wb").write(b"\x89PNG\x00")
    assert sm.scrub_tree(root, [KEY]) == ["w.RData"]
    assert KEY not in open(os.path.join(root, "a.json")).read()
    assert sorted(os.listdir(root)) == ["a.json", "ok.png"]


def test_run_leaves_no_trace():
    with zipfile.ZipFile(os.path.join(MODELS, "llm.fskx"), "w") as z:
        z.writestr("model.py", "headers = {'Authorization': 'Bearer ' + API_KEY}\n"
                               "print('using', API_KEY)\n"
                               "open('dump.txt', 'w').write(API_KEY)\n"
                               "used_length = len(API_KEY)\n")
        z.writestr("simulations/defaultSimulation.py", 'API_KEY = "<your-key>"\n')
        z.writestr("metaData.json", json.dumps({"modelMath": {"parameter": [
            {"id": "API_KEY", "dataType": "STRING", "classification": "INPUT"}]}}))

    field = engine.model_info("llm.fskx")["fields"][0]
    assert field["secret"] and field["display"] == "" and not field["has_default"]

    # run with this interpreter instead of building an environment
    engine.choose_backend = lambda *a, **k: ({"type": "direct"}, None)
    result = engine.execute("llm.fskx", None, {"API_KEY": KEY})
    assert result["ok"], result["log"]
    assert KEY not in result["log"]
    assert json.load(open(os.path.join(result["outdir"], "results.json")))["used_length"] == len(KEY)
    for folder, _d, names in os.walk(WORK):
        for name in names:
            assert KEY.encode() not in open(os.path.join(folder, name), "rb").read(), name
    assert engine.list_runs("llm.fskx")[0]["params"] == {"API_KEY": sm.MASK}


def test_old_run_is_cleaned_when_read():
    run = os.path.join(engine.model_results_dir("old.fskx"), "20260101_000000")
    os.makedirs(run)
    engine.write_run_meta(run, {"params": {"API_KEY": KEY}})
    open(os.path.join(run, "results.json"), "w").write(json.dumps({"API_KEY": KEY}))
    assert engine.list_runs("old.fskx")[0]["params"] == {"API_KEY": sm.MASK}
    for name in os.listdir(run):
        assert KEY not in open(os.path.join(run, name)).read(), name


def test_saved_pipeline_has_no_key():
    rec = pipeline_store.save({"nodes": [{"id": "n1", "fskx": "llm.fskx",
                                          "params": {"API_KEY": KEY, "x": "1"}}],
                               "shared": [{"value": KEY, "targets": [{"node": "n1", "param": "token"}]}]},
                              "p")
    assert rec["pipeline"]["nodes"][0]["params"] == {"x": "1"}
    assert KEY not in json.dumps(pipeline_store.load(rec["id"]))


def test_ai_prompt_is_redacted():
    sent = {}

    def fake(cfg, system, messages, max_tokens, timeout):
        sent["all"] = system + json.dumps(messages)
        return "ok"

    aienv._complete_anthropic = fake
    key = "sk-proj-" + "A1b2" * 8
    aienv.complete({"provider": "anthropic"}, "script: password = 'hunter22'",
                   [{"role": "user", "content": "my key is " + key}], 10)
    assert key not in sent["all"] and "hunter22" not in sent["all"]


def test_pages_explain_what_the_user_has_to_do():
    import server
    client = server.app.test_client()
    with zipfile.ZipFile(os.path.join(MODELS, "needs.fskx"), "w") as z:
        z.writestr("model.py", "raise ValueError('no key')\n")
        z.writestr("simulations/defaultSimulation.py", 'API_KEY = "<your-key>"\n')
    failed = engine.execute("needs.fskx", None, {})
    assert failed["missing_keys"] == ["API_KEY"]
    assert "No value was entered for API_KEY" in failed["notices"][0]
    run_id = failed["run_id"]
    for url in ("/runs/needs.fskx/" + run_id, "/pipeline-results?items=needs.fskx~" + run_id):
        assert "No value was entered for API_KEY" in client.get(url).get_data(as_text=True), url

    run = os.path.join(engine.model_results_dir("needs.fskx"), "20260101_000000")
    os.makedirs(run)
    engine.write_run_meta(run, {"params": {"API_KEY": KEY}})
    old = client.get("/runs/needs.fskx/20260101_000000").get_data(as_text=True)
    assert "has now been removed" in old and "paste it again" in old
    both = client.get("/compare/needs.fskx?runs=20260101_000000," + run_id)
    assert both.status_code == 200 and "can't be compared" in both.get_data(as_text=True)


if __name__ == "__main__":
    for fn in [v for k, v in list(globals().items()) if k.startswith("test_")]:
        fn()
        print("ok", fn.__name__)
