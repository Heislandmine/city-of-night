import asyncio
import sys

import pytest
from textual.app import App
from textual.widgets import Static

from city_of_night import start_session
from city_of_night.__main__ import main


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
