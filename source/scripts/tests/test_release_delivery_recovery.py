"""Safety checks for final-ZIP recovery; use isolated project-local fixtures."""

import hashlib
import importlib.util
import json
import stat
import zipfile
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "release_recovery", Path(__file__).resolve().parents[1] / "recover_release_delivery.py"
)
recovery = importlib.util.module_from_spec(spec)
spec.loader.exec_module(recovery)


def payload(root, status="engineering_verified"):
    directory = root / ".runtime/release-staging/fixture"
    directory.mkdir(parents=True)
    manifest = {
        "source_hash": recovery.SOURCE,
        "status": status,
        "platforms": ["windows", "linux"],
        "model_packages": 72,
        "credentials_included": False,
        "user_database_included": False,
    }
    data = json.dumps(manifest).encode()
    (directory / "release-manifest.json").write_bytes(data)
    (directory / "release-manifest.sha256").write_text(hashlib.sha256(data).hexdigest())
    return directory


def test_final_payload_identity_and_path_scope(tmp_path):
    directory = payload(tmp_path)
    assert recovery.checked_payload(tmp_path, directory)["model_packages"] == 72
    with pytest.raises(ValueError, match="direct child"):
        recovery.checked_payload(tmp_path, tmp_path / "outside")


def test_preview_is_never_accepted_as_final(tmp_path):
    with pytest.raises(ValueError, match="current, final"):
        recovery.checked_payload(tmp_path, payload(tmp_path, "incomplete_preview"))


def test_changed_manifest_is_rejected(tmp_path):
    directory = payload(tmp_path)
    (directory / "release-manifest.json").write_text("{}")
    with pytest.raises(ValueError, match="checksum"):
        recovery.checked_payload(tmp_path, directory)


@pytest.mark.parametrize(
    "member",
    ["../escape", "/absolute", "mingjian/../escape", "mingjian/a:stream", "mingjian/./a", "mingjian//a"],
)
def test_all_members_preflight_before_any_extraction(tmp_path, member):
    archive = tmp_path / "bad.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("mingjian/valid.txt", "valid")
        bundle.writestr(member, "unsafe")
    destination = tmp_path / "fresh"
    with pytest.raises(ValueError, match="Unsafe"):
        recovery.extract_fresh(archive, destination)
    assert not destination.exists()


def test_case_collisions_rejected(tmp_path):
    archive = tmp_path / "collision.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("mingjian/A.txt", "a")
        bundle.writestr("mingjian/a.txt", "b")
    with zipfile.ZipFile(archive) as bundle, pytest.raises(ValueError, match="case-colliding"):
        recovery.checked_members(bundle)


def test_symlink_member_rejected(tmp_path):
    archive = tmp_path / "link.zip"
    info = zipfile.ZipInfo("mingjian/link")
    info.create_system = 3
    info.external_attr = (stat.S_IFLNK | 0o777) << 16
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr(info, "../../elsewhere")
    with zipfile.ZipFile(archive) as bundle, pytest.raises(ValueError, match="Unsafe"):
        recovery.checked_members(bundle)


def test_actual_zip_bytes_extracted_to_fresh_root_without_overwriting(tmp_path):
    archive = tmp_path / "final.zip"
    expected = {f"sub{i}/data.bin": bytes([i]) * 8193 for i in range(20)}
    with zipfile.ZipFile(archive, "w") as bundle:
        for name, data in expected.items():
            bundle.writestr("mingjian/" + name, data)
    destination = tmp_path / "fresh"
    restored = recovery.extract_fresh(archive, destination)
    assert all((restored / name).read_bytes() == data for name, data in expected.items())
    with pytest.raises(ValueError, match="completely new"):
        recovery.extract_fresh(archive, destination)
