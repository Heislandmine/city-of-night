"""下書きを破棄し、登録済みの項目を削除の下書きとして反映でコンテンツから消す（#122）。

書き込みはサンプルの一時コピーで確かめる。
"""

import json
import os
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from .test_character_editor import FORM as CHARACTER_FORM
from .test_character_editor import _new as new_character
from .test_character_editor import _write_dialogue
from .test_command_editor import FORM as COMMAND_FORM
from .test_command_editor import _new as new_command
from .test_editor import AKARI_TABLE, _form
from .test_publish import (
    _applied_section,
    _branch,
    _changed,
    _git,
    _publish,
    _remote,
    _repo,
)
from .test_request_editor import FORM as REQUEST_FORM
from .test_request_editor import _apply as _apply_requests
from .test_request_editor import _client, _copy, _save_new


def test_未登録の依頼の下書きを破棄すると一覧から消え登録済みの依頼は反映済みの内容に戻る(
    tmp_path: Path,
):
    client = _client(tmp_path, _copy(tmp_path))
    _save_new(client)
    registered = _form(client.get("/editor/requests/akari1").text, REQUEST_FORM)
    client.post(
        "/editor/requests/akari1", data=registered | {"title": "書きかけ", "op": "save"}
    )

    for request_id in ("haru1", "akari1"):
        form = _form(client.get(f"/editor/requests/{request_id}").text, REQUEST_FORM)
        response = client.post(
            f"/editor/requests/{request_id}",
            data=form | {"op": "discard"},
            follow_redirects=False,
        )
        assert response.status_code == 303

    listing = client.get("/editor/requests").text
    assert "haru1" not in listing
    assert "下書きあり" not in listing
    assert client.get("/editor/requests/haru1").status_code == 404
    reopened = _form(client.get("/editor/requests/akari1").text, REQUEST_FORM)
    assert reopened["title"] == registered["title"]
    assert reopened["version"] == "0"


def _discard(client: TestClient, url: str, form_id: str) -> None:
    form = _form(client.get(url).text, form_id)
    response = client.post(url, data=form | {"op": "discard"}, follow_redirects=False)
    assert response.status_code == 303


@pytest.mark.parametrize(
    ("kind", "form_id", "new", "registered", "field"),
    [
        ("characters", CHARACTER_FORM, new_character, "akari", "name"),
        ("commands", COMMAND_FORM, new_command, "talk", "name"),
    ],
)
def test_人物とコマンドも未登録の下書きは破棄すると消え登録済みは反映済みの内容に戻る(
    tmp_path: Path, kind, form_id, new, registered, field
):
    client = _client(tmp_path, _copy(tmp_path))
    new_id = new(client)["id"]
    url = f"/editor/{kind}/{registered}"
    before = _form(client.get(url).text, form_id)
    client.post(url, data=before | {field: "書きかけ", "op": "save"})

    _discard(client, f"/editor/{kind}/{new_id}", form_id)
    _discard(client, url, form_id)

    listing = client.get(f"/editor/{kind}").text
    assert f'/editor/{kind}/{new_id}"' not in listing
    assert "下書きあり" not in listing
    assert client.get(f"/editor/{kind}/{new_id}").status_code == 404
    reopened = _form(client.get(url).text, form_id)
    assert reopened[field] == before[field]
    assert reopened["version"] == "0"


def test_台詞表の下書きを破棄すると台詞ファイルの内容に戻り一覧の下書きありが消える(
    tmp_path: Path,
):
    client = _client(tmp_path, _copy(tmp_path))
    before = _form(client.get(AKARI_TABLE).text)
    client.post(AKARI_TABLE, data=before | {"rule-1-line-1": "書きかけ", "op": "save"})

    _discard(client, AKARI_TABLE, "table-editor")

    reopened = _form(client.get(AKARI_TABLE).text)
    assert reopened["rule-1-line-1"] == before["rule-1-line-1"]
    assert reopened["version"] == "0"
    assert "下書きあり" not in client.get("/editor/dialogue").text


@pytest.mark.parametrize(
    ("url", "form_id", "field"),
    [
        (AKARI_TABLE, "table-editor", "rule-1-line-1"),
        ("/editor/characters/akari", CHARACTER_FORM, "name"),
        ("/editor/requests/akari1", REQUEST_FORM, "title"),
        ("/editor/commands/talk", COMMAND_FORM, "name"),
    ],
)
def test_古い版からの破棄は下書きを残して拒否し外部サイトからの破棄も拒否する(
    tmp_path: Path, url, form_id, field
):
    client = _client(tmp_path, _copy(tmp_path))
    client.post(url, data=_form(client.get(url).text, form_id) | {"op": "save"})
    opened = _form(client.get(url).text, form_id)
    client.post(url, data=opened | {field: "別の端末", "op": "save"})

    cross = {"Sec-Fetch-Site": "cross-site"}
    latest = _form(client.get(url).text, form_id)
    assert (
        client.post(url, data=latest | {"op": "discard"}, headers=cross).status_code
        == 403
    )
    stale = client.post(url, data=opened | {"op": "discard"})

    assert stale.status_code == 409
    assert "別の端末で先に保存されています" in stale.text
    assert _form(stale.text, form_id)["version"] == "2"
    reopened = _form(client.get(url).text, form_id)
    assert reopened[field] == "別の端末"


def _delete(client: TestClient, url: str, form_id: str) -> None:
    form = _form(client.get(url).text, form_id)
    response = client.post(url, data=form | {"op": "delete"}, follow_redirects=False)
    assert response.status_code == 303


def test_登録済みの依頼を削除すると一覧に削除予定と出て反映でrequestsから消える(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)

    _delete(client, "/editor/requests/akari3", REQUEST_FORM)

    listing = client.get("/editor/requests").text
    assert re.search(r"朗読会の本番（akari3）</span><span[^>]*>削除予定", listing)
    assert "依頼：朗読会の本番（削除）" in client.get("/editor/apply").text
    assert json.loads((content / "requests.json").read_bytes())["akari3"]
    response = _apply_requests(client, requests=["akari3"])
    assert response.status_code == 200, response.text
    requests = json.loads((content / "requests.json").read_bytes())
    assert "akari3" not in requests
    assert {"akari1", "akari2"} <= set(requests)
    assert "朗読会の本番" not in client.get("/editor/requests").text


def test_前提依頼にされている依頼だけを消すと理由を示して何も書かず後続も選べば消せる(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    before = (content / "requests.json").read_bytes()
    _delete(client, "/editor/requests/akari2", REQUEST_FORM)
    _delete(client, "/editor/requests/akari3", REQUEST_FORM)

    refused = _apply_requests(client, requests=["akari2"])

    assert refused.status_code == 409
    assert (
        "依頼：二人で読む物語：依頼「朗読会の本番」の前提依頼です。"
        "その依頼も削除するか、前提依頼を変えてください"
    ) in refused.text
    assert (content / "requests.json").read_bytes() == before
    response = _apply_requests(client, requests=["akari2", "akari3"])
    assert response.status_code == 200, response.text
    assert set(json.loads((content / "requests.json").read_bytes())).isdisjoint(
        {"akari2", "akari3"}
    )


def test_人物を消すと台詞ファイルも消え対象の依頼が残れば拒否し依頼も選べば消せる(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    table = "/editor/dialogue/mio/talk/success"
    client.post(table, data=_form(client.get(table).text) | {"op": "save"})
    _delete(client, "/editor/characters/mio", CHARACTER_FORM)
    for request_id in ("mio1", "mio2", "mio3"):
        _delete(client, f"/editor/requests/{request_id}", REQUEST_FORM)

    listing = client.get("/editor/characters").text
    assert re.search(r"（mio）</span><span[^>]*>削除予定", listing)
    assert "人物：ミオ（削除）" in client.get("/editor/apply").text
    refused = _apply_all(client, characters=["mio"], requests=["mio1", "mio2"])
    assert refused.status_code == 409
    assert "人物：ミオ：依頼「開演の夜」の対象人物です" in refused.text
    assert (content / "characters" / "mio.json").exists()

    response = _apply_all(client, characters=["mio"], requests=["mio1", "mio2", "mio3"])

    assert response.status_code == 200, response.text
    assert not (content / "characters" / "mio.json").exists()
    assert not (content / "dialogue" / "mio.json").exists()
    assert "ミオ" not in client.get("/editor/characters").text
    assert "/editor/dialogue/mio/" not in client.get("/editor/apply").text


def _apply_all(client: TestClient, **chosen: list[str]):
    """反映画面を開き、表示された版番号のまま人物・台詞表・依頼・コマンドを選んで反映する。"""
    form = _form(client.get("/editor/apply").text, "apply-form")
    data = {k: v for k, v in form.items() if k.startswith("version-")}
    names = {"characters": "character", "tables": "table", "requests": "request"}
    names |= {"commands": "command"}
    return client.post(
        "/editor/apply", data=data | {names[k]: v for k, v in chosen.items()}
    )


def test_コマンドを消すと全人物の台詞ファイルからそのコマンドと切り替えの台詞表も消える(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    tables = ["akari/equip_perfume/success", "rei/perfume/success"]
    for path in [*tables, "mio/remove_perfume/success"]:
        _write_dialogue(client, path, "「いい香り」")
    assert _apply_all(client, tables=tables).status_code == 200
    _delete(client, "/editor/commands/perfume", COMMAND_FORM)

    listing = client.get("/editor/commands").text
    assert re.search(r"香水（perfume）</span><span[^>]*>削除予定", listing)
    assert "コマンド：香水（削除）" in client.get("/editor/apply").text
    response = _apply_all(client, commands=["perfume"])

    assert response.status_code == 200, response.text
    assert "perfume" not in json.loads((content / "commands.json").read_bytes())
    akari = json.loads((content / "dialogue" / "akari.json").read_bytes())
    rei = json.loads((content / "dialogue" / "rei.json").read_bytes())
    assert set(akari) == set(rei) == {"talk", "kiss"}
    assert "perfume" not in client.get("/editor/apply").text


def test_台詞表を削除するとそのコマンドと成否の台詞表だけが台詞ファイルから消える(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)

    _delete(client, "/editor/dialogue/akari/kiss/failure", "table-editor")

    page = client.get("/editor/characters/akari").text
    assert re.search(r"アカリ・キス・失敗</span>\s*<span[^>]*>削除予定", page)
    assert "アカリ・キス・失敗（削除）" in client.get("/editor/apply").text
    response = _apply_all(client, tables=["akari/kiss/failure"])

    assert response.status_code == 200, response.text
    akari = json.loads((content / "dialogue" / "akari.json").read_bytes())
    assert {k: list(v) for k, v in akari.items()} == {
        "talk": ["success"],
        "kiss": ["success"],
    }


def test_人物の削除の書き込みが途中で失敗すると消したファイルも元に戻り下書きも残る(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    _delete(client, "/editor/characters/mio", CHARACTER_FORM)
    for request_id in ("mio1", "mio2", "mio3"):
        _delete(client, f"/editor/requests/{request_id}", REQUEST_FORM)
    before = {
        path.relative_to(content).as_posix(): path.read_bytes()
        for path in content.rglob("*")
        if path.is_file()
    }
    requests = content / "requests.json"
    replace = os.replace

    def fail_on_requests(source: str, target: str) -> None:
        if Path(target) == requests:
            raise OSError("書き込めません")
        replace(source, target)

    monkeypatch.setattr(os, "replace", fail_on_requests)
    failed = _apply_all(client, characters=["mio"], requests=["mio1", "mio2", "mio3"])
    monkeypatch.undo()

    assert failed.status_code == 503
    after = {
        path.relative_to(content).as_posix(): path.read_bytes()
        for path in content.rglob("*")
        if path.is_file()
    }
    assert after == before
    assert "人物：ミオ（削除）" in client.get("/editor/apply").text


def test_削除は反映済みの一覧と公開のコミットメッセージに削除と出てファイルの削除が送られる(
    tmp_path: Path,
):
    content = _repo(tmp_path)
    repo = content.parent
    remote = _remote(tmp_path, repo)
    client = _client(tmp_path, content)
    _delete(client, "/editor/characters/mio", CHARACTER_FORM)
    for request_id in ("mio1", "mio2", "mio3"):
        _delete(client, f"/editor/requests/{request_id}", REQUEST_FORM)
    chosen = {"characters": ["mio"], "requests": ["mio1", "mio2", "mio3"]}
    assert _apply_all(client, **chosen).status_code == 200

    applied = _applied_section(client.get("/editor/apply").text)
    assert "人物：ミオ（削除）" in applied
    assert "依頼：音合わせ（削除）" in applied
    assert "公開できません" not in client.get("/editor/publish").text
    response = _publish(client)

    assert response.status_code == 200, response.text
    pushed = _git(remote, "rev-parse", _branch(repo)).strip()
    assert sorted(_changed(remote, pushed)) == [
        "content/characters/mio.json",
        "content/dialogue/mio.json",
        "content/requests.json",
    ]
    message = _git(remote, "log", "-1", "--format=%B", pushed)
    assert "人物：ミオ（削除）" in message
    assert "依頼：開演の夜（削除）" in message
    assert not (content / "characters" / "mio.json").exists()


def test_消した人物を参照する進行中のゲームは反映後に外れタイトルで新規開始を促す(
    tmp_path: Path,
):
    client = _client(tmp_path, _copy(tmp_path))
    assert client.post("/new").status_code == 200
    _delete(client, "/editor/characters/mio", CHARACTER_FORM)
    for request_id in ("mio1", "mio2", "mio3"):
        _delete(client, f"/editor/requests/{request_id}", REQUEST_FORM)
    chosen = {"characters": ["mio"], "requests": ["mio1", "mio2", "mio3"]}

    assert _apply_all(client, **chosen).status_code == 200

    title = client.get("/").text
    assert "進行中のゲームを新しい定義で続けられません：人物 mio がいません" in title
    assert client.post("/new").status_code == 200
    assert "ミオ" not in client.get("/").text


def test_最大の番号の下書きを破棄すると新しい依頼のID欄に同じ番号が再び入る(
    tmp_path: Path,
):
    client = _client(tmp_path, _copy(tmp_path))
    new_id = _form(client.get("/editor/requests/new").text, REQUEST_FORM)["id"]
    _save_new(client, id=new_id)

    _discard(client, f"/editor/requests/{new_id}", REQUEST_FORM)

    form = _form(client.get("/editor/requests/new").text, REQUEST_FORM)
    assert form["id"] == new_id == "request_1"


def test_すべての依頼と人物を一緒に消すと依頼が空になっても参照の理由を出さずに消せる(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    requests = list(json.loads((content / "requests.json").read_bytes()))
    _delete(client, "/editor/characters/mio", CHARACTER_FORM)
    for request_id in requests:
        _delete(client, f"/editor/requests/{request_id}", REQUEST_FORM)

    response = _apply_all(client, characters=["mio"], requests=requests)

    assert response.status_code == 200, response.text
    assert json.loads((content / "requests.json").read_bytes()) == {}
    assert not (content / "characters" / "mio.json").exists()
