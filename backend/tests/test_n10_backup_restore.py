"""N10: backup/restore scripts, retention and restore-verification docs.

These tests do not need a database. They check the scripts' syntax, the
retention logic (run directly with --prune-only), the read-only backup
verification mode of restore.sh, and the required documentation.
"""
import gzip
import hashlib
import io
import os
import subprocess
import tarfile
from pathlib import Path

import pytest


def _find_repo_file(relative: str) -> Path:
    """Locate a repo-root file in local and flat-container layouts (see N9 test)."""
    here = Path(__file__).resolve()
    for base in [here] + list(here.parents):
        candidate = base / relative
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(relative)


def test_scripts_are_executable_and_parse():
    for name in (
        "scripts/backup.sh",
        "scripts/restore.sh",
        "scripts/restore_drill.sh",
        "scripts/scheduled_restore_drill.sh",
    ):
        path = _find_repo_file(name)
        assert os.access(path, os.X_OK), f"{name} must be executable"
        result = subprocess.run(
            ["bash", "-n", str(path)], capture_output=True, text=True
        )
        assert result.returncode == 0, f"{name} syntax error: {result.stderr}"


def test_backup_script_has_required_steps():
    script = _find_repo_file("scripts/backup.sh").read_text()
    for expected in (
        "pg_dump",
        "uploads.tar.gz",
        "backend_data.tar.gz",
        "MANIFEST.sha256",
        "BACKUP_RETENTION_DAYS",
        "--prune-only",
        "docker compose",
        "chmod 600",
        "plain-text secrets",
        "Encrypt off-site copies",
        "BACKUP_ENCRYPTION",
        "BACKUP_AGE_RECIPIENT",
        "BACKUP_ENCRYPTION_PASSPHRASE_FILE",
        "BACKUP_OFFSITE_TARGET",
        "BACKUP_OFFSITE_TOOL",
        "BACKUP_OFFSITE_ALLOW_UNENCRYPTED",
        "age -r",
        "openssl enc -aes-256-cbc",
        "rclone copyto",
        "rsync -a",
    ):
        assert expected in script


def test_restore_script_requires_confirmation_and_verifies():
    script = _find_repo_file("scripts/restore.sh").read_text()
    for expected in (
        "MANIFEST.sha256",
        "sha256sum -c",
        "--check",
        "--yes",
        "DROP DATABASE IF EXISTS",
        "ON_ERROR_STOP=1",
        "uploads.tar.gz",
        "backend_data.tar.gz",
    ):
        assert expected in script


def test_restore_drill_script_uses_scratch_database_and_temp_files():
    script = _find_repo_file("scripts/restore_drill.sh").read_text()
    for expected in (
        "restore.sh",
        "--check",
        "workflow_db_restore_drill_",
        "CREATE DATABASE",
        "DROP DATABASE IF EXISTS",
        "WITH (FORCE)",
        "ON_ERROR_STOP=1",
        "database.sql.gz",
        "uploads.tar.gz",
        "backend_data.tar.gz",
        "alembic_version",
        "Restore drill PASSED",
        "mktemp -d",
    ):
        assert expected in script, f"restore_drill.sh must contain {expected!r}"
    # The drill must not stop services or write into live application paths.
    assert "compose stop" not in script
    assert "/app/uploads" not in script
    assert "/app/backend_data" not in script
    assert "--yes" not in script


def test_restore_drill_checks_backup_before_any_docker_call(tmp_path):
    drill_script = _find_repo_file("scripts/restore_drill.sh")
    backup = tmp_path / "backup_bad"
    _make_fake_backup(backup)
    (backup / "uploads.tar.gz").write_bytes(b"not a tarball")
    shim_dir = tmp_path / "bin"
    shim_dir.mkdir()
    shim = shim_dir / "docker"
    shim.write_text("#!/bin/sh\necho docker-called >&2\nexit 99\n")
    shim.chmod(0o755)
    env = dict(os.environ, PATH=f"{shim_dir}:{os.environ['PATH']}")
    result = subprocess.run(
        ["bash", str(drill_script), str(backup)],
        capture_output=True, text=True, env=env,
    )
    assert result.returncode != 0
    assert "docker-called" not in result.stderr


def test_restore_drill_requires_backup_and_safe_drill_name(tmp_path):
    drill_script = _find_repo_file("scripts/restore_drill.sh")
    result = subprocess.run(
        ["bash", str(drill_script)], capture_output=True, text=True,
    )
    assert result.returncode == 2
    assert "Usage:" in result.stderr

    backup = tmp_path / "backup_ok"
    _make_fake_backup(backup)
    env = dict(os.environ, DRILL_DB_NAME="workflow_db")
    result = subprocess.run(
        ["bash", str(drill_script), str(backup)],
        capture_output=True, text=True, env=env,
    )
    assert result.returncode == 2
    assert "workflow_db_restore_drill_" in result.stderr


def test_prune_only_deletes_only_old_backups(tmp_path):
    backup_script = _find_repo_file("scripts/backup.sh")
    old = tmp_path / "backup_old"
    new = tmp_path / "backup_new"
    unrelated = tmp_path / "keep_me"
    for d in (old, new, unrelated):
        d.mkdir()
        (d / "file.txt").write_text("x")

    old_time = 40 * 24 * 60 * 60
    os.utime(old, (old.stat().st_atime - old_time, old.stat().st_mtime - old_time))
    os.utime(unrelated, (unrelated.stat().st_atime - old_time, unrelated.stat().st_mtime - old_time))

    env = dict(os.environ, BACKUP_DIR=str(tmp_path), BACKUP_RETENTION_DAYS="30")
    result = subprocess.run(
        ["bash", str(backup_script), "--prune-only"],
        capture_output=True, text=True, env=env,
    )
    assert result.returncode == 0, result.stderr
    assert not old.exists(), "old backup should be pruned"
    assert new.exists(), "recent backup must be kept"
    assert unrelated.exists(), "non-backup directories must be kept"


def test_prune_only_keeps_all_within_retention(tmp_path):
    backup_script = _find_repo_file("scripts/backup.sh")
    recent = tmp_path / "backup_recent"
    recent.mkdir()
    env = dict(os.environ, BACKUP_DIR=str(tmp_path), BACKUP_RETENTION_DAYS="30")
    result = subprocess.run(
        ["bash", str(backup_script), "--prune-only"],
        capture_output=True, text=True, env=env,
    )
    assert result.returncode == 0, result.stderr
    assert recent.exists()


def test_prune_only_rejects_invalid_retention(tmp_path):
    backup_script = _find_repo_file("scripts/backup.sh")
    env = dict(os.environ, BACKUP_DIR=str(tmp_path), BACKUP_RETENTION_DAYS="abc")
    result = subprocess.run(
        ["bash", str(backup_script), "--prune-only"],
        capture_output=True, text=True, env=env,
    )
    assert result.returncode != 0
    assert "BACKUP_RETENTION_DAYS" in result.stderr


def test_prune_only_removes_old_encrypted_archives(tmp_path):
    backup_script = _find_repo_file("scripts/backup.sh")
    old_file = tmp_path / "backup_20200101_020000.tar.gz.age"
    new_file = tmp_path / "backup_20990101_020000.tar.gz.age"
    for f in (old_file, new_file):
        f.write_text("encrypted")
    old_time = 40 * 24 * 60 * 60
    os.utime(old_file, (old_file.stat().st_atime - old_time, old_file.stat().st_mtime - old_time))
    env = dict(os.environ, BACKUP_DIR=str(tmp_path), BACKUP_RETENTION_DAYS="30")
    result = subprocess.run(
        ["bash", str(backup_script), "--prune-only"],
        capture_output=True, text=True, env=env,
    )
    assert result.returncode == 0, result.stderr
    assert not old_file.exists()
    assert new_file.exists()


def test_backup_preflight_rejects_bad_encryption_before_docker(tmp_path):
    backup_script = _find_repo_file("scripts/backup.sh")
    shim_dir = tmp_path / "bin"
    shim_dir.mkdir()
    shim = shim_dir / "docker"
    shim.write_text("#!/bin/sh\necho docker-called >&2\nexit 99\n")
    shim.chmod(0o755)
    base_env = dict(os.environ, PATH=f"{shim_dir}:{os.environ['PATH']}", BACKUP_DIR=str(tmp_path))

    for extra in (
        {"BACKUP_ENCRYPTION": "age"},
        {"BACKUP_ENCRYPTION": "bogus"},
        {"BACKUP_ENCRYPTION": "openssl", "BACKUP_ENCRYPTION_PASSPHRASE_FILE": str(tmp_path / "missing")},
        {"BACKUP_OFFSITE_TARGET": "host:/backups"},
    ):
        env = dict(base_env, **extra)
        result = subprocess.run(
            ["bash", str(backup_script)], capture_output=True, text=True, env=env,
        )
        assert result.returncode != 0, extra
        assert "docker-called" not in result.stderr, extra


def test_scheduled_restore_drill_helper_picks_latest_backup(tmp_path):
    helper = _find_repo_file("scripts/scheduled_restore_drill.sh")
    for name in ("backup_20260101_020000", "backup_20261231_020000", "other_dir"):
        (tmp_path / name).mkdir()
    env = dict(os.environ, BACKUP_DIR=str(tmp_path))
    result = subprocess.run(
        ["bash", str(helper), "--print-latest"], capture_output=True, text=True, env=env,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().endswith("backup_20261231_020000")


def test_scheduled_restore_drill_helper_fails_without_backups(tmp_path):
    helper = _find_repo_file("scripts/scheduled_restore_drill.sh")
    env = dict(os.environ, BACKUP_DIR=str(tmp_path))
    result = subprocess.run(
        ["bash", str(helper)], capture_output=True, text=True, env=env,
    )
    assert result.returncode != 0
    assert "no backup_* directory" in result.stderr


def _make_fake_backup(directory: Path) -> None:
    directory.mkdir(parents=True)
    (directory / "config").mkdir()
    (directory / "config" / ".env").write_text("SECRET_KEY=x\n")

    dump = gzip.compress(b"--\n-- PostgreSQL database dump\n--\nSELECT 1;\n")
    (directory / "database.sql.gz").write_bytes(dump)

    for name in ("uploads.tar.gz", "backend_data.tar.gz"):
        with tarfile.open(directory / name, "w:gz") as tf:
            data = b"hello"
            info = tarfile.TarInfo("uploads/file.txt")
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))

    manifest_lines = []
    for rel in (
        "database.sql.gz",
        "uploads.tar.gz",
        "backend_data.tar.gz",
        "config/.env",
    ):
        digest = hashlib.sha256((directory / rel).read_bytes()).hexdigest()
        manifest_lines.append(f"{digest}  {rel}\n")
    (directory / "MANIFEST.sha256").write_text("".join(manifest_lines))


def test_restore_check_passes_for_valid_backup(tmp_path):
    restore_script = _find_repo_file("scripts/restore.sh")
    backup = tmp_path / "backup_20261228_020000"
    _make_fake_backup(backup)
    result = subprocess.run(
        ["bash", str(restore_script), str(backup), "--check"],
        capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr + result.stdout
    assert "Backup OK" in result.stdout


def test_restore_check_fails_for_corrupted_backup(tmp_path):
    restore_script = _find_repo_file("scripts/restore.sh")
    backup = tmp_path / "backup_bad"
    _make_fake_backup(backup)
    (backup / "uploads.tar.gz").write_bytes(b"not a tarball")
    result = subprocess.run(
        ["bash", str(restore_script), str(backup), "--check"],
        capture_output=True, text=True,
    )
    assert result.returncode != 0


def test_restore_without_yes_refuses_and_does_not_restore(tmp_path):
    restore_script = _find_repo_file("scripts/restore.sh")
    backup = tmp_path / "backup_ok"
    _make_fake_backup(backup)
    # Put a docker shim on PATH that fails loudly if the script tries to call Docker.
    shim_dir = tmp_path / "bin"
    shim_dir.mkdir()
    shim = shim_dir / "docker"
    shim.write_text("#!/bin/sh\necho docker-called >&2\nexit 99\n")
    shim.chmod(0o755)
    env = dict(os.environ, PATH=f"{shim_dir}:{os.environ['PATH']}")
    result = subprocess.run(
        ["bash", str(restore_script), str(backup)],
        capture_output=True, text=True, env=env,
    )
    assert result.returncode == 2
    assert "--yes" in result.stderr
    assert "docker-called" not in result.stderr


def test_backups_doc_has_scripts_retention_and_checklist():
    doc = _find_repo_file("docs/administration/backups.md").read_text()
    for expected in (
        "scripts/backup.sh",
        "scripts/restore.sh",
        "BACKUP_RETENTION_DAYS",
        "--prune-only",
        "--check",
        "--yes",
        "MANIFEST.sha256",
        "uploads.tar.gz",
        "backend_data.tar.gz",
        "Restore Verification Checklist",
        "- [ ]",
        "Restore Test Log",
        "branding",
        "backend_data",
        "knowledge-base",
        "scripts/restore_drill.sh",
        "Secrets warning",
        "plain text",
        "Encrypt",
        "off-site",
        "scratch database",
        "workflow_db_restore_drill_",
        "Restore drill PASSED",
        "scheduled_restore_drill.sh",
        "BACKUP_ENCRYPTION",
        "BACKUP_OFFSITE_TARGET",
        "BACKUP_OFFSITE_ALLOW_UNENCRYPTED",
        "BACKUP_AGE_RECIPIENT",
    ):
        assert expected in doc, f"backups.md must mention {expected!r}"


def test_production_doc_uses_backup_scripts():
    doc = _find_repo_file("docs/deployment/production.md").read_text()
    assert "scripts/backup.sh" in doc
    assert "scripts/restore.sh" in doc
    assert "(../administration/backups.md)" in doc
