import asyncio
import os
import subprocess
import sys
from pathlib import Path

import pytest
from textual.app import App
from textual.widgets import Button, Log, Static

from city_of_night import start_session
from city_of_night.__main__ import main
from city_of_night.tui import CityOfNight

from .content import SAMPLE


def test_ゲーム終了(tmp_path):
    save = tmp_path / "save.json"
    original = prepare_save(save)

    async def check():
        app = CityOfNight(save, SAMPLE)
        async with app.run_test() as pilot:
            await pilot.click("#quit")
            assert not app.is_running
            assert save.read_bytes() == original

    asyncio.run(check())


def test_上書き承認(tmp_path):
    save = tmp_path / "save.json"
    original = prepare_save(save)

    async def check():
        app = CityOfNight(save, SAMPLE)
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
        app = CityOfNight(save, SAMPLE)
        async with app.run_test() as pilot:
            await pilot.click("#new")
            assert any("上書き" in line for line in labels(app))
            await pilot.press("enter")
            assert "City of Night" in labels(app)
            assert save.read_bytes() == original

    asyncio.run(check())


def prepare_save(save):
    session = start_session(SAMPLE, save)
    session.play_turn("会話")
    session.finish()
    return save.read_bytes()


def test_続きからで保存値を表示(tmp_path):
    save = tmp_path / "save.json"
    original = prepare_save(save)

    async def check():
        app = CityOfNight(save, SAMPLE)
        async with app.run_test() as pilot:
            await pilot.press("enter")
            assert "アカリ  好感度 35" in labels(app)
            assert save.read_bytes() == original

    asyncio.run(check())


def labels(app):
    return [str(w.content) for w in app.screen.query(Static) if w.visible and w.display]


def test_保存なしで新規開始(tmp_path):
    save = tmp_path / "save.json"

    async def check():
        app = CityOfNight(save, SAMPLE)
        async with app.run_test() as pilot:
            await pilot.press("enter")
            assert "アカリ  好感度 30" in labels(app)
            assert not save.exists()

    asyncio.run(check())


def test_タイトルの選択肢(tmp_path):
    async def check():
        app = CityOfNight(tmp_path / "save.json", SAMPLE)
        async with app.run_test():
            assert [str(b.label) for b in app.query(Button) if b.visible] == [
                "続きから",
                "はじめから",
                "ゲーム終了",
            ]

    asyncio.run(check())


def test_保存なしでは続きからを無効にする(tmp_path):
    async def check():
        app = CityOfNight(tmp_path / "save.json", SAMPLE)
        async with app.run_test():
            assert app.query_one("#resume", Button).disabled

    asyncio.run(check())


@pytest.mark.parametrize("has_save", [False, True])
def test_引数なしで起動すると保存せずタイトルを表示する(
    tmp_path, monkeypatch, has_save
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["city_of_night", "--content-dir", str(SAMPLE)])
    save = tmp_path / "save.json"
    original = None
    if has_save:
        session = start_session(SAMPLE, save)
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


@pytest.mark.parametrize("size", [(120, 36), (80, 24)])
def test_操作画面の初期表示(tmp_path, size):
    async def check():
        app = CityOfNight(tmp_path / "save.json", SAMPLE)
        async with app.run_test(size=size) as pilot:
            await pilot.press("enter")
            text = "\n".join(labels(app))
            for part in (
                "アカリ  好感度 30",
                "1ターン目",
                "ムード 20",
                "潤滑 0",
                "装着 なし",
                "環境 なし",
                "PageUp",
                "Enter",
            ):
                assert part in text
            assert [str(b.label) for b in app.screen.query(Button) if b.display] == [
                "基本",
                "装着",
                "環境",
                "その他",
                "1 会話",
                "2 キス",
                "S 詳細",
                "D デバッグ オフ",
                "Esc メニュー",
            ]
            for widget in app.screen.query("Static, Button"):
                if widget.display:
                    assert app.screen.region.contains_region(widget.region)

    asyncio.run(check())


def test_矢印と決定で成否と口上と変化を順に表示(tmp_path):
    async def check():
        app = CityOfNight(tmp_path / "save.json", SAMPLE)
        async with app.run_test() as pilot:
            await pilot.press("enter", "down", "enter", "up", "enter")
            assert "3ターン目  ムード 60  潤滑 0" in labels(app)
            assert "アカリ  好感度 30" in labels(app)
            assert list(app.screen.query_one(Log).lines) == [
                "1ターン目  キス 失敗",
                "「……まだ、そういう気分じゃないの」",
                "変化なし",
                "2ターン目  会話 成功",
                "「ふふっ、そうなんだ」",
                "ムード +40  好感度 +5",
            ]

    asyncio.run(check())


def test_タブを切り替えて装着と環境を操作(tmp_path):
    async def check():
        app = CityOfNight(tmp_path / "save.json", SAMPLE)
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.press("enter", "left", "enter", "1")
            assert "該当コマンドなし" in labels(app)
            await pilot.press("shift+tab", "1", "9")
            assert "装着 なし    環境 照明" in labels(app)
            await pilot.click("#tab-1")
            await pilot.click("#action-0")
            assert "装着 香水    環境 照明" in labels(app)
            await pilot.press("tab", "1", "right", "right")
            assert "装着 香水    環境 なし" in labels(app)
            assert "4ターン目  ムード 40  潤滑 0" in labels(app)
            assert str(app.screen.query_one("#action-0", Button).label) == "1 会話"

    asyncio.run(check())


def test_自動実行と選択行動の変化を区別する(tmp_path):
    async def check():
        app = CityOfNight(tmp_path / "save.json", SAMPLE)
        async with app.run_test() as pilot:
            await pilot.press("enter", "tab", "1", "shift+tab", "1")
            assert list(app.screen.query_one(Log).lines) == [
                "1ターン目  香水装着 成功",
                "「香水をつけたよ」",
                "装着 香水",
                "2ターン目  【自動】香水",
                "「いい香りだね」",
                "ムード +10",
                "2ターン目  会話 成功",
                "「ふふっ、そうなんだ」",
                "ムード +40  好感度 +5",
            ]

    asyncio.run(check())


def test_キス成功時の変化(tmp_path):
    async def check():
        app = CityOfNight(tmp_path / "save.json", SAMPLE)
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.press("enter", "1", "2")
            log = app.screen.query_one(Log)
            assert list(log.lines[-2:]) == [
                "ムード +11.1  好感度 +10  潤滑 +0.0275",
                "M快感 +0.055  M経験 +5.5",
            ]
            assert log.max_scroll_x == 0

    asyncio.run(check())


@pytest.mark.parametrize("size", [(120, 36), (80, 24)])
def test_行動ログだけを読み返す(tmp_path, size):
    async def check():
        app = CityOfNight(tmp_path / "save.json", SAMPLE)
        async with app.run_test(size=size) as pilot:
            await pilot.press("enter", *(["1"] * 16))
            log = app.screen.query_one(Log)
            assert log.scroll_y == log.max_scroll_y > 0
            status = app.screen.query_one("#status", Static)
            position = status.region
            await pilot.press("pageup")
            assert log.scroll_y < log.max_scroll_y
            assert status.region == position
            await pilot.press("pagedown")
            assert log.scroll_y == log.max_scroll_y
            await pilot.click(log, offset=(log.size.width - 1, 1))
            await pilot.pause()
            assert log.scroll_y < log.max_scroll_y
            await pilot.press("end")
            assert log.scroll_y == log.max_scroll_y
            assert "17ターン目" in str(status.content)

    asyncio.run(check())


def test_固定欄はムードを小数第2位まで潤滑を第4位まで表示(tmp_path):
    async def check():
        app = CityOfNight(tmp_path / "save.json", SAMPLE)
        async with app.run_test() as pilot:
            await pilot.press("enter", "1", "2", "2")
            assert "4ターン目  ムード 82.31  潤滑 0.0578" in labels(app)

    asyncio.run(check())


def test_累積快感の繰り越し時も行動で得た快感を表示(tmp_path):
    async def check():
        app = CityOfNight(tmp_path / "save.json", SAMPLE)
        async with app.run_test() as pilot:
            await pilot.press("enter", "1", *(["2"] * 14))
            assert app.screen.query_one(Log).lines[-1] == "M快感 +0.075  M経験 +7.5"

    asyncio.run(check())


@pytest.mark.parametrize("size", [(120, 36), (80, 24)])
def test_詳細を開いて同じターンに戻る(tmp_path, size):
    async def check():
        app = CityOfNight(tmp_path / "save.json", SAMPLE)
        async with app.run_test(size=size) as pilot:
            await pilot.press("enter", "1", "2", "s")
            lines = labels(app)
            assert "アビリティ  B Lv.0  C Lv.0  V Lv.0  A Lv.0  M Lv.0" in lines
            assert "経験  B 0  C 0  V 0  A 0  M 0" in lines
            assert "累積快感  B 0  C 0  V 0  A 0  M 0.055" in lines
            assert "獲得経験  B 0  C 0  V 0  A 0  M 5.5" in lines
            assert "好感度増減量 +15" in lines
            await pilot.press("escape")
            assert "3ターン目  ムード 71.1  潤滑 0.0275" in labels(app)

    asyncio.run(check())


@pytest.mark.parametrize("size", [(120, 36), (80, 24)])
def test_クリックで詳細を開閉する(tmp_path, size):
    async def check():
        app = CityOfNight(tmp_path / "save.json", SAMPLE)
        async with app.run_test(size=size) as pilot:
            await pilot.press("enter")
            await pilot.click("#details")
            assert "好感度増減量 0" in labels(app)
            await pilot.click("#back")
            assert "1ターン目  ムード 20  潤滑 0" in labels(app)

    asyncio.run(check())


@pytest.mark.parametrize("size", [(120, 36), (80, 24)])
def test_デバッグ中の行動だけに判定と効果を残す(tmp_path, size):
    async def check():
        app = CityOfNight(tmp_path / "save.json", SAMPLE)
        async with app.run_test(size=size) as pilot:
            await pilot.press("enter", "1", "d")
            log = app.screen.query_one(Log)
            assert "【判定と効果】" not in log.lines
            assert "2ターン目  ムード 60  潤滑 0" in labels(app)
            await pilot.press("2")
            assert "コマンド実行力 60  実行難度 50" in log.lines
            assert "ムード 直接 10  間接 1.1" in log.lines
            assert log.max_scroll_x == 0
            previous = list(log.lines)
            await pilot.press("d", "1")
            assert list(log.lines[: len(previous)]) == previous
            assert list(log.lines).count("【判定と効果】") == 1
            assert "4ターン目" in " ".join(labels(app))

    asyncio.run(check())


@pytest.mark.parametrize("size", [(120, 36), (80, 24)])
def test_クリックでデバッグ表示を切り替える(tmp_path, size):
    async def check():
        app = CityOfNight(tmp_path / "save.json", SAMPLE)
        async with app.run_test(size=size) as pilot:
            await pilot.press("enter")
            await pilot.click("#debug")
            assert (
                str(app.screen.query_one("#debug", Button).label) == "D デバッグ オン"
            )
            await pilot.press("2")
            assert "拒絶感 発生なし" in app.screen.query_one(Log).lines
            await pilot.click("#debug")
            assert (
                str(app.screen.query_one("#debug", Button).label) == "D デバッグ オフ"
            )
            assert "2ターン目  ムード 20  潤滑 0" in labels(app)

    asyncio.run(check())


@pytest.mark.parametrize("size", [(120, 36), (80, 24)])
def test_デバッグで自動実行後のムードと判定時の実行力を区別する(tmp_path, size):
    async def check():
        app = CityOfNight(tmp_path / "save.json", SAMPLE)
        async with app.run_test(size=size) as pilot:
            await pilot.press("enter", "tab", "1", "left", "d", "2")
            lines = list(app.screen.query_one(Log).lines)
            assert lines.index("ムード 30") < lines.index("2ターン目  キス 失敗")
            assert "コマンド実行力 20  実行難度 50" in lines

    asyncio.run(check())


def test_メニューで詳細を開いて行動せず戻る(tmp_path):
    async def check():
        app = CityOfNight(tmp_path / "save.json", SAMPLE)
        async with app.run_test() as pilot:
            await pilot.press("enter", "escape")
            assert [str(b.label) for b in app.screen.query(Button)] == [
                "戻る",
                "詳細",
                "セッション終了",
                "タイトル",
                "ゲーム終了",
            ]
            assert app.screen.query_one("#finish", Button).disabled
            await pilot.click("#details")
            assert "【アカリの詳細】" in labels(app)
            await pilot.press("escape", "escape")
            assert any("1ターン目" in line for line in labels(app))
            await pilot.press("1")
            await pilot.click("#menu")
            assert not app.screen.query_one("#finish", Button).disabled
            await pilot.click("#back")
            assert any("2ターン目" in line for line in labels(app))

    asyncio.run(check())


@pytest.mark.parametrize("destination", ["title", "quit", "q"])
def test_行動後の破棄は取消が初期選択(tmp_path, destination):
    save = tmp_path / "save.json"
    original = prepare_save(save)

    async def check():
        app = CityOfNight(save, SAMPLE)
        async with app.run_test() as pilot:
            await pilot.press("enter", "2")
            if destination == "q":
                await pilot.press("q")
            else:
                await pilot.press("escape")
                await pilot.click("#" + destination)
            assert any("破棄" in line for line in labels(app))
            await pilot.press("enter")
            if destination != "q":
                await pilot.press("escape")
            assert any("2ターン目" in line for line in labels(app))
            await pilot.press("1", "escape")
            await pilot.click("#" + ("title" if destination == "title" else "quit"))
            await pilot.click("#confirm")
            if destination == "title":
                assert "City of Night" in labels(app)
            else:
                assert not app.is_running
            assert save.read_bytes() == original

    asyncio.run(check())


def test_保存した成長を表示して次のセッションを開始(tmp_path):
    save = tmp_path / "save.json"

    async def check():
        app = CityOfNight(save, SAMPLE)
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.press(
                "enter", "1", *(["2"] * 11), "escape", "tab", "tab", "enter"
            )
            result = labels(app)
            assert "【終了結果】" in result
            assert "好感度  30  +70  100" in result
            assert any(line.startswith("M経験  0  +") for line in result)
            assert "Mアビリティ  Lv.0  +2  Lv.2" in result
            assert "キスの必要ムード  50  -30  20" in result
            assert start_session(SAMPLE, save).character.ability_levels["M"] == 2
            await pilot.click("#next")
            assert "アカリ  好感度 100" in labels(app)
            assert any("1ターン目  ムード 20" in line for line in labels(app))
            await pilot.press("s")
            assert "好感度増減量 0" in labels(app)

    asyncio.run(check())


@pytest.mark.parametrize("destination", ["title", "quit"])
def test_変更なしのリザルトから戻るか終了する(tmp_path, destination):
    save = tmp_path / "save.json"

    async def check():
        app = CityOfNight(save, SAMPLE)
        async with app.run_test() as pilot:
            await pilot.press("enter", "2", "escape")
            await pilot.click("#finish")
            assert "変更なし" in labels(app)
            await pilot.click("#" + destination)
            if destination == "title":
                assert "City of Night" in labels(app)
                await pilot.press("enter")
                assert "アカリ  好感度 30" in labels(app)
            else:
                assert not app.is_running

    asyncio.run(check())


def test_保存失敗後に同じセッションで再試行(tmp_path):
    save = tmp_path / "missing" / "save.json"

    async def check():
        app = CityOfNight(save, SAMPLE)
        async with app.run_test() as pilot:
            await pilot.press("enter", "1", "escape")
            await pilot.click("#finish")
            assert any("保存に失敗" in line for line in labels(app))
            assert "【終了結果】" not in labels(app)
            assert not save.exists()
            await pilot.press("escape")
            assert any("2ターン目" in line for line in labels(app))
            save.parent.mkdir()
            await pilot.press("escape")
            await pilot.click("#finish")
            assert "好感度  30  +5  35" in labels(app)
            assert start_session(SAMPLE, save).character.affection == 35

    asyncio.run(check())


@pytest.mark.parametrize(
    ("initial_size", "resized_size"),
    [((120, 36), (80, 24)), ((80, 24), (120, 36))],
)
def test_リサイズ後も操作画面とセッションを維持する(
    tmp_path, initial_size, resized_size
):
    async def check():
        app = CityOfNight(tmp_path / "save.json", SAMPLE)
        async with app.run_test(size=initial_size) as pilot:
            await pilot.press("enter", "1", "2")
            await pilot.resize_terminal(*resized_size)
            assert app.size == resized_size
            assert "3ターン目  ムード 71.1  潤滑 0.0275" in labels(app)
            for widget in app.screen.query("Static, Button"):
                if widget.display:
                    assert app.screen.region.contains_region(widget.region)
            assert app.screen.query_one(Log).max_scroll_x == 0
            assert "「……ちょっと照れるね」" in app.screen.query_one(Log).lines
            await pilot.click("#menu")
            await pilot.click("#finish")
            assert "好感度  30  +15  45" in labels(app)
            await pilot.click("#next")
            for attempt in range(2):
                if attempt:
                    await pilot.press("1", "escape")
                    await pilot.click("#title")
                    await pilot.click("#confirm")
                    await pilot.click("#resume")
                assert "アカリ  好感度 45" in labels(app)
                assert "1ターン目  ムード 20  潤滑 0" in labels(app)
                assert not app.screen.query_one(Log).lines
                await pilot.press("s")
                assert "経験  B 0  C 0  V 0  A 0  M 5.5" in labels(app)
                assert "好感度増減量 0" in labels(app)
                await pilot.press("escape")

    asyncio.run(check())


def run_cli_with_save(save, commands):
    root = Path(__file__).resolve().parents[1]
    return subprocess.run(
        [sys.executable, "-X", "utf8", "-m", "city_of_night", "--cli"]
        + ["--content-dir", str(SAMPLE)],
        input=commands,
        check=True,
        capture_output=True,
        encoding="utf-8",
        timeout=10,
        cwd=save.parent,
        env=os.environ | {"PYTHONPATH": str(root)},
    ).stdout


def test_TUIで保存した永続状態をCLIが引き継ぐ(tmp_path):
    save = tmp_path / "save.json"

    async def play_and_save():
        app = CityOfNight(save, SAMPLE)
        async with app.run_test() as pilot:
            await pilot.press("enter", "1", "2", "escape")
            await pilot.click("#finish")

    asyncio.run(play_and_save())
    output = run_cli_with_save(save, "")
    assert "好感度 45" in output
    assert "経験  B 0  C 0  V 0  A 0  M 5.5" in output
    assert "1ターン目" in output
    assert "ムード 20" in output
    assert "行動履歴 なし" in output


def test_CLIで保存した永続状態をTUIが引き継ぐ(tmp_path):
    save = tmp_path / "save.json"
    run_cli_with_save(save, "会話\n終了\nゲーム終了\n")

    async def resume():
        app = CityOfNight(save, SAMPLE)
        async with app.run_test() as pilot:
            await pilot.press("enter")
            assert "アカリ  好感度 35" in labels(app)
            assert "1ターン目  ムード 20  潤滑 0" in labels(app)
            await pilot.press("s")
            assert "好感度増減量 0" in labels(app)

    asyncio.run(resume())
