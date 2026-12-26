#!/usr/bin/env python3
"""Build a versioned, single-layer OCI archive and CycloneDX inventory without a daemon."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import subprocess
import tarfile
import tomllib

ROOT = Path(__file__).resolve().parents[1]
BOT = ROOT / "bot"
TARGET = "x86_64-unknown-linux-musl"
VERSION = tomllib.loads((BOT / "Cargo.toml").read_text())["workspace"]["package"]["version"]
CA_DIGEST = "e356a5219f234da64b8589947e3a6f1ed9fc0906358c8d354d804bf3c0ff2f12"


def cargo(*args):
    return subprocess.check_output(["cargo", *args, "--locked", "--offline"], cwd=BOT, text=True)


def digest(data):
    return sha256(data).hexdigest()


def encode(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":")).encode()


def archive(files):
    stream = BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as tar:
        for name, data in sorted(files.items()):
            info = tarfile.TarInfo(name)
            if data is None:
                info.type = tarfile.DIRTYPE
                info.mode = 0o750
                info.uid = info.gid = 65532
                tar.addfile(info)
            else:
                info.size = len(data)
                info.mode = 0o555 if name == "rusty-sando" else 0o444
                tar.addfile(info, BytesIO(data))
    return stream.getvalue()


def image(executable, ca):
    files = {"oci-layout": encode({"imageLayoutVersion": "1.0.0"})}

    def blob(kind, content):
        key = digest(content)
        files["blobs/sha256/" + key] = content
        return {"mediaType": "application/vnd.oci.image." + kind, "digest": "sha256:" + key, "size": len(content)}

    layer = blob("layer.v1.tar", archive({
        "rusty-sando": executable, "etc/ssl/certs/ca-certificates.crt": ca,
        "state": None, "LICENSE": (ROOT / "LICENSE").read_bytes(),
    }))
    config = blob("config.v1+json", encode({
        "architecture": "amd64", "os": "linux",
        "config": {"User": "65532:65532", "Entrypoint": ["/rusty-sando"], "Cmd": ["replay"],
                   "Env": ["STATE_DIR=/state", "SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt"],
                   "WorkingDir": "/", "Labels": {"org.opencontainers.image.version": VERSION}},
        "rootfs": {"type": "layers", "diff_ids": [layer["digest"]]},
    }))
    manifest = blob("manifest.v1+json", encode({
        "schemaVersion": 2, "mediaType": "application/vnd.oci.image.manifest.v1+json",
        "config": config, "layers": [layer],
    }))
    manifest["annotations"] = {"org.opencontainers.image.ref.name": "rusty-sando:" + VERSION}
    files["index.json"] = encode({"schemaVersion": 2, "manifests": [manifest]})
    return archive(files), manifest["digest"]


def sbom(binary_hash, image_digest):
    metadata = json.loads(cargo("metadata", "--format-version", "1", "--filter-platform", TARGET))
    tree = cargo("tree", "--target", TARGET, "-p", "rusty-sando", "--prefix", "none",
                 "--format", "{p}", "--edges", "normal,build")
    resolved = {tuple(line.split()[:2]) for line in tree.splitlines()}
    packages = tomllib.loads((BOT / "Cargo.lock").read_text())["package"]
    checksums = {(p["name"], p["version"]): p["checksum"] for p in packages if "checksum" in p}
    components = []
    for package in metadata["packages"]:
        name, version = package["name"], package["version"]
        if (name, "v" + version) not in resolved or name == "rusty-sando":
            continue
        component = {"type": "library", "name": name, "version": version}
        if (name, version) in checksums:
            component["purl"] = f"pkg:cargo/{name}@{version}"
            component["hashes"] = [{"alg": "SHA-256", "content": checksums[name, version]}]
        if package["license"]:
            component["licenses"] = [{"expression": package["license"].replace("/", " OR ")}]
        components.append(component)
    if len(components) + 1 != len(resolved):
        raise SystemExit("SBOM coverage mismatch")
    components.append({"type": "file", "name": "cacert.pem", "version": "2026-12-03",
                       "hashes": [{"alg": "SHA-256", "content": CA_DIGEST}]})
    return {"bomFormat": "CycloneDX", "specVersion": "1.5", "version": 1,
            "metadata": {"component": {"type": "application", "name": "rusty-sando", "version": VERSION,
                         "hashes": [{"alg": "SHA-256", "content": binary_hash}],
                         "properties": [{"name": "oci:manifest", "value": image_digest}]}},
            "components": components}


if __name__ == "__main__":
    ca = (ROOT / ".tools/ca-certificates.crt").read_bytes()
    if digest(ca) != CA_DIGEST:
        raise SystemExit("Unreviewed CA bundle")
    cargo("build", "--release", "--target", TARGET, "-p", "rusty-sando")
    binary = BOT / "target" / TARGET / "release/rusty-sando"
    if "NEEDED" in subprocess.check_output(["readelf", "-d", binary], text=True):
        raise SystemExit("Package requires a static executable")
    executable = binary.read_bytes()
    data, image_digest = image(executable, ca)
    inventory = sbom(digest(executable), image_digest)
    dest = ROOT / "dist" / f"{VERSION}-{image_digest[7:19]}"
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "rusty-sando").write_bytes(executable)
    (dest / "rusty-sando").chmod(0o755)
    (dest / "image.tar").write_bytes(data)
    (dest / "sbom.cdx.json").write_bytes(encode(inventory))
    (dest / "release.json").write_bytes(encode({
        "version": VERSION, "target": TARGET, "image": image_digest, "config_schema": 1,
        "state_schema": 1, "replay_schema": 1, "rustc": subprocess.check_output(["rustc", "-V"], text=True).strip(),
        "sha256": {name: digest((dest / name).read_bytes()) for name in ["rusty-sando", "image.tar", "sbom.cdx.json"]},
    }))
    print(dest)
