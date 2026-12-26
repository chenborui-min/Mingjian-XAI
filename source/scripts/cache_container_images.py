"""Fetch official Docker Hub images on Windows, verify blobs and make load archives.

This avoids the host's slower WSL registry connection. No credentials are used.
"""

import argparse
import gzip
import hashlib
import io
import json
import shutil
import tarfile
from pathlib import Path

import httpx
from mingjian.common import atomic_json, file_hash

ACCEPT = ", ".join(
    [
        "application/vnd.oci.image.index.v1+json",
        "application/vnd.docker.distribution.manifest.list.v2+json",
        "application/vnd.oci.image.manifest.v1+json",
        "application/vnd.docker.distribution.manifest.v2+json",
    ]
)


def save_image(image, root):
    name, tag = image.rsplit(":", 1)
    repository = name if "/" in name else "library/" + name
    folder = root / ".runtime/container-images" / image.replace("/", "_").replace(":", "_")
    folder.mkdir(parents=True, exist_ok=True)
    archive = folder.with_suffix(".tar")
    if archive.exists() and (folder / "verified.json").exists():
        check = json.loads((folder / "verified.json").read_text(encoding="utf-8"))
        if file_hash(archive) == check["archive_sha256"]:
            print("Verified cached", image, flush=True)
            return
    with httpx.Client(follow_redirects=True, timeout=120) as client:
        response = client.get(
            "https://auth.docker.io/token",
            params={"service": "registry.docker.io", "scope": f"repository:{repository}:pull"},
        )
        response.raise_for_status()
        headers = {"Authorization": "Bearer " + response.json()["token"], "Accept": ACCEPT}

        def manifest(reference):
            response = client.get(
                f"https://registry-1.docker.io/v2/{repository}/manifests/{reference}", headers=headers
            )
            response.raise_for_status()
            body = response.content
            computed = "sha256:" + hashlib.sha256(body).hexdigest()
            if reference.startswith("sha256:") and computed != reference:
                raise RuntimeError("Manifest digest mismatch")
            return response.json(), computed

        description, manifest_digest = manifest(tag)
        if "manifests" in description:
            platform = next(
                item
                for item in description["manifests"]
                if item.get("platform", {}).get("architecture") == "amd64"
                and item.get("platform", {}).get("os") == "linux"
            )
            description, manifest_digest = manifest(platform["digest"])

        def blob(digest):
            target = folder / digest.replace(":", "_")
            expected = digest.split(":", 1)[1]
            if target.exists() and file_hash(target) == expected:
                return target
            temporary = target.with_suffix(".partial")
            with client.stream(
                "GET", f"https://registry-1.docker.io/v2/{repository}/blobs/{digest}", headers=headers
            ) as response:
                response.raise_for_status()
                with temporary.open("wb") as output:
                    for block in response.iter_bytes():
                        output.write(block)
            if file_hash(temporary) != expected:
                raise RuntimeError("Registry blob digest mismatch")
            temporary.replace(target)
            return target

        config_path = blob(description["config"]["digest"])
        configuration = json.loads(config_path.read_text(encoding="utf-8"))
        layers = []
        for i, item in enumerate(description["layers"]):
            compressed = blob(item["digest"])
            unpacked = compressed.with_suffix(".layer.tar")
            expected = configuration["rootfs"]["diff_ids"][i].split(":", 1)[1]
            if not unpacked.exists() or file_hash(unpacked) != expected:
                source = (
                    gzip.open(compressed, "rb")
                    if item["mediaType"].endswith("gzip")
                    else compressed.open("rb")
                )
                with source, unpacked.open("wb") as output:
                    shutil.copyfileobj(source, output, 1024 * 1024)
            if file_hash(unpacked) != expected:
                raise RuntimeError("Uncompressed layer digest mismatch")
            layers.append(unpacked)
            print(image, "layer", i + 1, "/", len(description["layers"]), flush=True)
        config_name = description["config"]["digest"].split(":", 1)[1] + ".json"
        manifest_bytes = json.dumps(
            [
                {
                    "Config": config_name,
                    "RepoTags": [image],
                    "Layers": [f"{i}/layer.tar" for i in range(len(layers))],
                }
            ]
        ).encode()
        with tarfile.open(archive, "w") as output:
            output.add(config_path, arcname=config_name)
            for i, path in enumerate(layers):
                output.add(path, arcname=f"{i}/layer.tar")
            entry = tarfile.TarInfo("manifest.json")
            entry.size = len(manifest_bytes)
            output.addfile(entry, io.BytesIO(manifest_bytes))
        atomic_json(
            folder / "verified.json",
            {
                "image": image,
                "source": "https://registry-1.docker.io/v2/" + repository,
                "platform": "linux/amd64",
                "manifest_digest": manifest_digest,
                "config_digest": description["config"]["digest"],
                "layers": description["layers"],
                "archive_sha256": file_hash(archive),
            },
        )
        print("Ready", image, archive.stat().st_size, flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("images", nargs="+", help="Official repository:tag references")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    for image in args.images:
        save_image(image, root)


if __name__ == "__main__":
    main()
