"""ゲームに反映済みでまだ公開していない差分を、Gitの HEAD と作業ツリーから集める。

インデックスにも作業ツリーにも書き込まない。差分は選択中のコンテンツディレクトリの中だけを見る。
"""

import difflib
import subprocess
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from .editor import DraftStore

# コミットがまだないリポジトリでは、空のツリーと比べる
_EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
_STATUS = {"A": "追加", "M": "変更", "D": "削除", "T": "変更"}


@dataclass(frozen=True)
class FileChange:
    """コンテンツディレクトリの1ファイルの未公開差分。path はコンテンツディレクトリからの相対パス。

    lines は統合形式の差分の本文（`@@`・`+`・`-`・空白で始まる行）。
    """

    path: str
    status: str
    lines: tuple[str, ...]


@dataclass(frozen=True)
class Changes:
    """未公開差分の一覧と、公開できない理由、確認した差分の識別子。

    digest は基準のコミットと各ファイルの内容から作る SHA-256。Gitで管理されていなければ None。
    """

    files: tuple[FileChange, ...]
    problems: tuple[str, ...]
    digest: str | None


class _GitError(Exception):
    pass


def _git(content_dir: Path, *args: str) -> bytes:
    result = subprocess.run(
        ["git", "-C", str(content_dir), *args], capture_output=True, check=False
    )
    if result.returncode != 0:
        raise _GitError(result.stderr.decode("utf-8", "replace"))
    return result.stdout


def _base(content_dir: Path) -> str:
    try:
        return _git(content_dir, "rev-parse", "--verify", "-q", "HEAD").decode().strip()
    except _GitError:
        return _EMPTY_TREE


def _names(output: bytes) -> list[str]:
    return [name for name in output.decode("utf-8").split("\0") if name]


def _text(data: bytes | None) -> list[str]:
    return [] if data is None else data.decode("utf-8").splitlines()


def unpublished_changes(content_dir: Path, drafts: DraftStore) -> Changes:
    """content_dir のうち、Gitの HEAD から変わったファイル（新規ファイルを含む）の差分を返す。"""
    try:
        _git(content_dir, "rev-parse", "--show-toplevel")
    except _GitError, OSError:
        return Changes((), ("Gitで管理されていないため公開できません",), None)
    base = _base(content_dir)
    fields = _names(
        _git(
            content_dir,
            "diff",
            "--name-status",
            "--no-renames",
            "--relative",
            "-z",
            base,
            "--",
            ".",
        )
    )
    statuses = dict(zip(fields[1::2], fields[0::2], strict=True))
    for path in _names(
        _git(content_dir, "ls-files", "--others", "--exclude-standard", "-z", "--", ".")
    ):
        statuses[path] = "A"
    recorded = drafts.applied_files()
    files: list[FileChange] = []
    problems: list[str] = []
    digest = sha256(base.encode())
    for path in sorted(statuses):
        status = statuses[path]
        old = None if status == "A" else _git(content_dir, "show", f"{base}:./{path}")
        target = content_dir / path
        new = target.read_bytes() if target.is_file() else None
        lines = tuple(
            line.rstrip("\n")
            for line in difflib.unified_diff(_text(old), _text(new), lineterm="")
        )[2:]
        files.append(FileChange(path, _STATUS.get(status[0], "変更"), lines))
        if new is None or recorded.get(path) != sha256(new).hexdigest():
            problems.append(f"{path}：ゲームへの反映以外の変更があります")
        digest.update(path.encode() + b"\0")
        digest.update(sha256(new).digest() if new is not None else b"deleted")
    problems.extend(
        f"{path}：ステージ済みの変更があります"
        for path in _names(
            _git(
                content_dir,
                "diff",
                "--cached",
                "--name-only",
                "--relative",
                "-z",
                base,
                "--",
                ".",
            )
        )
    )
    return Changes(tuple(files), tuple(problems), digest.hexdigest())
