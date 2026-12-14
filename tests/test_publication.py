"""Offline unit tests. Run directly as in the repository CI."""
import argparse
import io
import json
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from publication import plan, runtime
from publication.__main__ import run


class Discovery(unittest.TestCase):
    def test_python(self):
        packages = plan.python_packages("""
# import fabricated
print('import ignore')
import os, numpy as np, sklearn.utils
from PIL.Image import open
if True:
    import yaml
    from xml.dom import minidom
""")
        self.assertEqual(packages, {"numpy", "scikit-learn", "Pillow", "PyYAML"})
        with self.assertRaises(ValueError):
            plan.python_packages("from .data import values")

    def test_r(self):
        packages = plan.r_packages("""
# library(bogus)
s <- "require(ignored)"
library (R6)
library(package='dplyr', quietly=TRUE)
require("ggplot2")
requireNamespace('abc')
loadNamespace("extra")
library(pkg, character.only=TRUE)
x <- jsonlite::fromJSON('{"x":3}')
y <- zoo:::other()
stats::median(x)
""")
        self.assertEqual(packages, {"R6", "dplyr", "ggplot2", "abc", "extra", "jsonlite", "zoo"})

    def test_extra_and_pins(self):
        req = plan.requirements("python", "3.12.1", "import some_pkg",
                                ["some-pkg==1.0", "extra"], ["some-pkg"])
        self.assertEqual(req["packages"], {"some-pkg": "1.0", "extra": None})
        self.assertEqual(req["pypi"], ["some-pkg"])

    def test_reject_unsafe_specs(self):
        for bad in ["--prefix", "../wheel", "https://example.org/x", "a;echo", "a==1 b",
                    "a>=1", "a==1.*", "a==", "a==1@url", "a==1\n", "a::p"]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                plan.requirements("python", "3.11", "", [bad])
        for bad in ["3", "3.12.*", "3.12 -c extra", "latest"]:
            with self.assertRaises(ValueError):
                plan.requirements("python", bad, "")
        with self.assertRaises(ValueError):
            plan.requirements("r", "4.5", "library('a;b')")
        with self.assertRaises(ValueError):
            plan.requirements("python", "3.12", "", ["a-b", "a_B==1"])
        with self.assertRaises(ValueError):
            plan.requirements("python", "3.12", "import numpy", [], ["numpy"])
        with self.assertRaises(ValueError):
            plan.requirements("r", "4.5", "", ["R6==2.6.1"], ["R6"])


class Inputs(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.code = root / "script.py"
        self.data = root / "data.csv"
        self.options = root / "config.json"
        self.code.write_bytes(b"import numpy\nraise RuntimeError('private-source')\n")
        self.data.write_bytes(b"private-data")
        self.options.write_bytes(b'{"x":"private-options"}')

    def test_separation_and_identity(self):
        def scan():
            return plan.inspect_inputs(self.code, "3.12", files=[self.data], parameters=self.options)[0]

        reviewed = scan()
        tar = runtime.context(reviewed["requirements"])
        self.assertNotIn(b"private-", tar)
        with tarfile.open(fileobj=io.BytesIO(tar)) as payload:
            self.assertEqual(payload.getnames(), ["Dockerfile", "builder.py", "requirements.json"])
            self.assertEqual(json.load(payload.extractfile("requirements.json")), reviewed["requirements"])
        for path, data in [(self.options, b"{}"), (self.data, b"changed"), (self.code, b"import numpy\n")]:
            path.write_bytes(data)
            changed = scan()
            self.assertNotEqual(reviewed, changed)
            self.assertEqual(reviewed["context_sha256"], changed["context_sha256"])
            reviewed = changed

    def test_limits_and_reserved_files(self):
        for name in ["inputs.json", "Result.csv", "test.py", "x.zip", "data.tar.csv"]:
            path = self.data.with_name(name)
            path.write_bytes(b"test")
            with self.assertRaises(ValueError):
                plan.inspect_inputs(self.code, "3.11", files=[path])
        with self.assertRaises(ValueError):
            plan.inspect_inputs(self.code, "3.11", files=[self.data] * 2)
        self.data.write_bytes(b"x" * plan.LIMIT)
        with self.assertRaises(ValueError):
            plan.inspect_inputs(self.code, "3.11", files=[self.data])
        for raw in [b" ", b"a\0", b"x" * 32769, b"\xff"]:
            self.code.write_bytes(raw)
            with self.assertRaises(ValueError):
                plan.inspect_inputs(self.code, "3.11")

    def test_strict_params(self):
        for data in [b'{"x":1,"x":2}', b'{"a":NaN}', b'{"a":1e999}', b"[]", b"42"]:
            self.options.write_bytes(data)
            with self.assertRaises(ValueError):
                plan.inspect_inputs(self.code, "3.11", parameters=self.options)

    def test_review_required_even_when_online(self):
        args = argparse.Namespace(action="inspect", script=self.code, name=None, version="3.11",
                                  parameters=None, file=[self.data], package=[], pypi=[], base="runner:local",
                                  allow_downloads=True)
        with patch.object(runtime, "base_id", return_value="sha256:" + "1" * 64), \
                patch.object(runtime, "prepare") as prepare:
            args.review = run(args)["review_sha256"]
            args.action = "prepare"
            self.data.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "Review mismatch"):
                run(args)
            prepare.assert_not_called()


class Verification(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.req = plan.requirements("python", "3.12", "import a_b", ["a-b==1.0"])
        self.base, self.image = ("sha256:" + i * 64 for i in "12")
        self.review = runtime.digest(runtime.context(self.req))

    def prepare(self, **kwargs):
        return runtime.prepare("runner:local", self.base, self.req, Path(self.temp.name),
                               reviewed=self.review, **kwargs)

    def test_inventory(self):
        ok = runtime.check_inventory(self.req, "3.12.2\na_B\t1.0")
        self.assertEqual(ok, {"interpreter": "3.12.2", "packages": {"a-b": "1.0"}})
        for bad in ["3.12.2", "3.12.2\na_b\t1.1", "3.11.1\na-b\t1.0", "3.12.2\na-b\t1.0\nA_B\t1.0"]:
            with self.assertRaises(ValueError):
                runtime.check_inventory(self.req, bad)
        with self.assertRaises(ValueError):
            runtime.check_inventory(plan.requirements("r", "4.5", "library(R6)"), "4.5.1\nr6\t1.0")

    def test_offline_miss_and_change(self):
        with patch.object(runtime, "base_id", return_value=self.base), patch.object(runtime, "build") as build:
            with self.assertRaisesRegex(ValueError, "No matching local environment"):
                self.prepare()
            self.req["version"] = "3.11"
            with self.assertRaisesRegex(ValueError, "context changed"):
                self.prepare(downloads=True)
            build.assert_not_called()
        with patch.object(runtime, "base_id", return_value=self.image):
            with self.assertRaisesRegex(ValueError, "base changed"):
                self.prepare(downloads=True)

    def test_reuse_rechecks_lock(self):
        with patch.object(runtime, "base_id", return_value=self.base), \
                patch.object(runtime, "build", return_value=self.image) as build, \
                patch.object(runtime, "docker"), \
                patch.object(runtime, "verify", return_value={"image": self.image}) as verify:
            first, path, hit = self.prepare(downloads=True)
            self.assertFalse(hit)
            self.assertEqual(self.prepare(), (first, path, True))
            self.assertEqual(verify.call_count, 2)
            path.write_bytes(runtime.canonical({**first, "extra": True}))
            with self.assertRaisesRegex(ValueError, "differs"):
                self.prepare(downloads=True)
            build.assert_called_once()

    def test_wheel_and_hash_are_required(self):
        req = plan.requirements("python", "3.12", "import foo", ["foo==1.0"], ["foo"])
        config = {"Id": self.image, "Os": "linux", "Architecture": "amd64", "Config": {"User": "1000:1000"}}
        record = {"requirements": req, "conda": [{"sha256": "a" * 64}]}
        for wheels in [[], [{"name": "foo", "version": "1.1", "sha256": "b" * 64}],
                       [{"name": "foo", "version": "1.0", "sha256": "invalid"}]]:
            responses = [json.dumps([config]), json.dumps({**record, "wheels": wheels})]
            with patch.object(runtime, "docker", side_effect=responses), self.assertRaisesRegex(ValueError, "manifest"):
                runtime.verify(self.image, req)

    def test_reject_unsafe_images(self):
        with patch.object(runtime, "docker") as docker:
            with self.assertRaises(ValueError):
                runtime.verify("runner:latest", self.req)
            with self.assertRaises(ValueError):
                runtime.base_id("--help")
            docker.assert_not_called()
            for extra in [{"User": "0"}, {"Env": ["TOKEN=abc"]}, {"Volumes": {"/data": {}}},
                          {"Healthcheck": {"Test": ["CMD", "false"]}}]:
                docker.return_value = json.dumps([{"Id": self.image, "Os": "linux", "Architecture": "amd64",
                                                  "Config": {"User": "1000:1000", **extra}}])
                with self.assertRaisesRegex(ValueError, "runtime configuration"):
                    runtime.verify(self.image, self.req)


if __name__ == "__main__":
    unittest.main()
