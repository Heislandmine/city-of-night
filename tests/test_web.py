import re
from dataclasses import replace
from pathlib import Path
from types import MappingProxyType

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


def _section(html: str, section_id: str) -> str:
    match = re.search(rf'<section id="{section_id}".*?</section>', html, re.DOTALL)
    assert match is not None, f"#{section_id} がない"
    return match.group()


def test_拠点に初期3候補と受注前に公開する項目を表示する(tmp_path: Path):
    client = TestClient(create_app(tmp_path))

    requests = _section(client.post("/new").text, "requests")

    for title in ["初めての朗読", "夜景の下見", "音合わせ"]:
        assert f"<summary>{title}</summary>" in requests
    assert requests.count("<details") == 3
    for text in [
        "初めての朗読に向けてアカリと信頼を築く。",
        "アカリ 24歳 書店員",
        "休日は朗読会に通う。",
        "契約期間 3日",
        "好感度 40以上 100 G",
        "Mアビリティ Lv1以上 150 G",
        "全達成ボーナス 50 G",
    ]:
        assert text in requests


def test_受注すると契約中の対象者の状態と目標の達成状況を表示する(tmp_path: Path):
    saved = game.new_game(save_dir=tmp_path)
    akari = saved.people["akari"]
    saved.update_person(replace(akari.character, affection=45.5), 72)
    saved.autosave()
    client = TestClient(create_app(tmp_path))

    response = client.post("/accept/akari1")

    assert response.status_code == 200
    assert response.url.path == "/"
    assert "契約中の依頼 初めての朗読" in response.text
    assert "残り日数 3" in response.text
    contract = _section(response.text, "contract")
    for text in [
        "体力 72/100",
        "好感度 45.5",
        "B Lv0",
        "M Lv0",
        "好感度 40以上 達成",
        "Mアビリティ Lv1以上 未達成",
    ]:
        assert text in contract


def test_受注を自動保存し再起動後も契約が続く(tmp_path: Path):
    TestClient(create_app(tmp_path)).post("/new")
    TestClient(create_app(tmp_path)).post("/accept/mio1")

    page = TestClient(create_app(tmp_path)).get("/").text

    assert "契約中の依頼 音合わせ" in page
    assert "体力 90/90" in _section(page, "contract")


@pytest.mark.parametrize(
    ("request_id", "reason"),
    [("rei1", "すでに契約中です"), ("akari1", "すでに契約中です")],
)
def test_契約中に受注すると拒否し契約は変わらない(tmp_path: Path, request_id, reason):
    client = TestClient(create_app(tmp_path))
    client.post("/new")
    client.post("/accept/akari1")

    response = client.post(f"/accept/{request_id}")

    assert response.status_code == 409
    assert f"受注できません：{reason}" in response.text
    assert "契約中の依頼 初めての朗読" in client.get("/").text


@pytest.mark.parametrize("request_id", ["akari2", "unknown"])
def test_候補にない依頼は受注できない(tmp_path: Path, request_id):
    client = TestClient(create_app(tmp_path))
    client.post("/new")

    response = client.post(f"/accept/{request_id}")

    assert response.status_code == 409
    assert "受注できません：候補にない依頼です" in response.text
    assert "契約中の依頼 なし" in client.get("/").text


def test_受注の自動保存に失敗すると受注前に戻り再試行できる(tmp_path: Path):
    client = TestClient(create_app(tmp_path))
    client.post("/new")
    auto = tmp_path / "auto.json"
    auto.unlink()
    auto.mkdir()

    response = client.post("/accept/akari1")

    assert response.status_code == 503
    assert "自動保存に失敗しました。もう一度受注してください" in response.text
    assert "契約中の依頼 なし" in client.get("/").text

    auto.rmdir()
    retried = client.post("/accept/akari1")

    assert "契約中の依頼 初めての朗読" in retried.text
    assert "契約中の依頼 初めての朗読" in TestClient(create_app(tmp_path)).get("/").text


def test_契約中は受注ボタンを出さず契約中の依頼を候補から除く(tmp_path: Path):
    client = TestClient(create_app(tmp_path))
    before = _section(client.post("/new").text, "requests")
    for request_id in ["akari1", "rei1", "mio1"]:
        assert f'action="/accept/{request_id}"' in before

    after = _section(client.post("/accept/akari1").text, "requests")

    assert "/accept/" not in after
    assert "初めての朗読" not in after
    assert "<summary>夜景の下見</summary>" in after
    assert "<summary>音合わせ</summary>" in after


def _assert_hides_private(html: str) -> None:
    """受注前の応答に、育成で変わる状態と達成状況が含まれないことを確かめる。"""
    assert 'id="contract"' not in html
    for text in ["体力", "52.25", "63", "Lv1 ", "B Lv", "未達成"]:
        assert text not in html


def test_再登場した人物の状態は受注前のHTMLと拒否の応答に含めない(tmp_path: Path):
    saved = game.new_game(save_dir=tmp_path)
    akari = saved.people["akari"].character
    levels = MappingProxyType({**akari.ability_levels, "M": 1})
    saved.update_person(replace(akari, affection=52.25, ability_levels=levels), 63)
    saved.accept_request("akari1")
    assert saved.settle().completed
    client = TestClient(create_app(tmp_path))

    page = client.get("/").text
    rejected = client.post("/accept/akari3")

    assert "<summary>二人で読む物語</summary>" in page
    assert "アカリ 24歳 書店員" in page
    _assert_hides_private(page)
    assert rejected.status_code == 409
    _assert_hides_private(rejected.text)
