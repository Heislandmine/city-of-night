"""ゲームに反映済みの未公開差分を公開前に確認する（#84）。

公開先には一時的なローカルGitリポジトリを使い、サンプルの複製をコミットしてから反映する。
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from city_of_night.web import create_app

from .content import SAMPLE
from .test_character_editor import TALK_AND_KISS, _apply, _ready_haru
from .test_editor import _form

AKARI_TABLE = "/editor/dialogue/akari/talk/success"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout


def _repo(tmp_path: Path) -> Path:
    """サンプルの複製を content/ に置いてコミットした一時リポジトリを作る。コンテンツの場所を返す。"""
    repo = tmp_path / "repo"
    shutil.copytree(SAMPLE, repo / "content")
    (repo / "README.md").write_text("試験用\n", encoding="utf-8")
    _git(repo.parent, "init", "-q", str(repo))
    _git(repo, "config", "user.name", "test")
    _git(repo, "config", "user.email", "test@example.invalid")
    _git(repo, "config", "core.autocrlf", "false")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "初期")
    return repo / "content"


def _client(tmp_path: Path, content: Path) -> TestClient:
    return TestClient(
        create_app(
            tmp_path / "saves",
            content,
            draft_dir=tmp_path / "drafts",
            choose_line=lambda candidates: candidates[0],
        )
    )


def _apply_table(client: TestClient, table: str, **changes: str) -> None:
    """台詞表の下書きを保存し、反映画面の版番号のまま反映する。"""
    form = _form(client.get(table).text) | changes
    assert client.post(table, data=form | {"op": "save"}).status_code == 200
    key = table.removeprefix("/editor/dialogue/")
    fields = _form(client.get("/editor/apply").text, "apply-form")
    response = client.post(
        "/editor/apply",
        data={"table": key, f"version-{key}": fields[f"version-{key}"]},
    )
    assert response.status_code == 200, response.text


def _git_state(repo: Path) -> tuple[str, str, str]:
    return (
        _git(repo, "rev-parse", "HEAD"),
        _git(repo, "diff", "--cached", "--name-only"),
        _git(repo, "status", "--porcelain"),
    )


def test_反映した台詞の差分を識別子とともに確認でき画面を開いてもコミットもステージもしない(
    tmp_path: Path,
):
    content = _repo(tmp_path)
    client = _client(tmp_path, content)
    _apply_table(client, AKARI_TABLE, **{"default-line-1": "「反映した台詞」"})
    before = _git_state(content.parent)

    page = client.get("/editor/publish")

    assert page.status_code == 200
    assert "公開前の確認" in page.text
    assert "dialogue/akari.json" in page.text
    assert "「反映した台詞」" in page.text
    digest = re.search(r'name="digest" value="([0-9a-f]{64})"', page.text)
    assert digest is not None
    assert digest[1][:12] in page.text
    assert _git_state(content.parent) == before


def _files(html: str) -> list[tuple[str, str]]:
    """確認画面に並んだ（状態, パス）。"""
    return re.findall(r'<span class="publish-status">([^<]+)</span> ([^<]+)</h2>', html)


def test_複数回の反映をまとめて新しい人物の新規ファイルも含めて確認できる(
    tmp_path: Path,
):
    content = _repo(tmp_path)
    client = _client(tmp_path, content)
    _apply_table(client, AKARI_TABLE, **{"default-line-1": "「一回目」"})
    _ready_haru(client)
    response = _apply(client, characters=["haru"], tables=TALK_AND_KISS)
    assert response.status_code == 200, response.text

    page = client.get("/editor/publish").text

    assert _files(page) == [
        ("追加", "characters/haru.json"),
        ("変更", "dialogue/akari.json"),
        ("追加", "dialogue/haru.json"),
    ]
    assert "「一回目」" in page
    assert "ハル" in page
    assert "公開できません" not in page


def test_反映以外で変わったコンテンツのファイルは理由を示し公開できないとする(
    tmp_path: Path,
):
    content = _repo(tmp_path)
    client = _client(tmp_path, content)
    _apply_table(client, AKARI_TABLE, **{"default-line-1": "「反映した台詞」"})
    applied = content / "dialogue" / "akari.json"
    applied.write_text(applied.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    (content / "secret.env").write_text("TOKEN=abc\n", encoding="utf-8")

    page = client.get("/editor/publish").text

    assert "公開できません" in page
    assert "dialogue/akari.json：ゲームへの反映以外の変更があります" in page
    assert "secret.env：ゲームへの反映以外の変更があります" in page


def test_コンテンツ内のステージ済みの作業は理由を示し外の変更とステージは含めない(
    tmp_path: Path,
):
    content = _repo(tmp_path)
    repo = content.parent
    client = _client(tmp_path, content)
    _apply_table(client, AKARI_TABLE, **{"default-line-1": "「反映した台詞」"})
    (repo / "README.md").write_text("作業中\n", encoding="utf-8")
    (repo / "notes.txt").write_text("メモ\n", encoding="utf-8")
    _git(repo, "add", "README.md")

    outside = client.get("/editor/publish").text

    assert _files(outside) == [("変更", "dialogue/akari.json")]
    assert "公開できません" not in outside
    assert "README.md" not in outside
    assert "notes.txt" not in outside

    _git(repo, "add", "content/dialogue/akari.json")

    staged = client.get("/editor/publish").text

    assert "dialogue/akari.json：ステージ済みの変更があります" in staged


def test_未公開の差分がないことを判別でき反映画面から公開パスの接頭辞付きで開ける(
    tmp_path: Path,
):
    content = _repo(tmp_path)
    client = TestClient(
        create_app(
            tmp_path / "saves",
            content,
            draft_dir=tmp_path / "drafts",
            root_path="/city-of-night",
        )
    )

    apply_page = client.get("/city-of-night/editor/apply").text
    page = client.get("/city-of-night/editor/publish").text

    assert 'href="/city-of-night/editor/publish"' in apply_page
    assert "未公開の差分はありません" in page
    assert "公開できません" not in page
    assert 'name="digest"' not in page


def test_Gitで管理されていないコンテンツは公開できない理由を示す(tmp_path: Path):
    content = Path(shutil.copytree(SAMPLE, tmp_path / "content"))
    client = _client(tmp_path, content)

    page = client.get("/editor/publish").text

    assert "Gitで管理されていないため公開できません" in page
    assert "未公開の差分はありません" not in page


# 確認済みの差分を公開ボタンでコミット・プッシュする（#85）。送信先には一時的なbareリポジトリを使う。


def _remote(tmp_path: Path, repo: Path) -> Path:
    """repo の今のブランチを一時的なbareリポジトリへ送り、upstream にする。bareの場所を返す。"""
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", str(remote))
    _git(repo, "remote", "add", "origin", str(remote))
    _git(repo, "push", "-q", "-u", "origin", "HEAD")
    return remote


def _branch(repo: Path) -> str:
    return _git(repo, "rev-parse", "--abbrev-ref", "HEAD").strip()


def _publish(client: TestClient, path: str = "/editor/publish"):
    """確認画面の識別子のまま公開ボタンを押す。"""
    fields = _form(client.get("/editor/publish").text, "publish-form")
    return client.post(path, data=fields)


def _changed(repo: Path, commit: str) -> list[str]:
    return _git(repo, "show", "--name-only", "--format=", commit).split()


def test_公開すると反映したファイルだけのコミットが1つ送信され外の変更とステージは残る(
    tmp_path: Path,
):
    content = _repo(tmp_path)
    repo = content.parent
    remote = _remote(tmp_path, repo)
    initial = _git(repo, "rev-parse", "HEAD").strip()
    client = _client(tmp_path, content)
    _apply_table(client, AKARI_TABLE, **{"default-line-1": "「公開する台詞」"})
    (repo / "README.md").write_text("作業中\n", encoding="utf-8")
    (repo / "notes.txt").write_text("メモ\n", encoding="utf-8")
    _git(repo, "add", "notes.txt")

    response = _publish(client)

    assert response.status_code == 200, response.text
    assert "公開しました" in response.text
    pushed = _git(remote, "rev-parse", _branch(repo)).strip()
    assert pushed == _git(repo, "rev-parse", "HEAD").strip()
    assert _git(remote, "rev-list", f"{initial}..{pushed}").split() == [pushed]
    assert _changed(remote, pushed) == ["content/dialogue/akari.json"]
    message = _git(remote, "log", "-1", "--format=%B", pushed)
    assert message.startswith("Webエディターから公開：アカリ・会話・成功")
    assert _git(repo, "diff", "--cached", "--name-only").split() == ["notes.txt"]
    assert _git(repo, "status", "--porcelain", "--", "content").strip() == ""
    assert "README.md" in _git(repo, "diff", "--name-only")


def test_確認後に差分が変わると再確認を求めコミットも送信もしない(tmp_path: Path):
    content = _repo(tmp_path)
    repo = content.parent
    remote = _remote(tmp_path, repo)
    client = _client(tmp_path, content)
    _apply_table(client, AKARI_TABLE, **{"default-line-1": "「一回目」"})
    stale = _form(client.get("/editor/publish").text, "publish-form")
    _apply_table(client, AKARI_TABLE, **{"default-line-1": "「二回目」"})
    before = _git_state(repo)
    pushed = _git(remote, "rev-parse", _branch(repo))

    response = client.post("/editor/publish", data=stale)

    assert response.status_code == 409
    assert "確認した後に差分が変わりました" in response.text
    assert "「二回目」" in response.text
    assert _git_state(repo) == before
    assert _git(remote, "rev-parse", _branch(repo)) == pushed


def test_公開できない理由があるとコミットも送信もしない(tmp_path: Path):
    content = _repo(tmp_path)
    repo = content.parent
    remote = _remote(tmp_path, repo)
    client = _client(tmp_path, content)
    _apply_table(client, AKARI_TABLE, **{"default-line-1": "「反映した台詞」"})
    (content / "secret.env").write_text("TOKEN=abc\n", encoding="utf-8")
    fields = _form(client.get("/editor/publish").text, "publish-form")
    before = _git_state(repo)
    pushed = _git(remote, "rev-parse", _branch(repo))

    response = client.post("/editor/publish", data=fields)

    assert response.status_code == 409
    assert "secret.env：ゲームへの反映以外の変更があります" in response.text
    assert _git_state(repo) == before
    assert _git(remote, "rev-parse", _branch(repo)) == pushed


def _reject(remote: Path) -> Path:
    """bareリポジトリが送信をすべて拒否するようにする。フックの場所を返す。"""
    hook = remote / "hooks" / "pre-receive"
    hook.write_text(
        "#!/bin/sh\necho 'rejected for test' >&2\nexit 1\n", encoding="utf-8"
    )
    hook.chmod(0o755)
    return hook


def test_送信に失敗するとPiの編集とコミットを残して未送信と示し再送信で重複なく届く(
    tmp_path: Path,
):
    content = _repo(tmp_path)
    repo = content.parent
    remote = _remote(tmp_path, repo)
    initial = _git(repo, "rev-parse", "HEAD").strip()
    client = _client(tmp_path, content)
    _apply_table(client, AKARI_TABLE, **{"default-line-1": "「送信する台詞」"})
    hook = _reject(remote)
    fields = _form(client.get("/editor/publish").text, "publish-form")

    failed = client.post("/editor/publish", data=fields)

    assert failed.status_code == 502
    assert "送信できませんでした" in failed.text
    assert "コミット済み・未送信" in failed.text
    assert "再送信" in failed.text
    assert "「送信する台詞」" in (content / "dialogue" / "akari.json").read_text(
        encoding="utf-8"
    )
    assert _git(remote, "rev-parse", _branch(repo)).strip() == initial
    assert "コミット済み・未送信" in client.get("/editor/publish").text
    committed = _git(repo, "rev-parse", "HEAD")
    assert client.post("/editor/publish", data=fields).status_code == 409
    assert _git(repo, "rev-parse", "HEAD") == committed

    hook.unlink()
    retried = client.post("/editor/publish/retry")

    assert retried.status_code == 200, retried.text
    assert "公開しました" in retried.text
    pushed = _git(remote, "rev-parse", _branch(repo)).strip()
    assert _git(remote, "rev-list", f"{initial}..{pushed}").split() == [pushed]
    assert _changed(remote, pushed) == ["content/dialogue/akari.json"]
    assert "コミット済み・未送信" not in client.get("/editor/publish").text


def _push_from_pc(tmp_path: Path, remote: Path, path: str, text: str) -> str:
    """別の端末の複製で path の末尾に text を足して送る。送ったコミットのIDを返す。"""
    pc = tmp_path / "pc"
    if not pc.exists():
        _git(tmp_path, "clone", "-q", str(remote), str(pc))
        _git(pc, "config", "user.name", "pc")
        _git(pc, "config", "user.email", "pc@example.invalid")
        _git(pc, "config", "core.autocrlf", "false")
    target = pc / path
    target.parent.mkdir(parents=True, exist_ok=True)
    old = target.read_text(encoding="utf-8") if target.exists() else ""
    target.write_text(old + text, encoding="utf-8")
    _git(pc, "add", path)
    _git(pc, "commit", "-q", "-m", f"PCで {path} を変更")
    _git(pc, "push", "-q")
    return _git(pc, "rev-parse", "HEAD").strip()


def test_リモートにコンテンツだけの新しい変更があれば付け替えて送信しPiも追いつく(
    tmp_path: Path,
):
    content = _repo(tmp_path)
    repo = content.parent
    remote = _remote(tmp_path, repo)
    client = _client(tmp_path, content)
    _apply_table(client, AKARI_TABLE, **{"default-line-1": "「公開する台詞」"})
    fields = _form(client.get("/editor/publish").text, "publish-form")
    other = _push_from_pc(tmp_path, remote, "content/notes.md", "PCのメモ\n")

    response = client.post("/editor/publish", data=fields)

    assert response.status_code == 200, response.text
    assert "公開しました" in response.text
    pushed = _git(remote, "rev-parse", _branch(repo)).strip()
    assert _git(remote, "rev-list", f"{other}..{pushed}").split() == [pushed]
    assert _git(remote, "rev-parse", f"{pushed}^").strip() == other
    assert _changed(remote, pushed) == ["content/dialogue/akari.json"]
    assert _git(repo, "rev-parse", "HEAD").strip() == pushed
    assert (content / "notes.md").read_text(encoding="utf-8") == "PCのメモ\n"
    assert _git(repo, "status", "--porcelain").strip() == ""
    assert "コミット済み・未送信" not in response.text


@pytest.mark.parametrize(
    ("path", "reason"),
    [
        ("README.md", "リモートにコンテンツの外の変更があります"),
        ("content/dialogue/akari.json", "リモートで公開するファイルが変更されています"),
    ],
)
def test_リモートの変更がコードや公開するファイルに及ぶとコミットを取り消して更新の手順を示す(
    tmp_path: Path, path: str, reason: str
):
    content = _repo(tmp_path)
    repo = content.parent
    remote = _remote(tmp_path, repo)
    initial = _git(repo, "rev-parse", "HEAD").strip()
    client = _client(tmp_path, content)
    _apply_table(client, AKARI_TABLE, **{"default-line-1": "「公開する台詞」"})
    fields = _form(client.get("/editor/publish").text, "publish-form")
    other = _push_from_pc(tmp_path, remote, path, "\n")

    response = client.post("/editor/publish", data=fields)

    assert response.status_code == 409
    assert reason in response.text
    assert "deploy/update.sh" in response.text
    assert _git(remote, "rev-parse", _branch(repo)).strip() == other
    assert _git(repo, "rev-parse", "HEAD").strip() == initial
    assert _git(repo, "diff", "--cached", "--name-only").strip() == ""
    assert "「公開する台詞」" in (content / "dialogue" / "akari.json").read_text(
        encoding="utf-8"
    )
    page = client.get("/editor/publish").text
    assert "コミット済み・未送信" not in page
    assert _files(page) == [("変更", "dialogue/akari.json")]
    assert "公開できません" not in page


def test_upstreamより先に無関係なコミットがあれば公開も再送信もしない(tmp_path: Path):
    content = _repo(tmp_path)
    repo = content.parent
    remote = _remote(tmp_path, repo)
    client = _client(tmp_path, content)
    _apply_table(client, AKARI_TABLE, **{"default-line-1": "「公開する台詞」"})
    (repo / "README.md").write_text("Piで作業\n", encoding="utf-8")
    _git(repo, "commit", "-q", "-m", "Piの作業", "README.md")
    fields = _form(client.get("/editor/publish").text, "publish-form")
    before = _git_state(repo)
    pushed = _git(remote, "rev-parse", _branch(repo))

    published = client.post("/editor/publish", data=fields)
    retried = client.post("/editor/publish/retry")

    for response in (published, retried):
        assert response.status_code == 409
        assert "公開以外の未送信のコミットがあります" in response.text
    assert _git_state(repo) == before
    assert _git(remote, "rev-parse", _branch(repo)) == pushed


def _applied_section(html: str) -> str:
    found = re.search(r'<section class="applied".*?</section>', html, re.DOTALL)
    assert found is not None
    return found[0]


def test_送信に成功すると公開した分が反映済みの一覧から消え未反映の下書きは残る(
    tmp_path: Path,
):
    content = _repo(tmp_path)
    _remote(tmp_path, content.parent)
    client = _client(tmp_path, content)
    _apply_table(client, AKARI_TABLE, **{"default-line-1": "「公開する台詞」"})
    mio = "/editor/dialogue/mio/talk/success"
    form = _form(client.get(mio).text) | {"default-line-1": "「ミオの下書き」"}
    assert client.post(mio, data=form | {"op": "save"}).status_code == 200
    assert "アカリ・会話・成功" in _applied_section(client.get("/editor/apply").text)

    assert _publish(client).status_code == 200

    page = client.get("/editor/apply").text
    assert "アカリ・会話・成功" not in _applied_section(page)
    assert "まだありません" in _applied_section(page)
    assert 'value="mio/talk/success"' in page
    assert "「ミオの下書き」" in client.get(mio).text

    _apply_table(client, AKARI_TABLE, **{"default-line-1": "「二回目の台詞」"})

    again = client.get("/editor/publish").text
    assert _files(again) == [("変更", "dialogue/akari.json")]
    assert "公開できません" not in again
    assert "アカリ・会話・成功" in _applied_section(client.get("/editor/apply").text)


def test_送信先のupstreamがなければ理由を示しコミットしない(tmp_path: Path):
    content = _repo(tmp_path)
    client = _client(tmp_path, content)
    _apply_table(client, AKARI_TABLE, **{"default-line-1": "「公開する台詞」"})
    before = _git_state(content.parent)

    response = _publish(client)

    assert response.status_code == 409
    assert "送信先（upstream）が設定されていないため公開できません" in response.text
    assert _git_state(content.parent) == before


def test_セッション中の値の条件を反映するとゲームがその値で口上を選び公開できる(
    tmp_path: Path,
):
    content = _repo(tmp_path)
    repo = content.parent
    remote = _remote(tmp_path, repo)
    client = _client(tmp_path, content)
    loving = "「あなたといると、時間が止まればいいのにって思う」"
    # 規則1（開始時の好感度80以上）を、会話の効果を反映した後のムード60以上に変える
    _apply_table(
        client,
        AKARI_TABLE,
        **{"rule-1-cond-1-item": "mood", "rule-1-cond-1-min": "60"},
    )
    client.post("/new")
    client.post("/accept/akari1")
    client.post("/session/start")

    page = client.post("/session/action/talk").text

    assert loving in page

    response = _publish(client)

    assert response.status_code == 200, response.text
    pushed = _git(remote, "rev-parse", _branch(repo)).strip()
    published = json.loads(
        _git(remote, "show", f"{pushed}:content/dialogue/akari.json")
    )
    assert published["talk"]["success"]["rules"][0]["conditions"] == [
        {"item": "mood", "min": 60}
    ]
