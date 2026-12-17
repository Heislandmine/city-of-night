"""ゲームに反映済みでまだ公開していない差分を、Gitの HEAD と作業ツリーから集め、公開する。

差分を集めるときはインデックスにも作業ツリーにも書き込まない。差分は選択中のコンテンツ
ディレクトリの中だけを見る。公開では一時的なインデックスでコミットを作り、upstream へ送る。
"""

import difflib
import os
import subprocess
import tempfile
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from .editor import DELETED_FILE, DraftStore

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


def _git(content_dir: Path, *args: str, env: dict[str, str] | None = None) -> bytes:
    result = subprocess.run(
        ["git", "-C", str(content_dir), *args],
        capture_output=True,
        check=False,
        env=None if env is None else os.environ | env,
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
        expected = DELETED_FILE if new is None else sha256(new).hexdigest()
        if recorded.get(path) != expected:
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


def _commit(content_dir: Path, changes: Changes, message: str) -> str:
    """変わったファイルだけを基準のコミットに載せたコミットを作り、HEAD を進める。

    一時的なインデックスで作るため、作業中のインデックスにあるステージ済みの作業は含めない。
    コミットした分だけ、作業中のインデックスを新しい HEAD に合わせる。
    """
    base = _base(content_dir)
    top = Path(_git(content_dir, "rev-parse", "--show-toplevel").decode().strip())
    prefix = _git(content_dir, "rev-parse", "--show-prefix").decode().strip()
    with tempfile.TemporaryDirectory() as temp:
        env = {"GIT_INDEX_FILE": str(Path(temp) / "index")}
        if base == _EMPTY_TREE:
            _git(top, "read-tree", "--empty", env=env)
        else:
            _git(top, "read-tree", base, env=env)
        for change in changes.files:
            if (content_dir / change.path).is_file():
                blob = _git(content_dir, "hash-object", "-w", "--", change.path)
                info = f"100644,{blob.decode().strip()},{prefix}{change.path}"
                _git(top, "update-index", "--add", "--cacheinfo", info, env=env)
            else:
                path = prefix + change.path
                _git(top, "update-index", "--force-remove", "--", path, env=env)
        tree = _git(top, "write-tree", env=env).decode().strip()
    parents = [] if base == _EMPTY_TREE else ["-p", base]
    commit = _git(top, "commit-tree", tree, *parents, "-m", message).decode().strip()
    _git(top, "update-ref", "-m", message, "HEAD", commit, base if parents else "")
    _git(content_dir, "reset", "-q", "--", *(change.path for change in changes.files))
    return commit


def _check_ahead(content_dir: Path, drafts: DraftStore) -> None:
    """upstream より先にあるコミットが、公開で作った未送信のコミットだけか確かめる。

    無関係なコミットを送らないよう、それ以外があれば公開しない。
    """
    try:
        ahead = _git(content_dir, "rev-list", "@{upstream}..HEAD").decode().split()
    except _GitError as error:
        raise PublishRefused(
            "送信先（upstream）が設定されていないため公開できません。Piで今のブランチの"
            "upstream を設定してください"
        ) from error
    if not set(ahead) <= set(drafts.unsent()):
        raise PublishRefused(
            "公開以外の未送信のコミットがあります。無関係なコミットを送らないよう公開を"
            "止めました。Piで git log @{upstream}..HEAD を確認してください"
        )


def _upstream(content_dir: Path) -> tuple[str, str]:
    """今のブランチの送信先（リモート名と、送り先のブランチの参照）。"""
    branch = _git(content_dir, "symbolic-ref", "--short", "HEAD").decode().strip()
    remote = _git(content_dir, "config", f"branch.{branch}.remote").decode().strip()
    merge = _git(content_dir, "config", f"branch.{branch}.merge").decode().strip()
    return remote, merge


class PublishRefused(Exception):
    """公開しなかった理由。コミットも送信もしていない。"""

    def __init__(self, message: str, reasons: tuple[str, ...] = ()) -> None:
        super().__init__(message)
        self.reasons = reasons


def publish(content_dir: Path, drafts: DraftStore, digest: str, message: str) -> None:
    """確認した未公開差分をコミットし、今のブランチの upstream へ送る。強制送信はしない。

    digest は確認画面で示した識別子。今の差分の識別子と違えば、再確認を求めて公開しない。
    """
    changes = unpublished_changes(content_dir, drafts)
    if changes.problems:
        raise PublishRefused("公開できません", changes.problems)
    if changes.digest != digest:
        raise PublishRefused("確認した後に差分が変わりました。もう一度確認してください")
    _check_ahead(content_dir, drafts)
    commit = _commit(content_dir, changes, message)
    drafts.set_unsent([*drafts.unsent(), commit])
    push(content_dir, drafts)


class PushFailed(Exception):
    """コミットは残っているが送信できなかった。detail はGitの出力。"""

    def __init__(self, message: str, detail: str = "") -> None:
        super().__init__(message)
        self.detail = detail


def _rebase(top: Path, commits: list[str], onto: str) -> str:
    """commits（古い順）を onto の上に付け替えたコミットを作り、最後のIDを返す。作業ツリーは触らない。

    各コミットで変わったパスだけ、そのコミットの内容に置き換える。
    """
    head = onto
    for commit in commits:
        with tempfile.TemporaryDirectory() as temp:
            env = {"GIT_INDEX_FILE": str(Path(temp) / "index")}
            _git(top, "read-tree", head, env=env)
            for path in _names(
                _git(top, "diff-tree", "-r", "--name-only", "-z", f"{commit}^", commit)
            ):
                try:
                    entry = _git(top, "ls-tree", "-z", commit, "--", path)
                except _GitError:
                    entry = b""
                if entry:
                    mode, kind_blob = entry.decode().split("\t", 1)[0].split(" ", 1)
                    blob = kind_blob.split(" ")[1]
                    info = f"{mode},{blob},{path}"
                    _git(top, "update-index", "--add", "--cacheinfo", info, env=env)
                else:
                    _git(top, "update-index", "--force-remove", "--", path, env=env)
            tree = _git(top, "write-tree", env=env).decode().strip()
        message = _git(top, "log", "-1", "--format=%B", commit).decode()
        head = _git(top, "commit-tree", tree, "-p", head, "-m", message.strip())
        head = head.decode().strip()
    return head


def push(content_dir: Path, drafts: DraftStore) -> None:
    """未送信のコミットを今のブランチの upstream へ送る。新しいコミットは作らない。

    リモートが先に進んでいて拒否されたら取り込み直す。リモートの新しい変更がコンテンツ内だけで、
    公開するファイルと重ならなければ、未送信のコミットをリモートの先頭へ付け替えて送り、Piの
    ブランチもそこへ進める。
    """
    _check_ahead(content_dir, drafts)
    remote, merge = _upstream(content_dir)
    try:
        _git(content_dir, "push", "--quiet", remote, f"HEAD:{merge}")
    except _GitError as error:
        detail = str(error).strip()
        try:
            _git(content_dir, "fetch", "--quiet", remote, merge)
        except _GitError as fetch_error:
            raise PushFailed("送信できませんでした", detail) from fetch_error
        top = Path(_git(content_dir, "rev-parse", "--show-toplevel").decode().strip())
        theirs = _git(top, "rev-parse", "FETCH_HEAD").decode().strip()
        if _is_ancestor(top, theirs, "HEAD"):
            raise PushFailed("送信できませんでした", detail) from error
        base = _git(top, "merge-base", "HEAD", theirs).decode().strip()
        ours = _git(top, "rev-list", "--reverse", f"{base}..HEAD").decode().split()
        prefix = _git(content_dir, "rev-parse", "--show-prefix").decode().strip()
        changed = set(_names(_git(top, "diff", "--name-only", "-z", base, theirs)))
        published = set(_names(_git(top, "diff", "--name-only", "-z", base, "HEAD")))
        if any(not path.startswith(prefix) for path in changed):
            _undo(top, base, published, drafts)
            raise PublishRefused(
                "リモートにコンテンツの外の変更があります。" + _UPDATE_GUIDE
            ) from error
        if changed & published:
            _undo(top, base, published, drafts)
            raise PublishRefused(
                "リモートで公開するファイルが変更されています。" + _UPDATE_GUIDE
            ) from error
        head = _rebase(top, ours, theirs)
        try:
            _git(top, "push", "--quiet", remote, f"{head}:{merge}")
        except _GitError as retry_error:
            raise PushFailed("送信できませんでした", str(retry_error).strip()) from (
                retry_error
            )
        _git(top, "reset", "-q", "--keep", head)
    drafts.set_unsent([])
    remaining = unpublished_changes(content_dir, drafts).files
    drafts.forget_published(change.path for change in remaining)


_UPDATE_GUIDE = (
    "公開のコミットを取り消し、編集内容はPiに残しました。Piで deploy/update.sh を"
    "実行して最新の内容を取り込んでから、もう一度公開してください。取り込めない場合は"
    "Pi運用の「更新」の手順に従ってください"
)


def _undo(top: Path, base: str, paths: set[str], drafts: DraftStore) -> None:
    """未送信の公開のコミットを取り消し、Piのブランチを base に戻す。作業ツリーは触らない。"""
    _git(top, "update-ref", "-m", "公開の取り消し", "HEAD", base)
    if paths:
        _git(top, "reset", "-q", "--", *sorted(paths))
    drafts.set_unsent([])


def _is_ancestor(top: Path, ancestor: str, descendant: str) -> bool:
    try:
        _git(top, "merge-base", "--is-ancestor", ancestor, descendant)
    except _GitError:
        return False
    return True
