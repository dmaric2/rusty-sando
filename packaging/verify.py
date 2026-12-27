#!/usr/bin/env python3
"""Verify the release directory and its single-layer OCI image without executing it."""
import argparse
from io import BytesIO
import json
from pathlib import Path
import sys
import tarfile
import tomllib

import build

FILES = {"rusty-sando", "image.tar", "sbom.cdx.json"}
CA = "etc/ssl/certs/ca-certificates.crt"
OCI = "application/vnd.oci.image."


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def members(raw):
    """Read only the small, uncompressed tar format emitted by the builder."""
    files = {}
    with tarfile.open(fileobj=BytesIO(raw), mode="r:") as archive:
        for item in archive:
            require(len(files) < 5 and item.name not in files, "extra or duplicate tar entry")
            if item.name == "state":
                require(item.isdir() and (item.uid, item.gid, item.mode) == (65532, 65532, 0o750),
                        "wrong state permissions")
                files[item.name] = None
            else:
                mode = 0o555 if item.name == "rusty-sando" else 0o444
                require(item.type == tarfile.REGTYPE and 0 <= item.size <= len(raw)
                        and (item.uid, item.gid, item.mode) == (0, 0, mode), "unexpected tar entry or permissions")
                files[item.name] = archive.extractfile(item).read()
    require(build.archive(files) == raw, "noncanonical archive or trailing content")
    return files


def check_image(raw, manifest_digest, binary):
    files = members(raw)

    def blob(ref, kind):
        require(ref["mediaType"] == OCI + kind, "wrong OCI media type")
        key = ref["digest"].removeprefix("sha256:")
        data = files.pop("blobs/sha256/" + key)
        require(ref["size"] == len(data) and ref["digest"] == "sha256:" + build.digest(data),
                "OCI blob size or digest mismatch")
        return data

    require(json.loads(files.pop("oci-layout")) == {"imageLayoutVersion": "1.0.0"}, "unknown OCI layout")
    index = json.loads(files.pop("index.json"))
    ref, = index["manifests"]
    require(index["schemaVersion"] == 2 and ref["digest"] == manifest_digest, "wrong OCI manifest")
    manifest = json.loads(blob(ref, "manifest.v1+json"))
    require(manifest["schemaVersion"] == 2 and manifest["mediaType"] == ref["mediaType"], "wrong manifest type")
    layer, = manifest["layers"]
    config = json.loads(blob(manifest["config"], "config.v1+json"))
    require(config["os"] == "linux" and config["architecture"] == "amd64"
            and config["rootfs"] == {"type": "layers", "diff_ids": [layer["digest"]]}, "wrong OCI rootfs")
    require(config["config"] == {
        "User": "65532:65532", "WorkingDir": "/", "Entrypoint": ["/rusty-sando"], "Cmd": ["replay"],
        "Env": ["STATE_DIR=/state", "SSL_CERT_FILE=/" + CA],
        "Labels": {"org.opencontainers.image.version": build.VERSION},
    }, "unexpected OCI runtime configuration")
    root = members(blob(layer, "layer.v1.tar"))
    require(not files and root.keys() == {"state", "rusty-sando", CA, "LICENSE"}, "unexpected image content")
    require(root["rusty-sando"] == binary, "image executable differs from standalone binary")
    require(build.digest(root[CA]) == build.CA_DIGEST, "wrong CA bundle")
    require(root["LICENSE"] == (build.ROOT / "LICENSE").read_bytes(), "wrong license")


def verify(directory, expected):
    require({p.name for p in directory.iterdir()} == FILES | {"release.json"}, "unexpected package files")
    for path in directory.iterdir():
        require(not path.is_symlink() and path.is_file(), "expected regular package files")
    release = directory / "release.json"
    record = json.loads(release.read_bytes())
    if expected is not None:
        require(not expected.samefile(release), "supply an independently reviewed release record")
        require(record == json.loads(expected.read_bytes()), "package differs from reviewed release")
    channel = tomllib.loads((build.ROOT / "rust-toolchain.toml").read_text())["toolchain"]["channel"]
    require(record["version"] == build.VERSION and record["target"] == build.TARGET
            and record["rustc"].startswith(f"rustc {channel} ")
            and all(record[k] == 1 for k in ("config_schema", "state_schema", "replay_schema")),
            "wrong version, target, toolchain or schema")
    data = {name: (directory / name).read_bytes() for name in FILES}
    checksums = {name: build.digest(content) for name, content in data.items()}
    require(checksums == record["sha256"], "package file digest mismatch")
    check_image(data["image.tar"], record["image"], data["rusty-sando"])
    inventory = json.loads(data["sbom.cdx.json"])
    binary = checksums["rusty-sando"]
    app = inventory["metadata"]["component"]
    require(inventory["bomFormat"] == "CycloneDX" and inventory["specVersion"] == "1.5"
            and app["name"] == "rusty-sando" and app["version"] == build.VERSION
            and app["hashes"] == [{"alg": "SHA-256", "content": binary}]
            and app["properties"] == [{"name": "oci:manifest", "value": record["image"]}],
            "SBOM does not identify this package")
    if expected is None:
        require(inventory == build.sbom(binary, record["image"]), "SBOM differs from locked build graph")
    return dict(verification="reviewed-release" if expected else "build-consistency",
                binary_sha256=binary, image=record["image"], components=len(inventory["components"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--expected", type=Path, help="trusted release.json from a separate review")
    mode.add_argument("--from-build", action="store_true", help="compare a fresh build with offline Cargo metadata")
    args = parser.parse_args()
    try:
        print(json.dumps(verify(args.directory, args.expected), sort_keys=True))
    except (OSError, ValueError, TypeError, KeyError, AttributeError, tarfile.TarError) as error:
        sys.exit(f"Package verification failed: {error}")
