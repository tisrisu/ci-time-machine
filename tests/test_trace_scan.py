import codecs
import importlib.util
import subprocess
import sys
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "trace_scan", Path(__file__).parents[1] / "scripts" / "trace_scan.py"
)
assert _spec and _spec.loader
trace_scan = importlib.util.module_from_spec(_spec)
sys.modules["trace_scan"] = trace_scan
_spec.loader.exec_module(trace_scan)

BAD = codecs.decode("Pb-Nhguberq-Ol: fbzrbar", "rot13")


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def make_repo(tmp_path: Path) -> Path:
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.email", "t@example.com")
    git(tmp_path, "config", "user.name", "t")
    (tmp_path / "ok.py").write_text("x = 1\n")
    (tmp_path / "blob.bin").write_bytes(b"\0" + BAD.encode())
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "start")
    return tmp_path


def test_clean_repo(tmp_path: Path) -> None:
    assert trace_scan.scan_repo(make_repo(tmp_path)) == []


def test_file_hit(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    (repo / "notes.md").write_text(f"hello\n{BAD}\n")
    git(repo, "add", "notes.md")
    assert trace_scan.scan_repo(repo) == [f"notes.md:2: {BAD}"]


def test_untracked_file_ignored(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    (repo / "scratch.txt").write_text(BAD)
    assert trace_scan.scan_repo(repo) == []


def test_commit_message_hit(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    git(repo, "commit", "-q", "--allow-empty", "-m", f"change\n\n{BAD}")
    hits = trace_scan.scan_repo(repo)
    assert len(hits) == 1 and hits[0].startswith("commit messages:")


def test_empty_repo(tmp_path: Path) -> None:
    git(tmp_path, "init", "-q")
    assert trace_scan.scan_repo(tmp_path) == []
