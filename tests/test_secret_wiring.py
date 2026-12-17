"""Credentials can't be wired between models, and no saved or exported file holds one."""
import io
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

import engine  # noqa: E402
import pipeline  # noqa: E402
import pipeline_store  # noqa: E402
import secret_mask as sm  # noqa: E402

KEY = "Zq81mNpL0vTt5cXb2RkY7wHd"
TOKEN = "Tk93kLmQ7vBn2xCz8PaS4dFg"      # created by the model while it runs
BAKED = "Ab12Cd34Ef56Gh78Ij90Kl12"      # left in a model's parameter default by its author
engine.choose_backend = lambda *a, **k: ({"type": "direct"}, None)


def model(name, code, params, default="<your-key>"):
    inputs = [p for p, c in params if c == "INPUT"]
    with zipfile.ZipFile(os.path.join(MODELS, name), "w") as z:
        z.writestr("model.py", code)
        z.writestr("simulations/defaultSimulation.py",
                   "".join('%s = "%s"\n' % (p, default) for p in inputs))
        z.writestr("sim.txt", "")
        z.writestr("metaData.json", json.dumps({"modelMath": {"parameter": [
            {"id": p, "dataType": "STRING", "classification": c,
             "value": '"%s"' % default if c == "INPUT" else ""} for p, c in params]}}))


model("a.fskx",
      "access_token = '%s' + str(len(API_KEY) - len(API_KEY))\n"
      "print('logged in', access_token)\n"
      "open('session.txt', 'w').write(access_token)\n"
      "n = str(len(API_KEY))\n" % TOKEN[:-1],
      [("API_KEY", "INPUT"), ("access_token", "OUTPUT"), ("n", "OUTPUT")])
model("b.fskx", "got = x\n", [("x", "INPUT"), ("API_KEY", "INPUT"), ("got", "OUTPUT")])


def pipe(source=None, target=None, shared=()):
    return {"nodes": [{"id": "n1", "fskx": "a.fskx", "params": {"API_KEY": KEY}},
                      {"id": "n2", "fskx": "b.fskx", "params": {}}],
            "edges": [{"source": {"node": "n1", "param": source},
                       "target": {"node": "n2", "param": target}}] if source else [],
            "shared": list(shared)}


def assert_not_on_disk(secret):
    for folder, _d, names in os.walk(WORK):
        for name in names:
            assert secret.encode() not in open(os.path.join(folder, name), "rb").read(), name


def test_connections_to_credentials_are_refused():
    for source, target in (("API_KEY", "API_KEY"), ("access_token", "x"), ("n", "API_KEY")):
        errors, _ = pipeline.validate(pipe(source, target))
        assert any("can't be connected" in e for e in errors), (source, target, errors)
        assert not pipeline.execute_to(pipe(source, target), ["n2"])["ok"]
    for value, param in ((KEY, "API_KEY"), ("sk-proj-" + "A1b2" * 8, "x")):
        errors, _ = pipeline.validate(pipe(shared=[
            {"value": value, "dataType": "STRING", "targets": [{"node": "n2", "param": param}]}]))
        assert any("can't be connected" in e for e in errors), errors
    assert pipeline.validate(pipe("n", "x"))[0] == []
    assert [s["secret"] for s in engine.model_param_specs("a.fskx")] == [True, True, False]


def test_token_created_by_a_model_is_not_stored():
    result = engine.execute("a.fskx", None, {"API_KEY": KEY})
    assert result["ok"], result["log"]
    assert TOKEN[:-1] not in result["log"] and "__FSKX_SECRET__" not in result["log"]
    assert_not_on_disk(TOKEN[:-1])
    assert_not_on_disk(KEY)


def test_export_drops_credentials_left_in_a_model():
    model("baked.fskx", "y = 1\n", [("API_KEY", "INPUT")], default=BAKED)
    rec = pipeline_store.save({"nodes": [{"id": "n1", "fskx": "baked.fskx", "params": {}}],
                               "edges": [], "shared": []}, "p")
    archive, _name = pipeline_store.build_archive(rec["id"], models_dir=MODELS)
    with zipfile.ZipFile(archive) as outer:
        inner = zipfile.ZipFile(io.BytesIO(outer.read("models/baked.fskx")))
        for name in inner.namelist():
            assert BAKED.encode() not in inner.read(name), name
    original = zipfile.ZipFile(os.path.join(MODELS, "baked.fskx"))
    assert BAKED in original.read("metaData.json").decode()  # the user's file is untouched


def test_sedml_default_is_cleaned():
    tag = '<changeAttribute target="API_KEY" newValue=\'"%s"\'/>' % BAKED
    other = '<changeAttribute target="MODEL_NAME" newValue=\'"gpt"\'/>'
    out = sm._clean_member("sim.sedml", tag + other)
    assert BAKED not in out and other in out


if __name__ == "__main__":
    for fn in [v for k, v in list(globals().items()) if k.startswith("test_")]:
        fn()
        print("ok", fn.__name__)
