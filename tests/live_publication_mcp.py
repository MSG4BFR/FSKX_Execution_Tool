"""Opt-in end-to-end test. Requires the managed Runner, Docker and a separate STDIO executable."""
import argparse
import asyncio
import base64
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import uuid

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from fskx_runner_api.science_host import Policy, approve, enroll


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "docs" / "publication-examples"
CASES = {
    "r": ("cooling.R", "4.5", {"R6": None, "jsonlite": "2.0.0"}, []),
    "python": ("cooling.py", "3.12", {"numpy": None, "more-itertools": "10.7.0"}, ["more-itertools"]),
}
# Automatic grants in this test are restricted to these two known examples.
FIXTURES = {
    "cooling.R": "4ec1198ee3fc1851113e2dbafc0959a191f86d9467c43c5c9bf62725ef082930",
    "cooling.py": "a7cd4ead773952354b05f283606d561058db3d6fc8fa538cc77257360eaa1f00",
    "parameters.json": "8aad21ea35e52facc7c62b5e0cdfbdf39711c06186d8c1931ca182873efe27eb",
    "times.csv": "5798d5d631a1837954b49cd764f3794d7d4903aca92c934ce6a8184bd08049c1",
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def cli(action, *options):
    command = [sys.executable, "-B", "-m", "publication", action, *options]
    return json.loads(subprocess.check_output(command, cwd=ROOT, timeout=2000))


def provision(args, lang, root, catalog):
    filename, version, packages, wheels = CASES[lang]
    common = ["--script", DATA / filename, "--version", version, "--base", args.base, "--name", lang,
              "--file", DATA / "times.csv", "--parameters", DATA / "parameters.json"]
    for dist, pin in packages.items():
        if pin:
            common.extend(["--package", f"{dist}=={pin}"])
    for wheel in wheels:
        common.extend(["--pypi", wheel])
    plan = cli("inspect", *common)
    assert plan["base"] == args.base_id
    assert plan["requirements"] == dict(language=lang, version=version, packages=packages, pypi=wheels)
    common.extend(["--review", plan["review_sha256"], "--cache", args.cache.resolve()])
    first = cli("prepare", *common, *(["--allow-downloads"] if args.allow_downloads else []))
    spec_path = root / (lang + ".json")
    ready = cli("prepare", *common, "--catalog", catalog, "--output", spec_path)
    assert ready["cached"] and first["image"] == ready["image"] and first["lock_sha256"] == ready["lock_sha256"]
    assert sha(spec_path.read_bytes()) == ready["spec_sha256"]
    spec = json.loads(spec_path.read_bytes())
    source = spec["input"]
    assert source["image"] == ready["image"] and source["parameters"] == {"half_time": 3.0}
    assert sha(source["code"].encode().replace(b"\r\n", b"\n")) == FIXTURES[filename]
    assert set(source["files"]) == {"times.csv"}
    assert sha(base64.b64decode(source["files"]["times.csv"]).replace(b"\r\n", b"\n")) == FIXTURES["times.csv"]
    lock = json.loads(Path(ready["lock"]).read_bytes())
    assert len(lock["manifest"]["wheels"]) == len(wheels)
    assert set(ready["packages"]) == set(packages) and all(ready["packages"].values())
    for name, pin in packages.items():
        if pin:
            assert ready["packages"][name] == pin
    return spec_path, dict(first_cached=first["cached"], offline_reuse=ready["cached"],
                           conda=len(lock["manifest"]["conda"]), wheels=len(wheels),
                           **{key: value for key, value in ready.items() if key != "lock"})


async def exercise(session, grant, report):
    async def invoke(action, denied=False, **fields):
        reply = await asyncio.wait_for(session.call_tool("science_" + action, fields), 35)
        body = json.loads(reply.content[0].text)
        assert bool(reply.isError) == denied, (action, body.get("error"))
        return body

    selected, = [item for item in (await invoke("list_inputs"))["inputs"] if item["name"] == grant["name"]]
    inspected = await invoke("inspect", input_id=selected["input_id"])
    plan = await invoke("plan", input_id=selected["input_id"], inspection_sha256=inspected["inspection_sha256"])
    assert plan["kind"] == "script" and plan["plan_id"] == grant["plan_id"]
    assert plan["packages"] == report["packages"] and plan["profile_sha256"] == report["profile"]
    assert plan["parameters"] == {"half_time": 3.0}
    request = dict(plan_id=plan["plan_id"], request_id=str(uuid.uuid4()))
    job = (await invoke("submit", **request))["job_id"]
    assert (await invoke("submit", **request))["job_id"] == job
    refused = await invoke("submit", denied=True, plan_id=plan["plan_id"], request_id=str(uuid.uuid4()))
    assert refused["error"] == "approval_used"
    for _ in range(160):
        status = await invoke("status", job_id=job)
        if status["status"] in {"completed", "failed", "cancelled", "interrupted"}:
            break
        await asyncio.sleep(0.5)
    assert status["status"] == "completed", status
    files = {}
    for entry in (await invoke("artifacts", job_id=job))["artifacts"]:
        assert 0 < entry["size"] < 8192
        part = await invoke("read_artifact", job_id=job, artifact_id=entry["artifact_id"], offset=0, length=8192)
        content = base64.b64decode(part["base64"], validate=True)
        assert part["eof"] and len(content) == entry["size"]
        assert sha(content) == entry["sha256"] == part["chunk_sha256"] == part["sha256"]
        files[entry["filename"]] = content
    assert set(files) == {"receipt.json", "result.csv"}
    receipt = json.loads(files["receipt.json"])
    assert receipt["job_id"] == job and receipt["packages"] == report["packages"]
    assert receipt["effective_environment"]["image_digest"] == report["image"]
    assert receipt["environment_lock_sha256"] == report["profile"] and receipt["inventory_sha256"]
    assert receipt["result_sha256"] == sha(files["result.csv"])
    rows = list(csv.DictReader(io.StringIO(files["result.csv"].decode())))
    assert [int(r["minute"]) for r in rows] == list(range(0, 19, 3))
    values = [float(r["temperature"]) for r in rows]
    assert values == [84, 52, 36, 28, 24, 22, 21]
    assert (await invoke("cancel", job_id=job))["status"] == "completed"
    report.update(job=job, values=values, result_sha256=receipt["result_sha256"],
                  status=status["status"], duplicate_refused=refused["error"], replay_verified=True)


async def test_stdio(binary, key, grants, results):
    server = StdioServerParameters(command=str(binary), args=["--client", str(key)])
    async with stdio_client(server) as streams, ClientSession(*streams) as session:
        hello = await asyncio.wait_for(session.initialize(), 20)
        tools = sorted(t.name for t in (await session.list_tools()).tools)
        assert tools == sorted("science_" + name for name in (
            "list_inputs", "inspect", "plan", "submit", "status", "artifacts", "read_artifact", "cancel"))
        for lang, grant in grants.items():
            await exercise(session, grant, results[lang])
        assert results["r"]["result_sha256"] == results["python"]["result_sha256"]
        return {"server": hello.serverInfo.name, "protocol": hello.protocolVersion, "tools": tools}


def main():
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--base", required=True)
    parser.add_argument("--base-id", required=True)
    parser.add_argument("--allow-downloads", action="store_true")
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    for name, checksum in FIXTURES.items():
        assert sha((DATA / name).read_bytes().replace(b"\r\n", b"\n")) == checksum
    with tempfile.TemporaryDirectory(prefix="publication-test-") as tmp:
        root = Path(tmp).resolve()
        catalog, key = root / "catalog", root / "credential.json"
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        client = enroll(catalog, key, str(uuid.uuid4()), port)
        specs = {lang: provision(args, lang, root, catalog) for lang in CASES}
        results = {lang: report for lang, (_, report) in specs.items()}
        grants = {lang: approve(Policy(catalog), client, path, report["spec_sha256"], 600)
                  for lang, (path, report) in specs.items()}
        process = subprocess.Popen(
            [sys.executable, "-B", "-m", "fskx_runner_api.science_host", "serve",
             "--catalog", catalog, "--port", str(port), "--root", root],
            env={**os.environ, "FSKX_RUNNER_INSTANCE": "publication-" + uuid.uuid4().hex})
        try:
            for _ in range(100):
                if process.poll() is not None:
                    raise RuntimeError("Controller stopped")
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                        break
                except OSError:
                    time.sleep(0.1)
            else:
                raise TimeoutError("Controller did not start")
            report = asyncio.run(test_stdio(binary, key, grants, results))
            assert not list(root.rglob("*.fskx"))
            print(json.dumps({**report, "results": results}, indent=2))
        finally:
            process.terminate()
            process.wait(timeout=10)


if __name__ == "__main__":
    main()
