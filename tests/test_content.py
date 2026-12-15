import asyncio
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from textual.widgets import Static

from city_of_night import game, start_session
from city_of_night.__main__ import main
from city_of_night.tui import CityOfNight
from city_of_night.web import create_app

from .content import SAMPLE, variant


@pytest.fixture
def selected(tmp_path: Path) -> Path:
    """同じIDで内容の異なる2つのデータのうち、読み込み先に選ぶ方。"""
    variant(tmp_path / "other", "他方")
    return variant(tmp_path / "selected", "選択")


def test_台詞もキャラクターや依頼と同じディレクトリから読み込む(selected: Path):
    data = game.load_definitions(selected)

    assert data.characters["akari"].profile.name == "アカリ選択"
    assert data.requests["akari1"].title == "依頼選択"
    assert data.dialogues["akari"]["talk"]["success"]["below_50"]["0"] == "「口上選択」"


@pytest.mark.parametrize(
    "missing", ["dialogue/akari.json", "requests.json", "characters"]
)
def test_選択先に欠けたファイルを他方のデータで補わない(tmp_path: Path, missing):
    directory = variant(tmp_path / "selected", "選択")
    target = directory / missing
    if target.is_dir():
        for path in target.iterdir():
            path.unlink()
        target.rmdir()
    else:
        target.unlink()

    with pytest.raises(FileNotFoundError):
        game.load_definitions(directory)


def test_Web用のゲームは新規開始とロードで選択先の台詞を使う(
    selected: Path, tmp_path: Path
):
    data = game.load_definitions(selected)
    g = game.new_game(data, tmp_path)
    g.accept_request("akari1")
    assert g.start_session().play_turn("会話").line == "「口上選択」"
    g.finish_session()
    g.next_day()

    loaded = game.load_game(tmp_path, definitions=data)

    assert loaded.people["akari"].character.name == "アカリ選択"
    assert loaded.start_session().play_turn("会話").line == "「口上選択」"


def test_ターミナル版は新規開始と再開で選択先のキャラクターと台詞を使う(
    selected: Path, tmp_path: Path
):
    save = tmp_path / "save.json"
    session = start_session(selected, save)
    assert (session.character.name, session.character.affection) == ("アカリ選択", 10)
    assert session.play_turn("会話").line == "「口上選択」"
    session.finish()

    resumed = start_session(selected, save)

    assert resumed.character.name == "アカリ選択"
    assert resumed.play_turn("会話").line == "「口上選択」"
    fresh = start_session(selected, save, new_game=True)
    assert fresh.character.affection == 10


def test_ターミナル版の再開時に選択先にない人物の台詞を補わない(
    selected: Path, tmp_path: Path
):
    save = tmp_path / "save.json"
    session = start_session(selected, save)
    session.play_turn("会話")
    session.finish()
    (selected / "dialogue" / "akari.json").unlink()

    with pytest.raises(FileNotFoundError):
        start_session(selected, save)


def test_Web版は選択先の依頼と台詞を表示する(selected: Path, tmp_path: Path):
    client = TestClient(create_app(tmp_path, selected))
    client.post("/new")

    assert "依頼選択" in client.get("/").text
    client.post("/accept/akari1")
    client.post("/session/start")
    response = client.post("/session/action/talk", headers={"HX-Request": "true"})

    assert "「口上選択」" in response.text


def test_TUIは選択先のキャラクターで始まる(selected: Path, tmp_path: Path):
    async def check():
        app = CityOfNight(tmp_path / "save.json", selected)
        async with app.run_test() as pilot:
            await pilot.click("#new")
            labels = [str(widget.content) for widget in app.screen.query(Static)]
            assert "アカリ選択  好感度 10" in labels

    asyncio.run(check())


def test_読み込み先を省略しcontentがなければ起動せず案内を表示する(
    monkeypatch, tmp_path: Path, capsys
):
    monkeypatch.chdir(tmp_path)

    with pytest.raises(SystemExit) as error:
        main(["--cli"])

    assert error.value.code == 2
    assert "--content-dir sample_content" in capsys.readouterr().err


def test_読み込み先を指定すると全モードでそのディレクトリを使う(
    monkeypatch, selected: Path
):
    import uvicorn

    apps = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **options: apps.append(app))
    main(["--web", "--content-dir", str(selected), "--save-dir", str(selected.parent)])
    client = TestClient(apps[0])
    client.post("/new")

    assert "依頼選択" in client.get("/").text


def test_サンプルだけで全員分のデータを読み込める():
    data = game.load_definitions(SAMPLE)

    assert set(data.dialogues) == set(data.characters) == {"akari", "mio", "rei"}


def test_ターミナル版はセーブの人物が選択先になければ再開しない(
    selected: Path, tmp_path: Path
):
    save = tmp_path / "save.json"
    session = start_session(selected, save)
    session.play_turn("会話")
    session.finish()
    data = json.loads(save.read_text(encoding="utf-8"))
    save.write_text(json.dumps({**data, "character_id": "nobody"}), encoding="utf-8")

    with pytest.raises(ValueError, match="nobody"):
        start_session(selected, save)
