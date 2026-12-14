"""Inspect publication dependencies and prepare a verified local execution image."""
import argparse
import json
import os
from pathlib import Path
import subprocess

from . import runtime
from .plan import inspect_inputs
from .runtime import canonical, digest, normalize


def export(catalog, output, plan, source, record):
    """Offer the result to an installed managed Runner. Execution needs a separate grant."""
    from fskx_runner_api import packages
    from fskx_runner_api.science_host import Policy, record_inventory
    from fskx_runner_api.scripts import bundle

    language = source["language"]
    image = record["image"]
    inventory = record_inventory(Policy(catalog), language, image)
    actual = {normalize(language, row["name"]): row["version"] for row in inventory["packages"]}
    if (inventory["language"] != language or len(actual) != len(inventory["packages"])
            or record["effective"] != {"interpreter": inventory["interpreter"], "packages": actual}):
        raise ValueError("Managed Runner inventory differs from the verified environment")
    pins = {name: actual[normalize(language, name)] for name in plan["requirements"]["packages"]}
    script = {**source, "packages": pins, "image": image}
    bundle(script)
    if packages.requirements(script)["packages"] != pins:
        raise ValueError("The controller detected further dependencies. Check the script and package plan.")
    spec = canonical({"kind": "script", "name": plan["name"], "input": script, "profile": inventory["profile"]})
    if len(spec) > 6 * 1024 * 1024 - 1024:
        raise ValueError("Specification too large")
    with open(output, "xb", opener=lambda name, flags: os.open(name, flags, 0o600)) as stream:
        stream.write(spec)
    return {"spec_sha256": digest(spec), "profile": inventory["profile"], "packages": pins}


def run(args):
    plan, source = inspect_inputs(args.script, args.version, args.name, args.parameters,
                                  args.file, args.package, args.pypi)
    plan["base"] = runtime.base_id(args.base)
    checksum = digest(canonical(plan))
    if args.action == "inspect":
        return {**plan, "review_sha256": checksum}
    if checksum != args.review:
        raise ValueError("Review mismatch. Inspect the inputs, dependencies and base again.")
    if bool(args.catalog) != bool(args.output):
        raise ValueError("Managed export needs both --catalog and --output")
    if args.catalog and (not args.catalog.is_dir() or not args.output.parent.is_dir()
                         or args.output.exists() or args.output.is_symlink()):
        raise ValueError("Use an existing private catalog and a new output file")
    record, path, reused = runtime.prepare(args.base, plan["base"], plan["requirements"], args.cache,
                                           downloads=args.allow_downloads, reviewed=plan["context_sha256"])
    result = {"review_sha256": checksum, "cached": reused, "image": record["image"],
              "interpreter": record["effective"]["interpreter"], "lock": str(path),
              "lock_sha256": digest(canonical(record))}
    if args.catalog:
        result.update(export(args.catalog, args.output, plan, source, record))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    actions = parser.add_subparsers(dest="action", required=True)
    inspect = actions.add_parser("inspect", allow_abbrev=False)
    prepare = actions.add_parser("prepare", allow_abbrev=False)
    for command in (inspect, prepare):
        command.add_argument("--script", required=True, type=Path)
        command.add_argument("--name", help="Display name for the managed Runner")
        command.add_argument("--version", required=True, help="Interpreter major.minor or major.minor.patch")
        command.add_argument("--base", required=True, help="Existing local Runner image name:tag")
        command.add_argument("--package", action="append", default=[], help="Extra package or name==version")
        command.add_argument("--pypi", action="append", default=[], help="Use PyPI wheels for this exact pin")
        command.add_argument("--parameters", type=Path, help="JSON object for inputs.json")
        command.add_argument("--file", type=Path, action="append", default=[], help="Companion data file")
    prepare.add_argument("--review", required=True, help="Reviewed plan SHA-256 from inspect")
    prepare.add_argument("--cache", type=Path, required=True, help="Private environment lock directory")
    prepare.add_argument("--allow-downloads", action="store_true", help="Provision a missing lock online")
    prepare.add_argument("--catalog", type=Path, help="Optional managed Runner policy directory")
    prepare.add_argument("--output", type=Path, help="New private specification file for approval")
    try:
        result = run(parser.parse_args())
    except (ValueError, KeyError, TypeError, RecursionError, OSError, ImportError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"Publication preparation failed ({exc})\n")
    except SyntaxError as exc:
        parser.exit(1, f"Python syntax error near line {exc.lineno}\n")
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
