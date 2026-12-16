"""ゲームに反映済みの未公開差分を公開前に確認する（#84）。

公開先には一時的なローカルGitリポジトリを使い、サンプルの複製をコミットしてから反映する。
"""

import re
import shutil
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from city_of_night.web import create_app

from .content import SAMPLE
from .test_character_editor import REQUIRED, _apply, _ready_haru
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
    response = _apply(client, characters=["haru"], tables=REQUIRED)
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
