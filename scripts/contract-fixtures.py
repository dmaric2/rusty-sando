#!/usr/bin/env python3
"""Build the test-only images twice and compare them to the reviewed fixture."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[1]
os.chdir(root / "contract")
target = root / "fixtures/contracts"


def run(*cmd):
    return subprocess.check_output(cmd, text=True).strip()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def build():
    with tempfile.TemporaryDirectory() as output:
        run("forge", "build", "--offline", "--force", "--no-cache", "--out", output,
            "--skip", "test", "--no-auto-detect", "src/LilRouter.sol")
        artifact = json.loads((Path(output) / "LilRouter.sol/LilRouter.json").read_text())
    return {
        "sando.creation": run("hnc", "src/sando.huff", "-e", "shanghai", "-b"),
        "sando.runtime": run("hnc", "src/sando.huff", "-e", "shanghai", "-r"),
        "LilRouter.creation": artifact["bytecode"]["object"].removeprefix("0x"),
        "LilRouter.runtime": artifact["deployedBytecode"]["object"].removeprefix("0x"),
    }


if os.environ.get("FOUNDRY_PROFILE", "default") != "default":
    sys.exit("Use the default Forge profile")
images = build()
if images != build():
    sys.exit("Non-reproducible contract build")
manifest = {
    "schema": 1,
    "target": "shanghai",
    "flags": {"optimizer": True, "runs": 200, "hnc": ["-e", "shanghai", "-b or -r"]},
    "compilers": [run("hnc", "--version"), run("forge", "--version").splitlines()[0],
                  run("solc-0.9.0", "--version").splitlines()[-1]],
    "source_sha256": {s: digest(Path(s).read_bytes()) for s in ["src/sando.huff", "src/LilRouter.sol"]},
    "bytecode_sha256": {k: digest(bytes.fromhex(v)) for k, v in images.items()},
}
files = {k + ".hex": "0x" + v + "\n" for k, v in images.items()}
files["manifest.json"] = json.dumps(manifest, indent=2) + "\n"
for name, text in files.items():
    path = target / name
    if sys.argv[1:] == ["--write"]:
        path.write_text(text)
    elif not path.exists() or path.read_text() != text:
        sys.exit(f"Stale contract fixture {name}")
print("Verified two clean builds and four contract images")
