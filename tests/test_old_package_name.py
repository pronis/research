"""`hai_research` is the old name of `research`: configs on every box still import it."""

import subprocess
import sys
import textwrap
from pathlib import Path

SRC = str(Path(__file__).resolve().parents[1] / "src")


def run(code: str) -> subprocess.CompletedProcess:
    # Fresh interpreter: import order is the point, and this process already imported the new name.
    return subprocess.run(
        [sys.executable, "-W", "error", "-c", textwrap.dedent(code)],
        capture_output=True, text=True, check=False, env={"PYTHONPATH": SRC},
    )


def test_old_plugin_module_is_the_new_one():
    done = run("""
        import hai_research.plugin as old
        import research.plugin as new
        assert old is new
        assert new.__spec__.name == "research.plugin", new.__spec__.name
        import hai_research, research
        assert hai_research is research
        from hai_research.scientist.gaps import find_gaps
        import research.scientist.gaps as g
        assert find_gaps is g.find_gaps
    """)
    assert done.returncode == 0, done.stderr


def test_patching_the_old_path_changes_the_new_module():
    done = run("""
        from unittest import mock
        import research.plugin as new
        with mock.patch("hai_research.plugin.lent_argv", lambda q, d: ["patched"]):
            assert new.lent_argv("q", "normal") == ["patched"]
        assert new.lent_argv("q", "normal") != ["patched"]
    """)
    assert done.returncode == 0, done.stderr


def test_old_module_name_runs_the_new_main():
    def help_of(module: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, "-m", module, "--help"],
            capture_output=True, text=True, check=False, env={"PYTHONPATH": SRC},
        )

    old, new = help_of("hai_research.scientist"), help_of("research.scientist")
    assert new.returncode == 0 and new.stdout, new.stderr
    assert (old.returncode, old.stdout) == (new.returncode, new.stdout), old.stderr


def test_importing_the_old_name_warns_nothing():
    done = run("import hai_research")
    assert done.returncode == 0, done.stderr


def test_research_is_this_repos_package():
    # The plain name is also a folder in the composition root: rule out a namespace package.
    done = subprocess.run(
        [sys.executable, "-c", "import research; print(research.__file__)"],
        capture_output=True, text=True, check=False, env={"PYTHONPATH": SRC},
    )
    assert done.returncode == 0, done.stderr
    assert Path(done.stdout.strip()).resolve().parent == (Path(SRC) / "research").resolve()
