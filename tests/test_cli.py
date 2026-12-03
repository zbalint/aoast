from pathlib import Path

import pytest

from helpers import make_repo

from aoast import cli
from aoast.guide import GUIDE
from aoast.scaffold import PACKAGE_DIR


def test_cli_no_arguments_prints_guide(capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main([])
    captured = capsys.readouterr()
    assert code == 0
    assert captured.out == GUIDE
    assert captured.err == ""


def test_cli_init_prints_summary_and_first_message(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    url = "git@github.com:u/demo.git"
    repo = make_repo(tmp_path / "repo", origin=url)

    code = cli.main(["init", str(repo)])
    captured = capsys.readouterr()
    assert code == 0
    assert captured.err == ""

    expected_first_message = (
        (PACKAGE_DIR / "template/first-message.txt")
        .read_text(encoding="utf-8")
        .replace("@@CLONE_URL@@", url)
    )
    created_count = sum(
        1 for p in repo.rglob("*") if p.is_file() and ".git" not in p.relative_to(repo).parts
    )
    expected_out = (
        f"Created {created_count} files in {repo.resolve()}.\n"
        'Commit and push them: git add -A && git commit -m "Add aoast" && git push\n\n'
        f"{expected_first_message}"
    )
    assert captured.out == expected_out


def test_cli_aoast_error_prints_to_stderr_and_returns_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = make_repo(tmp_path / "no-origin", origin=None)

    code = cli.main(["init", str(repo)])
    captured = capsys.readouterr()
    assert code == 1
    assert captured.out == ""
    assert captured.err.startswith("error: ")
    assert "origin" in captured.err


def test_cli_unknown_command_exits_2() -> None:
    with pytest.raises(SystemExit) as exc_info:
        cli.main(["unknown"])
    assert exc_info.value.code == 2
