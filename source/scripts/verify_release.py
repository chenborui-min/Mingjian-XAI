"""Verify a release payload using only the Python standard library."""

import argparse
import hashlib
import json
from pathlib import Path


def sha256(path):
    checksum = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(chunk)
    return checksum.hexdigest()


def verify(root):
    root = root.resolve()
    manifest_path = root / "release-manifest.json"
    expected = (root / "release-manifest.sha256").read_text(encoding="ascii").strip()
    if sha256(manifest_path) != expected:
        raise RuntimeError("Release manifest checksum mismatch")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for name, checksum in manifest["payload_files"].items():
        path = (root / name).resolve()
        if not path.is_relative_to(root) or not path.is_file() or sha256(path) != checksum:
            raise RuntimeError("Release file integrity failure: " + name)
    if manifest["credentials_included"] or manifest["user_database_included"]:
        raise RuntimeError("Public payload must not contain accounts or user database")
    print("Verified release files:", len(manifest["payload_files"]), "; status:", manifest["status"])
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path, nargs="?", default=Path(__file__).resolve().parents[1])
    verify(parser.parse_args().root)
