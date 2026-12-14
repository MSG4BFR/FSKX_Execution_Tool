"""Executed as an unprivileged user in the package-only Docker stage."""
import json
from pathlib import Path
import subprocess


ROOT = Path("/opt/publication")
PREFIX = ROOT / "env"


def install(spec):
    python = spec["language"] == "python"
    dependencies = [("python=" if python else "r-base=") + spec["version"]]
    wheels = []
    for package, version in sorted(spec["packages"].items()):
        if package in spec["pypi"]:
            wheels.append(package + "==" + version)
        else:
            name = package.lower() if python else "r-" + package.lower()
            dependencies.append(name + ("==" + version if version else ""))
    if wheels:
        dependencies.append("pip")
    subprocess.run(["/usr/bin/micromamba", "create", "-y", "--no-rc", "--always-copy",
                    "--safety-checks", "enabled", "--extra-safety-checks", "--override-channels",
                    "-c", "conda-forge", "-p", str(PREFIX), *dependencies], check=True)
    records = []
    for path in sorted((PREFIX / "conda-meta").glob("*.json")):
        record = json.loads(path.read_bytes())
        records.append({k: record[k] for k in ("name", "version", "build", "subdir", "sha256")})
    report = []
    if wheels:
        executable = str(PREFIX / "bin/python")
        subprocess.run([executable, "-I", "-B", "-m", "pip", "--isolated", "install",
                        "--index-url", "https://pypi.org/simple", "--only-binary=:all:",
                        "--disable-pip-version-check", "--no-cache-dir", "--no-deps", "--report", "/tmp/pip.json",
                        *wheels], check=True)
        subprocess.run([executable, "-I", "-B", "-m", "pip", "--isolated", "check"], check=True)
        for item in json.loads(Path("/tmp/pip.json").read_bytes())["install"]:
            report.append({"name": item["metadata"]["name"], "version": item["metadata"]["version"],
                           "sha256": item["download_info"]["archive_info"]["hashes"]["sha256"]})
        if len(report) != len(wheels):
            raise ValueError("A requested wheel is already provided by conda. Remove its PyPI selection.")
    (ROOT / "installed.json").write_text(json.dumps(
        {"requirements": spec, "conda": records, "wheels": report}, sort_keys=True))


if __name__ == "__main__":
    install(json.loads((ROOT / "requirements.json").read_bytes()))
