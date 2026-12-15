import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient

from city_of_night.__main__ import main
from city_of_night.web import create_app


def test_トップページにタイトル画面のHTMLが返る():
    response = TestClient(create_app()).get("/")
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
def test_タイトル画面が参照する静的ファイルを配信する(path, content_type):
    client = TestClient(create_app())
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
