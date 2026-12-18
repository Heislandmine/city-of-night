import json
import re
from pathlib import Path
from shutil import copytree

import pytest

from .content import SAMPLE
from .test_command_editor import FORM as COMMAND_FORM
from .test_command_editor import _client, _copy
from .test_editor import _form

LIST = "/editor/traits"
NEW = f"{LIST}/new"
FORM = "trait-editor"


def test_タイトルと拠点から素質を開き登録順の一覧を名前で絞る(tmp_path: Path):
    content = _copy(tmp_path)
    path = content / "traits.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    rows.reverse()
    path.write_text(json.dumps(rows), encoding="utf-8")
    client = _client(tmp_path, content)
    for path in ("/title", "/"):
        assert 'href="/editor/traits">素質の編集</a>' in client.get(path).text
    listing = client.get(LIST).text
    assert (
        listing.index("好奇心旺盛")
        < listing.index("人見知り")
        < listing.index("社交的")
    )
    assert f'href="{NEW}"' in listing
    filtered = client.get(LIST, params={"q": "見知"}).text
    assert "人見知り" in filtered
    assert "社交的" not in filtered


def test_連番がなければtrait_1を入力する(tmp_path: Path):
    content = _copy(tmp_path)
    (content / "traits.json").write_text("[]", encoding="utf-8")
    for path in (content / "characters").glob("*.json"):
        person = json.loads(path.read_text(encoding="utf-8"))
        person.pop("initial_traits", None)
        path.write_text(json.dumps(person), encoding="utf-8")
    client = _client(tmp_path, content)
    assert _form(client.get(NEW).text, FORM)["id"] == "trait_1"


def test_次のIDを入力し手入力のIDで初回保存するとIDが固定される(tmp_path: Path):
    content = _copy(tmp_path)
    path = content / "traits.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    rows.extend(
        [
            {"id": "trait_7", "name": "無効な素質", "disabled": True},
            {"id": "trait_099", "name": "ゼロ埋め"},
        ]
    )
    path.write_text(json.dumps(rows), encoding="utf-8")
    client = _client(tmp_path, content)
    form = _form(client.get(NEW).text, FORM)
    assert form["id"] == "trait_8"
    saved = client.post(
        NEW,
        data=form | {"id": "trait_10", "name": "冷静", "description": "一行目\n二行目"},
    )
    assert saved.status_code == 200
    assert saved.url.path == f"{LIST}/trait_10"
    assert "下書きを保存しました" in saved.text
    fields = _form(saved.text, FORM)
    assert "id" not in fields
    assert fields["description"] == "一行目\n二行目"
    assert _form(client.get(NEW).text, FORM)["id"] == "trait_11"
    assert "冷静（trait_10）</span>" in client.get(LIST, params={"q": "冷静"}).text
    assert "未登録" in client.get(LIST, params={"q": "冷静"}).text
    assert "下書きあり" in client.get(LIST, params={"q": "冷静"}).text


def test_空白と重複名も未完成の理由を示して保存できる(tmp_path: Path):
    content = _copy(tmp_path)
    path = content / "traits.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    rows.append({"id": "trait_7", "name": "Quiet", "disabled": True})
    path.write_text(json.dumps(rows), encoding="utf-8")
    client = _client(tmp_path, content)
    form = _form(client.get(NEW).text, FORM)
    saved = client.post(NEW, data=form | {"name": "　 "})
    assert "名前を入力してください" in saved.text
    assert "下書きを保存しました" in saved.text
    for name, reason in ((" Quiet ", True), ("quiet", False)):
        saved = client.post(
            saved.url.path, data=_form(saved.text, FORM) | {"name": name}
        )
        assert ("ほかの素質と重なっています" in saved.text) is reason
        assert "下書きを保存しました" in saved.text
    other = client.post(NEW, data=_form(client.get(NEW).text, FORM) | {"name": "quiet"})
    assert "ほかの素質と重なっています" in other.text
    assert "ほかの素質と重なっています" not in client.get(f"{LIST}/trait_7").text


def test_古い版で保存すると入力を保持して拒否する(tmp_path: Path):
    client = _client(tmp_path, _copy(tmp_path))
    url = f"{LIST}/trait_1"
    opened = _form(client.get(url).text, FORM)
    assert client.post(url, data=opened | {"name": "先に保存"}).status_code == 200
    stale = client.post(url, data=opened | {"name": "あとで入力", "id": "other"})
    assert stale.status_code == 409
    assert "別の端末で先に保存されています" in stale.text
    assert _form(stale.text, FORM)["name"] == "あとで入力"
    assert _form(client.get(url).text, FORM)["name"] == "先に保存"
    assert client.get(f"{LIST}/other").status_code == 404


def test_下書きの破棄は最新版のみ受け付け登録済みなら元の内容に戻る(tmp_path: Path):
    client = _client(tmp_path, _copy(tmp_path))
    url = f"{LIST}/trait_1"
    registered = _form(client.get(url).text, FORM)
    saved = client.post(url, data=registered | {"name": "下書きの名前"})
    stale = client.post(url, data=registered | {"op": "discard"})
    assert stale.status_code == 409
    assert "破棄できません" in stale.text
    assert _form(client.get(url).text, FORM)["name"] == "下書きの名前"
    discarded = client.post(url, data=_form(saved.text, FORM) | {"op": "discard"})
    assert discarded.url.path == LIST
    assert _form(client.get(url).text, FORM)["name"] == "社交的"

    created = client.post(
        NEW, data=_form(client.get(NEW).text, FORM) | {"name": "書きかけ"}
    )
    client.post(created.url.path, data=_form(created.text, FORM) | {"op": "discard"})
    assert client.get(created.url.path).status_code == 404
    assert _form(client.get(NEW).text, FORM)["id"] == "trait_4"


def test_無効化と再有効化を下書きにできる(tmp_path: Path):
    client = _client(tmp_path, _copy(tmp_path))
    url = f"{LIST}/trait_1"
    initial = client.get(url)
    assert 'name="disabled"' in initial.text
    disabled = client.post(url, data=_form(initial.text, FORM) | {"disabled": "1"})
    assert 'name="disabled" type="checkbox" value="1" checked' in disabled.text
    assert ">無効</span>" in client.get(LIST, params={"q": "社交的"}).text
    form = _form(disabled.text, FORM)
    form.pop("disabled", None)
    enabled = client.post(url, data=form)
    assert enabled.status_code == 200
    assert ">無効</span>" not in client.get(LIST, params={"q": "社交的"}).text


def test_登録済みの削除予定を下書きにして破棄で取り消せる(tmp_path: Path):
    client = _client(tmp_path, _copy(tmp_path))
    url = f"{LIST}/trait_1"
    original = client.get(url)
    edited = client.post(url, data=_form(original.text, FORM) | {"name": "変更中"})
    rejected = client.post(url, data=_form(original.text, FORM) | {"op": "delete"})
    assert rejected.status_code == 409
    assert "削除できません" in rejected.text
    pending = client.post(url, data=_form(edited.text, FORM) | {"op": "delete"})
    assert pending.url.path == LIST
    assert "社交的（trait_1）" in pending.text
    assert "削除予定" in pending.text
    deletion = client.get(url)
    assert "この素質は削除予定です" in deletion.text
    assert "変更中" not in deletion.text
    assert 'value="save"' not in deletion.text
    client.post(url, data=_form(deletion.text, FORM) | {"op": "discard"})
    assert "削除予定" not in client.get(LIST).text
    assert _form(client.get(url).text, FORM)["name"] == "社交的"

    unregistered = client.post(NEW, data=_form(client.get(NEW).text, FORM))
    assert 'value="delete"' not in unregistered.text
    assert (
        client.post(
            unregistered.url.path,
            data=_form(unregistered.text, FORM) | {"op": "delete"},
        ).status_code
        == 404
    )


def test_ローダーが受け付ける既存IDの素質も一覧から編集できる(tmp_path: Path):
    content = _copy(tmp_path)
    path = content / "traits.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    rows.extend(
        [{"id": "new", "name": "既存の素質"}, {"id": "旧/ID", "name": "従来の素質"}]
    )
    path.write_text(json.dumps(rows), encoding="utf-8")
    client = _client(tmp_path, content)
    for name in ("既存の素質", "従来の素質"):
        html = client.get(LIST, params={"q": name}).text
        link = re.search(r'<a class="dialogue-item" href="([^"]+)"><span>' + name, html)
        assert link is not None
        url = link[1]
        fields = _form(client.get(url).text, FORM)
        assert fields["name"] == name
        assert "id" not in fields
        saved = client.post(url, data=fields | {"name": f"{name}の下書き"})
        assert saved.status_code == 200
        assert _form(saved.text, FORM)["name"] == f"{name}の下書き"


def test_破棄後に同じIDで作り直しても古い編集画面から上書きできない(tmp_path: Path):
    client = _client(tmp_path, _copy(tmp_path))
    old = client.post(NEW, data=_form(client.get(NEW).text, FORM) | {"name": "最初"})
    old_form = _form(old.text, FORM)
    client.post(old.url.path, data=old_form | {"op": "discard"})
    new = client.post(NEW, data=_form(client.get(NEW).text, FORM) | {"name": "再作成"})
    assert old.url.path == new.url.path

    stale = client.post(old.url.path, data=old_form | {"name": "古い編集"})
    assert stale.status_code == 409
    assert _form(client.get(new.url.path).text, FORM)["name"] == "再作成"


@pytest.mark.parametrize(
    "invalid_id", ["", "Trait_4", "trait_" + "1" * 27, "trait_1", "trait_4"]
)
def test_形式違反と登録済みまたは下書きのIDの衝突では入力を保持する(
    tmp_path: Path,
    invalid_id: str,
):
    client = _client(tmp_path, _copy(tmp_path))
    opened = _form(client.get(NEW).text, FORM)
    first = client.post(NEW, data=opened | {"name": "先に保存"})
    assert first.status_code == 200
    entered = {
        "id": invalid_id,
        "name": "入力した名前",
        "description": "一行目\n二行目",
        "disabled": "1",
    }
    rejected = client.post(NEW, data=opened | entered)
    assert rejected.status_code == 409
    assert "保存できません" in rejected.text
    assert _form(rejected.text, FORM) == opened | entered
    assert _form(client.get(first.url.path).text, FORM)["name"] == "先に保存"


def test_別種類の保存や再起動後も復元でき別コンテンツとは分離される(tmp_path: Path):
    content = _copy(tmp_path)
    other = copytree(SAMPLE, tmp_path / "other")
    client = _client(tmp_path, content)
    form = _form(client.get(NEW).text, FORM)
    saved = client.post(
        NEW, data=form | {"name": "粘り強い", "description": "一行目\n二行目"}
    )
    command_url = "/editor/commands/talk"
    command = _form(client.get(command_url).text, COMMAND_FORM)
    response = client.post(command_url, data=command | {"name": "別種類の下書き"})
    assert "下書きを保存しました" in response.text
    restarted = _client(tmp_path, content)
    restored = _form(restarted.get(saved.url.path).text, FORM)
    assert restored["name"] == "粘り強い"
    assert restored["description"] == "一行目\n二行目"
    assert (
        _form(restarted.get(command_url).text, COMMAND_FORM)["name"] == "別種類の下書き"
    )
    isolated = _client(tmp_path, other)
    assert isolated.get(saved.url.path).status_code == 404
    assert _form(isolated.get(NEW).text, FORM)["id"] == "trait_4"
