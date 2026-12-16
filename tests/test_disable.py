"""人物と依頼を無効化し、新規受注の候補から外す（#82）。

書き込みはサンプルの一時コピーで確かめる。
"""

import json
import shutil
from pathlib import Path

from fastapi.testclient import TestClient

from city_of_night.web import create_app

from .content import SAMPLE
from .test_editor import _form


def _copy(tmp_path: Path) -> Path:
    return Path(shutil.copytree(SAMPLE, tmp_path / "content"))


def _client(tmp_path: Path, content: Path) -> TestClient:
    return TestClient(
        create_app(
            tmp_path / "saves",
            content,
            draft_dir=tmp_path / "drafts",
            choose_line=lambda candidates: candidates[0],
        )
    )


def _apply(client: TestClient, characters=(), requests=()):
    """反映画面を開き、表示された版番号のまま人物・依頼を選んで反映する。"""
    form = _form(client.get("/editor/apply").text, "apply-form")
    data = {k: v for k, v in form.items() if k.startswith("version-")}
    return client.post(
        "/editor/apply",
        data=data | {"character": list(characters), "request": list(requests)},
    )


def _offers(client: TestClient) -> list[str]:
    """拠点の依頼一覧に並ぶ受注ボタンの依頼ID。"""
    home = client.get("/").text
    return [part.split('"')[0] for part in home.split('action="/accept/')[1:]]


def test_依頼を無効にして反映すると候補から外れ直接受注もできず再起動後も残る(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    client.post("/new")
    assert _offers(client) == ["akari1", "rei1", "mio1"]

    page = client.get("/editor/requests/akari1").text
    form = _form(page, "request-editor")
    assert "disabled" not in form
    saved = client.post(
        "/editor/requests/akari1", data=form | {"disabled": "1", "op": "save"}
    )
    assert saved.status_code == 200, saved.text
    assert _form(saved.text, "request-editor")["disabled"] == "1"
    assert _offers(client) == ["akari1", "rei1", "mio1"]
    assert "無効" in client.get("/editor/apply").text

    response = _apply(client, requests=["akari1"])

    assert response.status_code == 200, response.text
    requests = json.loads((content / "requests.json").read_text("utf-8"))
    assert requests["akari1"]["disabled"] is True
    assert requests["akari1"]["title"] == "初めての朗読"
    assert "disabled" not in requests["rei1"]
    assert _offers(client) == ["rei1", "mio1"]
    refused = client.post("/accept/akari1")
    assert refused.status_code == 409
    assert "候補にない依頼です" in refused.text
    assert "無効" in client.get("/editor/requests").text

    restarted = _client(tmp_path, content)
    restarted.post("/new")
    assert _offers(restarted) == ["rei1", "mio1"]
    assert restarted.post("/accept/rei1").status_code == 200
    assert "disabled" in _form(
        restarted.get("/editor/requests/akari1").text, "request-editor"
    )


def test_人物を無効にして反映するとその人物の依頼だけが候補から外れ再起動後も残る(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    client.post("/new")

    form = _form(client.get("/editor/characters/rei").text, "character-editor")
    assert "disabled" not in form
    saved = client.post(
        "/editor/characters/rei", data=form | {"disabled": "1", "op": "save"}
    )
    assert _form(saved.text, "character-editor")["disabled"] == "1"
    assert _offers(client) == ["akari1", "rei1", "mio1"]

    response = _apply(client, characters=["rei"])

    assert response.status_code == 200, response.text
    path = content / "characters" / "rei.json"
    character = json.loads(path.read_text("utf-8"))
    assert character["disabled"] is True
    assert character["profile"]["name"] == "レイ"
    assert (content / "dialogue" / "rei.json").exists()
    assert "rei1" in json.loads((content / "requests.json").read_text("utf-8"))
    assert _offers(client) == ["akari1", "mio1"]
    assert client.post("/accept/rei1").status_code == 409
    assert "無効" in client.get("/editor/characters").text
    choices = client.get("/editor/requests/new").text
    assert '<option value="rei">レイ（無効）</option>' in choices

    restarted = _client(tmp_path, content)
    restarted.post("/new")
    assert _offers(restarted) == ["akari1", "mio1"]
    assert restarted.post("/accept/mio1").status_code == 200


def test_無効な依頼を有効に戻して反映するとキーが消え候補に戻る(tmp_path: Path):
    content = _copy(tmp_path)
    path = content / "requests.json"
    requests = json.loads(path.read_text("utf-8"))
    requests["akari1"]["disabled"] = True
    path.write_text(json.dumps(requests, ensure_ascii=False), encoding="utf-8")
    client = _client(tmp_path, content)
    client.post("/new")
    assert _offers(client) == ["rei1", "mio1"]

    form = _form(client.get("/editor/requests/akari1").text, "request-editor")
    assert form.pop("disabled") == "1"
    client.post("/editor/requests/akari1", data=form | {"op": "save"})
    response = _apply(client, requests=["akari1"])

    assert response.status_code == 200, response.text
    assert "disabled" not in json.loads(path.read_text("utf-8"))["akari1"]
    assert _offers(client) == ["akari1", "rei1", "mio1"]
