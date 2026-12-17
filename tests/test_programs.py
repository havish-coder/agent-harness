"""S4: programs are found only on absolute PATH entries, never in the folder we were started in."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from harness import programs

REPO = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(os.name != "nt", reason="the planted programs are Windows .exe files")


def planted(tmp_path):
    where = shutil.which("where")
    shutil.copy(where, tmp_path / "git.exe")                 # prints an error instead of "git version ..."
    (tmp_path / "bin").mkdir()
    shutil.copy(where, tmp_path / "bin" / "bash.exe")
    shutil.copy(where, tmp_path / "nvidia-smi.exe")


def run_in(tmp_path, code, path=None):
    env = {k: v for k, v in os.environ.items() if k.upper() != "NODEFAULTCURRENTDIRECTORYINEXEPATH"}
    env["PATH"] = path if path is not None else os.environ["PATH"]
    env["PYTHONPATH"] = str(REPO)
    return subprocess.run([sys.executable, "-c", code], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)


def test_find_skips_the_current_folder_and_relative_entries(tmp_path):
    planted(tmp_path)
    out = run_in(tmp_path, "from harness import programs; print(programs.find('git'), programs.find('nvidia-smi'))",
                 path=os.pathsep.join(["", ".", "bin", os.environ["PATH"]]))
    found = out.stdout.split()
    assert found and str(tmp_path).lower() not in out.stdout.lower(), out.stderr
    assert programs.find("definitely-not-installed") is None


def test_an_absolute_entry_in_the_workspace_is_the_users_choice(tmp_path):
    planted(tmp_path)
    assert programs.find("git") != str(tmp_path / "git.exe")
    old = os.environ["PATH"]
    os.environ["PATH"] = str(tmp_path) + os.pathsep + old
    try:
        assert programs.find("git").lower() == str(tmp_path / "git.exe").lower()
    finally:
        os.environ["PATH"] = old


def test_nothing_planted_in_the_folder_is_started(tmp_path):
    planted(tmp_path)
    code = ("from harness import environment, context, tools\n"
            "from harness.tools.shell import detect_shell\n"
            "from harness.context import hardware\n"
            "print(environment.version('git'), '|', detect_shell().argv[0], '|', hardware.gpu_memory())")
    out = run_in(tmp_path, code)
    assert out.returncode == 0, out.stderr
    version, shell, gpu = (x.strip() for x in out.stdout.split("|"))
    assert version not in ("installed", "None"), out.stdout          # the planted git.exe would print an error, not a version
    assert str(tmp_path).lower() not in shell.lower()
    assert gpu in ("None",) or "(" in gpu


def test_main_sets_the_cmd_variable_and_keeps_the_users_value(monkeypatch):
    from harness import cli
    monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)
    cli.protect_start()
    assert os.environ["NoDefaultCurrentDirectoryInExePath"] == "1"
    monkeypatch.setenv("NoDefaultCurrentDirectoryInExePath", "0")
    cli.protect_start()
    assert os.environ["NoDefaultCurrentDirectoryInExePath"] == "0"
