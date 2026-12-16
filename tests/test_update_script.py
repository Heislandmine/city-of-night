"""deploy/update.sh でコードを更新しても、Piの編集内容を失わずに退避・復旧できる（#87）。

サンプルの複製をコミットした一時リポジトリをPiに見立て、一時的なbareリポジトリを upstream にする。
sudo・uv・curl・journalctl はテスト用の偽コマンドに差し替え、呼ばれた内容を記録する。
"""

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from .content import ROOT, SAMPLE

STUBS = ("sudo", "uv", "curl", "journalctl")


def _bash() -> str:
    """Gitに付属するbashを優先する（WindowsではWSLのbashを避ける）。

    Git の bin/bash.exe はPATHの先頭に /mingw64/bin を足し偽コマンドより実物の curl を
    先に見つけるため、PATHを変えない usr/bin/bash.exe を使う。
    """
    if sys.platform == "win32":
        git = shutil.which("git")
        assert git is not None
        for parent in Path(git).resolve().parents:
            candidate = parent / "usr" / "bin" / "bash.exe"
            if candidate.exists():
                return str(candidate)
    bash = shutil.which("bash")
    assert bash is not None
    return bash


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


@dataclass
class Setup:
    """Pi（pi）、PCでの開発（dev）、upstream（bare）の3つのリポジトリと偽コマンドの記録。"""

    pi: Path
    dev: Path
    stubs: Path
    log: Path
    backups: Path

    def push_from_dev(self, path: str, text: str) -> str:
        """PCで path を書き換えてコミットし、upstream へ送る。新しいコミットIDを返す。"""
        _write(self.dev / path, text)
        _git(self.dev, "add", path)
        _git(self.dev, "commit", "-q", "-m", f"{path} を変更")
        _git(self.dev, "push", "-q")
        return _git(self.dev, "rev-parse", "HEAD").strip()

    def head(self) -> str:
        return _git(self.pi, "rev-parse", "HEAD").strip()

    def status(self) -> str:
        return _git(self.pi, "status", "--porcelain")

    def calls(self) -> str:
        return self.log.read_text(encoding="utf-8") if self.log.exists() else ""

    def run(self, answer: str = "y") -> subprocess.CompletedProcess[str]:
        env = os.environ | {
            "PATH": f"{self.stubs}{os.pathsep}{os.environ['PATH']}",
            "CITY_OF_NIGHT_BACKUP_DIR": str(self.backups),
            "STUB_LOG": str(self.log),
        }
        # テキストモードではWindowsで改行が \r\n になり、read が "y\r" を受け取るためバイト列で渡す
        result = subprocess.run(
            [_bash(), "deploy/update.sh"],
            cwd=self.pi,
            input=f"{answer}\n".encode(),
            capture_output=True,
            env=env,
            check=False,
        )
        return subprocess.CompletedProcess(
            result.args,
            result.returncode,
            result.stdout.decode("utf-8"),
            result.stderr.decode("utf-8"),
        )


def _configure(repo: Path) -> None:
    _git(repo, "config", "user.name", "test")
    _git(repo, "config", "user.email", "test@example.invalid")
    _git(repo, "config", "core.autocrlf", "false")


def _setup(tmp_path: Path) -> Setup:
    bare = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(bare))
    dev = tmp_path / "dev"
    shutil.copytree(SAMPLE, dev / "content")
    script = (ROOT / "deploy" / "update.sh").read_bytes().replace(b"\r\n", b"\n")
    (dev / "deploy").mkdir()
    (dev / "deploy" / "update.sh").write_bytes(script)
    _write(dev / "README.md", "試験用\n")
    _git(tmp_path, "init", "-q", "-b", "main", str(dev))
    _configure(dev)
    _git(dev, "add", ".")
    _git(dev, "commit", "-q", "-m", "初期")
    _git(dev, "remote", "add", "origin", str(bare))
    _git(dev, "push", "-q", "-u", "origin", "main")
    pi = tmp_path / "pi"
    _git(tmp_path, "clone", "-q", "-c", "core.autocrlf=false", str(bare), str(pi))
    _configure(pi)
    stubs = tmp_path / "stubs"
    log = tmp_path / "calls.log"
    for name in STUBS:
        _write(stubs / name, f'#!/usr/bin/env bash\necho "{name} $*" >> "$STUB_LOG"\n')
        (stubs / name).chmod(0o755)
    return Setup(pi, dev, stubs, log, tmp_path / "backups")


def test_更新で取り込む変更と重ならない未公開の編集は残り再起動する(
    tmp_path: Path,
) -> None:
    setup = _setup(tmp_path)
    latest = setup.push_from_dev("README.md", "更新済み\n")
    edited = setup.pi / "content" / "dialogue" / "akari.json"
    _write(edited, '{"edited": true}\n')

    result = setup.run()

    assert result.returncode == 0, result.stdout + result.stderr
    assert "更新が完了しました。" in result.stdout
    assert setup.head() == latest
    assert edited.read_text(encoding="utf-8") == '{"edited": true}\n'
    assert "sudo systemctl restart" in setup.calls()


def test_取消すとブランチも作業ツリーも変わらず再起動しない(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    before = setup.head()
    setup.push_from_dev("README.md", "更新済み\n")
    _write(setup.pi / "content" / "dialogue" / "akari.json", '{"edited": true}\n')
    status = setup.status()

    result = setup.run("n")

    assert result.returncode == 0
    assert "更新を中止しました。" in result.stdout
    assert setup.head() == before
    assert setup.status() == status
    assert setup.calls() == ""
    assert not setup.backups.exists()


def test_取り込む変更と重なる編集は退避して何も変えずに止める(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    before = setup.head()
    setup.push_from_dev("content/dialogue/akari.json", '{"from": "pc"}\n')
    edited = setup.pi / "content" / "dialogue" / "akari.json"
    _write(edited, '{"from": "pi"}\n')

    result = setup.run()

    assert result.returncode != 0
    assert setup.head() == before
    assert edited.read_text(encoding="utf-8") == '{"from": "pi"}\n'
    assert "restart" not in setup.calls()
    [backup] = setup.backups.iterdir()
    saved = backup / "content" / "dialogue" / "akari.json"
    assert saved.read_text(encoding="utf-8") == '{"from": "pi"}\n'
    assert '+{"from": "pi"}' in (backup / "changes.diff").read_text(encoding="utf-8")
    output = result.stdout + result.stderr
    assert "content/dialogue/akari.json" in output
    assert str(backup.name) in output
    assert "git restore -- content/dialogue/akari.json" in output


def test_取り込む新規ファイルと重なる未登録のファイルも退避して止める(
    tmp_path: Path,
) -> None:
    setup = _setup(tmp_path)
    before = setup.head()
    setup.push_from_dev("content/characters/haru.json", '{"from": "pc"}\n')
    created = setup.pi / "content" / "characters" / "haru.json"
    _write(created, '{"from": "pi"}\n')

    result = setup.run()

    assert result.returncode != 0
    assert setup.head() == before
    assert created.read_text(encoding="utf-8") == '{"from": "pi"}\n'
    assert "restart" not in setup.calls()
    [backup] = setup.backups.iterdir()
    saved = backup / "content" / "characters" / "haru.json"
    assert saved.read_text(encoding="utf-8") == '{"from": "pi"}\n'
    assert '+{"from": "pi"}' in (backup / "changes.diff").read_text(encoding="utf-8")
    assert "rm -- content/characters/haru.json" in result.stderr


def test_未送信のコミットと取り込む変更が分岐していれば何も変えずに再送信を案内する(
    tmp_path: Path,
) -> None:
    setup = _setup(tmp_path)
    setup.push_from_dev("README.md", "更新済み\n")
    _write(setup.pi / "content" / "requests.json", '{"from": "pi"}\n')
    _git(setup.pi, "commit", "-q", "-am", "Webエディターから公開：依頼")
    before = setup.head()

    result = setup.run()

    assert result.returncode != 0
    assert setup.head() == before
    assert setup.status() == ""
    assert "restart" not in setup.calls()
    assert not setup.backups.exists()
    assert "未送信のコミットが 1 件" in result.stdout
    assert "再送信" in result.stderr


def test_未送信のコミットがあっても取り込む変更がなければ警告して続ける(
    tmp_path: Path,
) -> None:
    setup = _setup(tmp_path)
    _write(setup.pi / "content" / "requests.json", '{"from": "pi"}\n')
    _git(setup.pi, "commit", "-q", "-am", "Webエディターから公開：依頼")
    before = setup.head()

    result = setup.run()

    assert result.returncode == 0, result.stdout + result.stderr
    assert setup.head() == before
    assert "未送信のコミットが 1 件" in result.stdout
    assert "sudo systemctl restart" in setup.calls()


def test_退避後に案内どおり戻して再実行すると更新でき退避した編集は残る(
    tmp_path: Path,
) -> None:
    setup = _setup(tmp_path)
    latest = setup.push_from_dev("content/dialogue/akari.json", '{"from": "pc"}\n')
    edited = setup.pi / "content" / "dialogue" / "akari.json"
    _write(edited, '{"from": "pi"}\n')
    assert setup.run().returncode != 0
    [backup] = setup.backups.iterdir()

    _git(setup.pi, "restore", "--", "content/dialogue/akari.json")
    result = setup.run()

    assert result.returncode == 0, result.stdout + result.stderr
    assert setup.head() == latest
    assert edited.read_text(encoding="utf-8") == '{"from": "pc"}\n'
    saved = backup / "content" / "dialogue" / "akari.json"
    assert saved.read_text(encoding="utf-8") == '{"from": "pi"}\n'
    assert [backup] == list(setup.backups.iterdir())
