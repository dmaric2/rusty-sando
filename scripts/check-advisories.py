#!/usr/bin/env python3
"""Compare RustSec's unfiltered report with the actual normal/build graphs."""
from argparse import ArgumentParser
from datetime import date
import hashlib
import json
from pathlib import Path
import subprocess
import sys

TARGETS = ("x86_64-unknown-linux-gnu", "x86_64-unknown-linux-musl")


def source_digest():
    """Fingerprint the Rust build inputs independently of checkout location."""
    inputs = [Path("Cargo.toml"), Path("../rust-toolchain.toml"), Path("../fixtures/transfer.json")]
    for root in (Path("crates"), Path("sando-bin"), Path(".cargo"), Path("../.cargo")):
        inputs.extend(path for path in root.rglob("*") if path.is_file()
                      and "tests" not in path.parts and path.suffix in {".rs", ".toml", ".abi"})
    digest = hashlib.sha256()
    for path in sorted(inputs):
        digest.update(path.as_posix().encode() + b"\0" + hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def tree(target, *options):
    command = ["cargo", "tree", "--offline", "--locked", "--target", target,
               "-p", "rusty-sando", "--edges", "normal,build", "--prefix", "none", *options]
    return subprocess.check_output(command, text=True).splitlines()


def exposure(target, packages, package, version):
    active = [p for p in packages if p.split()[:2] == [package, "v" + version]]
    if not active:
        return dict(scope="lockfile only", parents=[])
    graph = tree(target, "--invert", f"{package}@{version}", "--depth", "1")
    if not graph:
        sys.exit(f"Could not identify parents of {package} on {target}")
    scope = "proc-macro" if "(proc-macro)" in graph[0] else "normal/build"
    return dict(scope=scope, parents=sorted(set(graph[1:])))


def review(report, policy, today):
    issues = report["vulnerabilities"]["list"]
    items = [(row, "vulnerability") for row in issues]
    items += [(row, kind) for kind, group in report["warnings"].items() for row in group]
    errors, findings, graphs = [], [], {}
    for target in TARGETS:
        graphs[target] = tree(target)
        if not graphs[target] or any(row.startswith("alloy-signer-") for row in graphs[target]):
            errors.append(f"Review signer dependencies on {target}")
    for item, kind in items:
        key = item["advisory"]["id"]
        package = item["package"]["name"]
        version = item["package"]["version"]
        observed = {target: exposure(target, graph, package, version) for target, graph in graphs.items()}
        findings.append(dict(id=key, package=package, version=version, kind=kind, targets=observed))
        for target, actual in observed.items():
            if dict(package=package, version=version, kind=kind, **actual) != policy["findings"].get(key):
                errors.append(f"New or changed advisory exposure for {key} on {target}")
    if items and not date.fromisoformat(policy["reviewed_on"]) <= today < date.fromisoformat(policy["expires"]):
        errors.append("Advisory review outside its validity window")
    lock_digest = hashlib.sha256(Path("Cargo.lock").read_bytes()).hexdigest()
    sources = source_digest()
    approval = policy["maintainer_approval"]
    accepted = bool(approval and approval.get("decision") == "accepted" and approval.get("reviewer")
                    and approval.get("record") and lock_digest == policy["lockfile_sha256"]
                    and sources == policy["source_sha256"]
                    and date.fromisoformat(policy["reviewed_on"]) <= date.fromisoformat(approval["date"]) <= today)
    result = dict(database=report["database"], lockfile=report["lockfile"],
                  lockfile_sha256=lock_digest, source_sha256=sources,
                  advisories=findings, review_owner=policy["owner"], expires=policy["expires"],
                  maintainer_approval=approval, approval_applies=accepted and not errors, errors=errors,
                  advisory_gate="hold" if errors or (items and not accepted) else "clear")
    return result


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("audit_exit", type=int, choices=[0, 1])
    parser.add_argument("--release", action="store_true", help="require recorded maintainer acceptance")
    args = parser.parse_args()
    raw = json.loads(Path("evidence/audit.json").read_bytes())
    policy = json.loads(Path("advisory-review.json").read_bytes())
    if bool(args.audit_exit) != bool(raw["vulnerabilities"]["list"]):
        sys.exit("Inconsistent cargo audit result")
    summary = review(raw, policy, date.today())
    Path("evidence/audit-summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    for item in summary["advisories"]:
        print(item["id"], item["package"], item["version"], item["kind"])
    print("Release advisory gate", summary["advisory_gate"])
    if summary["errors"]:
        sys.exit("\n".join(summary["errors"]))
    if args.release and summary["advisory_gate"] != "clear":
        sys.exit("No applicable maintainer acceptance for these build inputs")
