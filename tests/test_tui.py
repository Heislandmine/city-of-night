import asyncio
import sys

import pytest
from textual.app import App
from textual.widgets import Button, Static

from city_of_night import start_session
from city_of_night.__main__ import main
from city_of_night.tui import CityOfNight


def test_ゲーム終了(tmp_path):
    save = tmp_path / "save.json"
    original = prepare_save(save)

    async def check():
        app = CityOfNight(save)
        async with app.run_test() as pilot:
            await pilot.click("#quit")
            assert not app.is_running
            assert save.read_bytes() == original

    asyncio.run(check())


def test_上書き承認(tmp_path):
    save = tmp_path / "save.json"
    original = prepare_save(save)

    async def check():
        app = CityOfNight(save)
        async with app.run_test() as pilot:
            await pilot.click("#new")
            await pilot.click("#confirm")
            assert "アカリ  好感度 30" in labels(app)
            assert save.read_bytes() == original

    asyncio.run(check())


def test_上書き取消(tmp_path):
    save = tmp_path / "save.json"
    original = prepare_save(save)

    async def check():
        app = CityOfNight(save)
        async with app.run_test() as pilot:
            await pilot.click("#new")
            assert any("上書き" in line for line in labels(app))
            await pilot.press("enter")
            assert "City of Night" in labels(app)
            assert save.read_bytes() == original

    asyncio.run(check())


def prepare_save(save):
    session = start_session(save)
    session.play_turn("会話")
    session.finish()
    return save.read_bytes()


def test_続きからで保存値を表示(tmp_path):
    save = tmp_path / "save.json"
    original = prepare_save(save)

    async def check():
        app = CityOfNight(save)
        async with app.run_test() as pilot:
            await pilot.press("enter")
            assert "アカリ  好感度 35" in labels(app)
            assert save.read_bytes() == original

    asyncio.run(check())


def labels(app):
    return [str(w.content) for w in app.screen.query(Static) if w.visible]


def test_保存なしで新規開始(tmp_path):
    save = tmp_path / "save.json"

    async def check():
        app = CityOfNight(save)
        async with app.run_test() as pilot:
            await pilot.press("enter")
            assert "アカリ  好感度 30" in labels(app)
            assert not save.exists()

    asyncio.run(check())


def test_タイトルの選択肢(tmp_path):
    async def check():
        app = CityOfNight(tmp_path / "save.json")
        async with app.run_test():
            assert [str(b.label) for b in app.query(Button) if b.visible] == [
                "続きから",
                "はじめから",
                "ゲーム終了",
            ]

    asyncio.run(check())


def test_保存なしでは続きからを無効にする(tmp_path):
    async def check():
        app = CityOfNight(tmp_path / "save.json")
        async with app.run_test():
            assert app.query_one("#resume", Button).disabled

    asyncio.run(check())


@pytest.mark.parametrize("has_save", [False, True])
def test_引数なしで起動すると保存せずタイトルを表示する(
    tmp_path, monkeypatch, has_save
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["city_of_night"])
    save = tmp_path / "save.json"
    original = None
    if has_save:
        session = start_session(save)
        session.play_turn("会話")
        session.finish()
        original = save.read_bytes() + b"\n"
        save.write_bytes(original)
    titles = []

    async def inspect_title(app):
        async with app.run_test():
            titles.extend(
                str(widget.content) for widget in app.query(Static) if widget.visible
            )

    monkeypatch.setattr(App, "run", lambda app: asyncio.run(inspect_title(app)))
    main()
    assert "City of Night" in titles
    if original is not None:
        assert save.read_bytes() == original
    else:
        assert not save.exists()
