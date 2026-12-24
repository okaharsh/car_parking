"""Unit tests for scripts/check_demo_env.py."""

from __future__ import annotations

import importlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import check_demo_env, start_sanjaya


EXPECTED_JSON_KEYS = {
    "status",
    "python_version",
    "root",
    "missing_modules",
    "missing_files",
}


def _setup_valid_env(monkeypatch, tmp_path: Path) -> tuple[Path, ...]:
    files = (tmp_path / "a.json", tmp_path / "b.html")
    for path in files:
        path.write_text("ok", encoding="utf-8")

    monkeypatch.setattr(check_demo_env, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(check_demo_env, "REQUIRED_FILES", files)
    monkeypatch.setattr(importlib, "import_module", lambda name: object())
    return files


def test_text_mode_ok(monkeypatch, tmp_path: Path, capsys):
    _setup_valid_env(monkeypatch, tmp_path)

    exit_code = check_demo_env.main([])
    captured = capsys.readouterr()

    assert exit_code == 0
    assert captured.err == ""
    expected_python = sys.version.split()[0]
    expected_modules = ",".join(check_demo_env.REQUIRED_MODULES)
    assert captured.out.strip() == (
        f"SANJAYA preflight OK | Python {expected_python} | "
        f"root={tmp_path} | modules={expected_modules}"
    )


def test_json_mode_ok(monkeypatch, tmp_path: Path, capsys):
    _setup_valid_env(monkeypatch, tmp_path)

    exit_code = check_demo_env.main(["--json"])
    captured = capsys.readouterr()

    assert exit_code == 0
    assert captured.err == ""
    payload = json.loads(captured.out)
    assert set(payload.keys()) == EXPECTED_JSON_KEYS
    assert payload == {
        "status": "ok",
        "python_version": sys.version.split()[0],
        "root": str(tmp_path),
        "missing_modules": [],
        "missing_files": [],
    }


def test_missing_file_text_mode_exits_1(monkeypatch, tmp_path: Path, capsys):
    existing = tmp_path / "exists.json"
    existing.write_text("{}", encoding="utf-8")
    missing = tmp_path / "missing.json"

    monkeypatch.setattr(check_demo_env, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(check_demo_env, "REQUIRED_FILES", (existing, missing))
    monkeypatch.setattr(importlib, "import_module", lambda name: object())

    exit_code = check_demo_env.main([])
    captured = capsys.readouterr()

    assert exit_code == 1
    assert captured.out == ""
    assert "Missing project files:" in captured.err
    assert str(missing) in captured.err


def test_missing_file_json_mode_exits_1(monkeypatch, tmp_path: Path, capsys):
    existing = tmp_path / "exists.json"
    existing.write_text("{}", encoding="utf-8")
    missing = tmp_path / "missing.json"

    monkeypatch.setattr(check_demo_env, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(check_demo_env, "REQUIRED_FILES", (existing, missing))
    monkeypatch.setattr(importlib, "import_module", lambda name: object())

    exit_code = check_demo_env.main(["--json"])
    captured = capsys.readouterr()

    assert exit_code == 1
    assert captured.err == ""
    payload = json.loads(captured.out)
    assert set(payload.keys()) == EXPECTED_JSON_KEYS
    assert payload == {
        "status": "error",
        "python_version": sys.version.split()[0],
        "root": str(tmp_path),
        "missing_modules": [],
        "missing_files": [str(missing)],
    }


def test_missing_module_json_mode_exits_1(monkeypatch, tmp_path: Path, capsys):
    files = (tmp_path / "a.json",)
    files[0].write_text("ok", encoding="utf-8")

    def fake_import(name: str):
        if name == "sgp4":
            raise ModuleNotFoundError("No module named 'sgp4'")
        return object()

    monkeypatch.setattr(check_demo_env, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(check_demo_env, "REQUIRED_FILES", files)
    monkeypatch.setattr(importlib, "import_module", fake_import)

    exit_code = check_demo_env.main(["--json"])
    captured = capsys.readouterr()

    assert exit_code == 1
    assert captured.err == ""
    payload = json.loads(captured.out)
    assert set(payload.keys()) == EXPECTED_JSON_KEYS
    assert payload["status"] == "error"
    assert payload["missing_modules"] == ["sgp4: No module named 'sgp4'"]
    assert payload["missing_files"] == []


def test_reads_sys_argv_when_no_argv_passed(monkeypatch, tmp_path: Path, capsys):
    _setup_valid_env(monkeypatch, tmp_path)
    monkeypatch.setattr(sys, "argv", ["check_demo_env.py", "--json"])

    exit_code = check_demo_env.main()
    captured = capsys.readouterr()

    assert exit_code == 0
    assert captured.err == ""
    payload = json.loads(captured.out)
    assert payload["status"] == "ok"
    assert payload["root"] == str(tmp_path)


def test_required_files_covers_offline_vendor_and_reference_assets():
    rel_paths = {
        path.relative_to(check_demo_env.PROJECT_ROOT).as_posix()
        for path in check_demo_env.REQUIRED_FILES
    }
    expected = {
        "data/omm_catalogue.json",
        "data/conjunction_events.json",
        "data/retasking_reference_pair.json",
        "frontend/index.html",
        "frontend/assets/earth/earth.glb",
        "frontend/vendor/three/build/three.module.js",
        "frontend/vendor/satellite.js/dist/satellite.es.js",
        "frontend/vendor/fonts/fonts.css",
        "backend/main.py",
    }
    assert expected.issubset(rel_paths)


def test_start_sanjaya_parse_args_defaults_and_flags(monkeypatch):
    monkeypatch.delenv("SANJAYA_HOST", raising=False)
    monkeypatch.delenv("SANJAYA_PORT", raising=False)

    defaults = start_sanjaya.parse_args([])
    assert defaults.host == "127.0.0.1"
    assert defaults.port == 8765
    assert defaults.open is False
    assert defaults.skip_check is False
    assert defaults.check_only is False
    assert defaults.json_check is False

    custom = start_sanjaya.parse_args(
        ["--host", "0.0.0.0", "--port", "65535", "--open", "--skip-check", "--check-only", "--json-check"]
    )
    assert custom.host == "0.0.0.0"
    assert custom.port == 65535
    assert custom.open is True
    assert custom.skip_check is True
    assert custom.check_only is True
    assert custom.json_check is True

    min_port = start_sanjaya.parse_args(["--port", "1"])
    assert min_port.port == 1


@pytest.mark.parametrize("bad_port", ["0", "-1", "65536", "notanumber"])
def test_start_sanjaya_parse_args_rejects_out_of_range_port(bad_port, capsys):
    with pytest.raises(SystemExit) as exc_info:
        start_sanjaya.parse_args(["--port", bad_port])
    assert exc_info.value.code == 2
    assert capsys.readouterr().err != ""


def test_start_sanjaya_parse_args_env_port_bounds(monkeypatch):
    monkeypatch.setenv("SANJAYA_PORT", "70000")
    with pytest.raises(SystemExit) as exc_info:
        start_sanjaya.parse_args([])
    assert exc_info.value.code == 2

    # Explicit valid --port overrides invalid SANJAYA_PORT.
    args = start_sanjaya.parse_args(["--port", "9001"])
    assert args.port == 9001


def test_start_sanjaya_json_check_forwards_json_only_with_check_only(monkeypatch, tmp_path: Path):
    calls: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(start_sanjaya, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(start_sanjaya, "_resolve_python", lambda: "python-test")
    monkeypatch.setattr(subprocess, "run", fake_run)

    assert start_sanjaya.main(["--check-only", "--json-check"]) == 0
    assert calls == [["python-test", str(tmp_path / "scripts" / "check_demo_env.py"), "--json"]]

    calls.clear()
    assert start_sanjaya.main(["--check-only"]) == 0
    assert calls == [["python-test", str(tmp_path / "scripts" / "check_demo_env.py")]]

    calls.clear()
    assert start_sanjaya.main(["--json-check"]) == 0
    assert calls == [
        ["python-test", str(tmp_path / "scripts" / "check_demo_env.py")],
        ["python-test", "-m", "backend.main"],
    ]


def test_start_sanjaya_resolve_python(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(start_sanjaya, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(sys, "executable", "/usr/bin/python3")

    # Active venv: returns sys.executable directly.
    monkeypatch.setattr(sys, "prefix", "/tmp/venv")
    monkeypatch.setattr(sys, "base_prefix", "/usr")
    assert start_sanjaya._resolve_python() == "/usr/bin/python3"

    # Non-venv: prefers .venv/Scripts/python.exe, then .venv/bin/python, then sys.executable.
    monkeypatch.setattr(sys, "prefix", "/usr")
    assert start_sanjaya._resolve_python() == "/usr/bin/python3"

    posix_py = tmp_path / ".venv" / "bin" / "python"
    posix_py.parent.mkdir(parents=True, exist_ok=True)
    posix_py.write_text("", encoding="utf-8")
    assert start_sanjaya._resolve_python() == str(posix_py)

    win_py = tmp_path / ".venv" / "Scripts" / "python.exe"
    win_py.parent.mkdir(parents=True, exist_ok=True)
    win_py.write_text("", encoding="utf-8")
    assert start_sanjaya._resolve_python() == str(win_py)
