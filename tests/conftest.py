"""Shared setup for running the whole suite in ONE pytest process (`pytest tests`).

app/engine.py, app/pipeline_store.py and others read FSKX_WORK_DIR / FSKX_MODELS_DIR / FSKX_ENV_LOGS once,
when they are first imported. Without this file every test module would create its own temp folders, the first
module to import `engine` would win, and the others would write their archives where `engine` does not look.

The folders are created here, before any test module is imported. The test files that need their own folders
use these variables when they are set and fall back to `tempfile.mkdtemp()` when run as a script
(`python tests/test_x.py`, the way CI runs them).
"""
import atexit
import os
import shutil
import tempfile

_ROOT = tempfile.mkdtemp(prefix="fskx_tests_")
atexit.register(shutil.rmtree, _ROOT, ignore_errors=True)

for _var, _name in (("FSKX_WORK_DIR", "work"), ("FSKX_MODELS_DIR", "models"), ("FSKX_ENV_LOGS", "envlogs")):
    _path = os.path.join(_ROOT, _name)
    os.makedirs(_path)
    os.environ[_var] = _path
