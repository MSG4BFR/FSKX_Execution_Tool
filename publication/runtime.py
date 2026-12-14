"""Build from a small explicit context. Check the installed environment offline."""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
IMAGE = re.compile(r"sha256:[0-9a-f]{64}")
SHA = re.compile(r"[0-9a-f]{64}")
ISOLATION = [
    "--rm", "--pull=never", "--network=none", "--read-only", "--user=1000:1000",
    "--cap-drop=ALL", "--security-opt=no-new-privileges:true", "--pids-limit=64",
    "--memory=512m", "--memory-swap=512m", "--cpus=1", "--log-driver=none",
    "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=16m,mode=1777", "--env=HOME=/tmp",
    "--env=OPENBLAS_NUM_THREADS=1", "--env=OMP_NUM_THREADS=1",
]
PROBES = {
    "python": ["/usr/local/bin/python3", "-I", "-B", "-S", "-c",
               "import sys,site,importlib.metadata as m\nprint(sys.version.split()[0])\n"
               "for d in m.distributions(path=site.getsitepackages()): print(d.name,d.version,sep='\\t')"],
    "r": ["/usr/local/bin/Rscript", "--vanilla", "-e",
          "cat(as.character(getRversion()), '\\n', sep=''); p <- utils::installed.packages(); "
          "writeLines(paste(p[,1],p[,3],sep='\\t'))"],
}


def canonical(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def docker(*args, timeout=30, **options):
    return subprocess.run(["docker", *args], check=True, timeout=timeout, stdout=subprocess.PIPE,
                          **options).stdout.decode("utf-8").strip()


def base_id(tag):
    if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]*:[a-zA-Z0-9_.-]+", tag):
        raise ValueError("Use a trusted local Runner image name:tag")
    identity = docker("image", "inspect", "--format", "{{.Id}}", tag)
    if not IMAGE.fullmatch(identity):
        raise ValueError("Expected a local image ID")
    return identity


def context(requirements):
    """No directory traversal or implicit Docker build context."""
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w") as archive:
        for name in ("Dockerfile", "builder.py", "requirements.json"):
            content = (canonical(requirements) if name == "requirements.json"
                       else (HERE / name).read_bytes().replace(b"\r\n", b"\n"))
            item = tarfile.TarInfo(name)
            item.size = len(content)
            archive.addfile(item, io.BytesIO(content))
    return data.getvalue()


def normalize(language, name):
    return re.sub("[-_.]+", "-", name).lower() if language == "python" else name


def check_inventory(requirements, text):
    version, *lines = text.splitlines()
    requested = requirements["version"]
    if version != requested and not (requested.count(".") == 1 and version.startswith(requested + ".")):
        raise ValueError(f"Interpreter mismatch: requested {requested}, found {version}")
    language = requirements["language"]
    installed = {}
    for line in lines:
        name, actual = line.split("\t")
        key = normalize(language, name)
        if key in installed:
            raise ValueError(f"Duplicate distribution {name}")
        installed[key] = actual
    for name, pin in requirements["packages"].items():
        actual = installed.get(normalize(language, name))
        if not actual or (pin is not None and pin != actual):
            raise ValueError(f"Package mismatch: {name}, requested {pin}, found {actual}")
    return {"interpreter": version, "packages": installed}


def verify(image, requirements):
    if not IMAGE.fullmatch(image):
        raise ValueError("A local immutable image ID is required")
    info = json.loads(docker("image", "inspect", image))[0]
    cfg = info["Config"]
    if (info["Id"] != image or info["Os"] != "linux" or info["Architecture"] != "amd64"
            or cfg.get("User") != "1000:1000" or cfg.get("Volumes") or cfg.get("Healthcheck")
            or any(x.split("=", 1)[0] not in {"PATH", "LANG", "LC_ALL", "TZ"} for x in cfg.get("Env") or [])):
        raise ValueError("Unexpected runtime configuration")
    manifest = json.loads(docker("run", *ISOLATION, "--entrypoint=/usr/bin/cat",
                                 image, "/opt/publication/installed.json"))
    wheels = {normalize("python", p["name"]): p["version"] for p in manifest["wheels"]}
    selected = {normalize("python", p): requirements["packages"][p] for p in requirements["pypi"]}
    if (manifest["requirements"] != requirements or not manifest["conda"]
            or wheels != selected or len(wheels) != len(manifest["wheels"])
            or not all(SHA.fullmatch(p["sha256"]) for p in manifest["conda"] + manifest["wheels"])):
        raise ValueError("Invalid package manifest")
    text = docker("run", *ISOLATION, "--entrypoint=/usr/bin/timeout", image, "15",
                  *PROBES[requirements["language"]])
    return {"image": image, "manifest": manifest, "effective": check_inventory(requirements, text)}


def build(tag, payload):
    with tempfile.TemporaryDirectory(prefix="publication-build-") as work:
        path = Path(work) / "id"
        docker("build", "--no-cache", "--pull=false", "--provenance=false", "--network=default",
               "--build-arg", "BASE=" + tag, "--iidfile", str(path), "-", input=payload, timeout=1800)
        return path.read_text().strip()


def prepare(tag, expected_base, requirements, cache, *, reviewed, downloads=False):
    if base_id(tag) != expected_base:
        raise ValueError("Runner base changed after review")
    payload = context(requirements)
    if digest(payload) != reviewed:
        raise ValueError("Build context changed after review")
    identity = {"base": expected_base, "context_sha256": digest(payload)}
    key = digest(canonical(identity))
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = cache / (key + ".json")
    if path.is_symlink() or cache.is_symlink():
        raise ValueError("Linked environment lock")
    if path.exists():
        previous = json.loads(path.read_bytes())
        if not isinstance(previous, dict) or previous.get("identity") != identity:
            raise ValueError("Environment identity changed")
        record = verify(previous["image"], requirements)
        if previous != {"identity": identity, **record}:
            raise ValueError("Installed runtime differs from its stored lock")
        return previous, path, True
    if not downloads:
        raise ValueError("No matching local environment. Review the plan before allowing downloads.")
    image = build(tag, payload)
    if base_id(tag) != expected_base:
        raise ValueError("Runner base changed during provisioning")
    record = {"identity": identity, **verify(image, requirements)}
    # Durable tag for Docker's image garbage collector. Execution always uses the ID.
    docker("image", "tag", image, "fskx-publication:" + image[7:])
    with open(path, "xb", opener=lambda name, flags: os.open(name, flags, 0o600)) as stream:
        stream.write(canonical(record))
    return record, path, False
