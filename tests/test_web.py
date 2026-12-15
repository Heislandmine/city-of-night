from pathlib import Path

import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient

from city_of_night import game
from city_of_night.__main__ import main
from city_of_night.web import create_app


def test_トップページにタイトル画面のHTMLが返る(tmp_path: Path):
    response = TestClient(create_app(tmp_path)).get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "<title>City of Night</title>" in response.text
    assert "<h1>City of Night</h1>" in response.text


@pytest.mark.parametrize(
    ("path", "content_type"),
    [
        ("/static/htmx.min.js", "text/javascript"),
        ("/static/app.js", "text/javascript"),
        ("/static/app.css", "text/css"),
    ],
)
def test_タイトル画面が参照する静的ファイルを配信する(
    tmp_path: Path, path, content_type
):
    client = TestClient(create_app(tmp_path))
    assert f'"{path}"' in client.get("/").text
    response = client.get(path)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith(content_type)
    assert response.content


@pytest.mark.parametrize(
    ("argv", "host", "port"),
    [
        (["--web"], "127.0.0.1", 8000),
        (["--web", "--host", "0.0.0.0", "--port", "8123"], "0.0.0.0", 8123),
    ],
)
def test_webオプションで指定した待受先にサーバーを起動する(
    monkeypatch, argv, host, port
):
    calls = []
    monkeypatch.setattr(
        uvicorn, "run", lambda app, **options: calls.append((app, options))
    )
    main(argv)
    [(app, options)] = calls
    assert isinstance(app, FastAPI)
    assert options["host"] == host
    assert options["port"] == port


def test_保存がなければタイトルから新規開始して拠点に入る(tmp_path: Path):
    client = TestClient(create_app(tmp_path))
    assert "新規開始" in client.get("/").text

    response = client.post("/new")

    assert response.status_code == 200
    assert response.url.path == "/"
    assert "1日目" in response.text
    assert "所持金 0" in response.text
    assert "契約中の依頼 なし" in response.text
    assert "本日のセッション 未実施" in response.text


def test_再起動すると新規開始時の自動保存から拠点に戻る(tmp_path: Path):
    TestClient(create_app(tmp_path)).post("/new")

    response = TestClient(create_app(tmp_path)).get("/")

    assert "1日目" in response.text
    assert "新規開始" not in response.text


def test_拠点で手動枠に保存すると枠一覧に日付と所持金が表示される(tmp_path: Path):
    client = TestClient(create_app(tmp_path))
    client.post("/new")

    response = client.post("/save/3")

    assert response.status_code == 200
    assert "枠3に保存しました" in response.text
    page = client.get("/").text
    assert "枠3 1日目 所持金 0" in page
    assert "枠1 空き" in page


def test_タイトルから手動枠をロードすると拠点に入り再起動後も続きから始まる(
    tmp_path: Path,
):
    saved = game.new_game(save_dir=tmp_path)
    saved.next_day()
    saved.next_day()
    saved.save(4)
    client = TestClient(create_app(tmp_path))
    client.post("/new")

    title = client.get("/title").text
    assert "新規開始" in title
    assert "枠4 3日目 所持金 0" in title
    response = client.post("/load/4")

    assert response.url.path == "/"
    assert "3日目" in response.text
    assert "3日目" in TestClient(create_app(tmp_path)).get("/").text


@pytest.mark.parametrize("slot", ["7", "11", "x"])
def test_ロードできない枠を指定しても進行中のゲームは変わらない(tmp_path: Path, slot):
    client = TestClient(create_app(tmp_path))
    client.post("/new")

    response = client.post(f"/load/{slot}")

    assert response.status_code == 404
    assert "1日目" in client.get("/").text


def test_保存できない枠を指定すると理由を表示し枠は作られない(tmp_path: Path):
    client = TestClient(create_app(tmp_path))
    client.post("/new")

    response = client.post("/save/11")

    assert "保存できません：手動保存の枠は1〜10で指定してください" in response.text
    assert "枠11" not in client.get("/").text


def test_拠点からタイトルに移動できる(tmp_path: Path):
    client = TestClient(create_app(tmp_path))
    client.post("/new")

    assert 'href="/title"' in client.get("/").text


def test_web版はsave_dirの保存先を使い旧save_jsonを変更しない(
    monkeypatch, tmp_path: Path
):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "save.json").write_text('{"old": true}', encoding="utf8")
    apps = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **options: apps.append(app))
    main(["--web", "--save-dir", "web-saves"])
    client = TestClient(apps[0])

    client.post("/new")
    client.post("/save/1")
    client.post("/load/1")

    assert "1日目" in TestClient(create_app(tmp_path / "web-saves")).get("/").text
    assert (tmp_path / "save.json").read_text(encoding="utf8") == '{"old": true}'
