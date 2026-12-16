import os
import re
import socket
import subprocess
import sys
import time
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import (
    Browser,
    BrowserContext,
    ConsoleMessage,
    Dialog,
    Locator,
    Page,
    Playwright,
    expect,
    sync_playwright,
)

from .content import SAMPLE

ROOT = Path(__file__).resolve().parents[1]

ENGINES = ["chromium", "firefox"]
VIEWPORTS = {
    "デスクトップPC": {"width": 1920, "height": 1080, "touch": False},
    "ノートPC": {"width": 1366, "height": 768, "touch": False},
    "スマートフォン標準": {"width": 390, "height": 844, "touch": True},
    "スマートフォン小型": {"width": 360, "height": 640, "touch": True},
}


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _wait_until_ready(url: str, server: subprocess.Popen[bytes], log: Path) -> None:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if server.poll() is not None:
            raise RuntimeError(f"Web版が終了した: {log.read_text(encoding='utf-8')}")
        try:
            with urllib.request.urlopen(url, timeout=1):
                return
        except OSError:
            time.sleep(0.1)
    raise TimeoutError(f"Web版が起動しない: {url}")


@contextmanager
def _serve(workdir: Path, *options: str) -> Iterator[str]:
    port = _free_port()
    log = workdir / "server.log"
    with log.open("wb") as output:
        server = subprocess.Popen(
            [sys.executable, "-X", "utf8", "-m", "city_of_night", "--web"]
            + ["--content-dir", str(SAMPLE)]
            + ["--port", str(port), *options],
            cwd=workdir,
            env={**os.environ, "PYTHONPATH": str(ROOT)},
            stdout=output,
            stderr=subprocess.STDOUT,
        )
    url = f"http://127.0.0.1:{port}"
    try:
        _wait_until_ready(url, server, log)
        yield url
    finally:
        server.terminate()
        server.wait(timeout=10)


@pytest.fixture(scope="module")
def base_url(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    with _serve(tmp_path_factory.mktemp("web")) as url:
        yield url


@pytest.fixture
def fresh_url(tmp_path: Path) -> Iterator[str]:
    """保存データのない状態で起動した専用のサーバー"""
    with _serve(tmp_path) as url:
        yield url


@pytest.fixture(scope="module")
def playwright() -> Iterator[Playwright]:
    with sync_playwright() as instance:
        yield instance


@pytest.fixture(scope="module", params=ENGINES)
def browser(
    request: pytest.FixtureRequest, playwright: Playwright
) -> Iterator[Browser]:
    instance = getattr(playwright, request.param).launch()
    yield instance
    instance.close()


@pytest.mark.parametrize("viewport", VIEWPORTS)
def test_タイトル画面がはみ出さずに表示される(
    browser: Browser, base_url: str, viewport
):
    size = VIEWPORTS[viewport]
    context = browser.new_context(
        viewport={"width": size["width"], "height": size["height"]},
        has_touch=size["touch"],
    )
    page = context.new_page()
    messages: list[ConsoleMessage] = []
    errors: list[str] = []
    page.on("console", messages.append)
    page.on("pageerror", lambda error: errors.append(str(error)))
    try:
        page.goto(f"{base_url}/title")
        heading = page.get_by_role("heading", name="City of Night", level=1)
        heading.wait_for()
        box = heading.bounding_box()
        assert box is not None
        assert 0 <= box["x"] and box["x"] + box["width"] <= size["width"]
        assert 0 <= box["y"] and box["y"] + box["height"] <= size["height"]
        assert page.evaluate("document.documentElement.scrollWidth") <= size["width"]
        assert page.evaluate("typeof window.htmx?.version") == "string"
        assert (
            page.evaluate("matchMedia('(any-pointer: coarse)').matches")
            is size["touch"]
        )
        assert [m.text for m in messages if m.type == "error"] == []
        assert errors == []
    finally:
        context.close()


def _new_context(browser: Browser, viewport: str) -> BrowserContext:
    size = VIEWPORTS[viewport]
    return browser.new_context(
        viewport={"width": size["width"], "height": size["height"]},
        has_touch=size["touch"],
    )


def _press(locator: Locator, touch: bool) -> None:
    if touch:
        locator.tap()
    else:
        locator.click()


def _watch(page: Page) -> list[str]:
    """コンソールのエラーとページの例外を集める。"""
    problems: list[str] = []
    page.on(
        "console",
        lambda m: problems.append(m.text) if m.type == "error" else None,
    )
    page.on("pageerror", lambda error: problems.append(str(error)))
    return problems


def _assert_fits(page: Page, width: int) -> None:
    assert page.evaluate("document.documentElement.scrollWidth") <= width


def _slot(page: Page, label: str) -> Locator:
    return page.get_by_role("listitem").filter(has_text=re.compile(rf"^\s*{label}\s"))


def _menu(page: Page, name: str) -> Locator:
    """拠点のフッターにある入口の見出し。"""
    return page.locator("#home-menu > details > summary").filter(
        has_text=re.compile(rf"^{name}$")
    )


def _expand(summary: Locator, touch: bool) -> None:
    """折りたたみが閉じていれば見出しを押して開く。"""
    if not summary.evaluate("element => element.parentElement.open"):
        _press(summary, touch)


def _open_slots(page: Page, touch: bool) -> None:
    """拠点の保存とロード、またはタイトルのロード一覧を開く。"""
    _expand(page.locator("#slots > summary"), touch)


@pytest.mark.parametrize("viewport", VIEWPORTS)
def test_保存した進行を別のブラウザで再読込しタイトルからロードできる(
    browser: Browser, fresh_url: str, viewport
):
    size = VIEWPORTS[viewport]
    touch = size["touch"]
    first = _new_context(browser, viewport)
    second = _new_context(browser, viewport)
    try:
        page = first.new_page()
        problems = _watch(page)
        saves: list[str] = []
        page.on(
            "request",
            lambda request: (
                saves.append(request.url) if "/save/" in request.url else None
            ),
        )
        page.goto(fresh_url)
        _press(page.get_by_role("button", name="新規開始"), touch)
        expect(page.get_by_text("1日目", exact=True)).to_be_visible()
        expect(page.get_by_text("本日のセッション 未実施")).to_be_visible()
        _assert_fits(page, size["width"])

        _open_slots(page, touch)
        slot1 = _slot(page, "枠1")
        _press(slot1.get_by_role("button", name="保存"), touch)
        expect(page.get_by_role("status")).to_have_text("枠1に保存しました")
        expect(slot1).to_contain_text("枠1 1日目 所持金 0")

        # 保存済みの枠への保存は、取り消すと送信しない
        dialogs: list[str] = []

        def dismiss(dialog: Dialog) -> None:
            dialogs.append(dialog.message)
            dialog.dismiss()

        page.once("dialog", dismiss)
        _press(slot1.get_by_role("button", name="保存"), touch)
        expect(page.get_by_role("status")).to_have_text("枠1に保存しました")
        assert dialogs == ["枠1に上書き保存しますか？"]
        assert saves == [f"{fresh_url}/save/1"]

        other = second.new_page()
        problems += _watch(other)
        other.goto(fresh_url)
        expect(other.get_by_text("1日目", exact=True)).to_be_visible()
        _open_slots(other, touch)
        expect(_slot(other, "枠1")).to_contain_text("枠1 1日目 所持金 0")
        other.reload()
        expect(other.get_by_text("1日目", exact=True)).to_be_visible()

        _press(other.get_by_role("link", name="タイトルへ"), touch)
        expect(
            other.get_by_role("heading", name="City of Night", level=1)
        ).to_be_visible()
        _assert_fits(other, size["width"])
        other.once("dialog", lambda dialog: dialog.accept())
        _open_slots(other, touch)
        _press(_slot(other, "枠1").get_by_role("button", name="ロード"), touch)
        expect(other.get_by_text("1日目", exact=True)).to_be_visible()
        assert other.url == f"{fresh_url}/"
        assert problems == []
    finally:
        first.close()
        second.close()


@pytest.mark.parametrize("viewport", VIEWPORTS)
def test_拠点で依頼の詳細を開いて受注し育成目標を確認できる(
    browser: Browser, fresh_url: str, viewport
):
    size = VIEWPORTS[viewport]
    touch = size["touch"]
    context = _new_context(browser, viewport)
    try:
        page = context.new_page()
        problems = _watch(page)
        page.goto(fresh_url)
        _press(page.get_by_role("button", name="新規開始"), touch)

        _expand(_menu(page, "依頼一覧"), touch)
        requests = page.locator("#requests")
        offer = requests.get_by_role("listitem").filter(has_text="夜景の下見")
        expect(offer.get_by_text("レイ 28歳 写真家")).to_be_hidden()
        _press(offer.get_by_text("夜景の下見", exact=True), touch)
        expect(offer.get_by_text("レイ 28歳 写真家")).to_be_visible()
        expect(offer.get_by_text("好感度 30以上 100 G")).to_be_visible()
        _assert_fits(page, size["width"])

        _press(offer.get_by_role("button", name="受注"), touch)
        expect(page.get_by_text("契約中の依頼 夜景の下見", exact=True)).to_be_visible()
        contract = page.locator("#contract")
        expect(contract.get_by_text("体力 110/110")).to_be_visible()
        expect(contract.get_by_text("好感度 30以上 未達成")).to_be_visible()
        expect(requests.get_by_role("button", name="受注")).to_have_count(0)
        _assert_fits(page, size["width"])
        assert problems == []
    finally:
        context.close()


@pytest.mark.parametrize("viewport", VIEWPORTS)
def test_拠点のフッターは入口だけを見せ1項目ずつ開閉できる(
    browser: Browser, fresh_url: str, viewport
):
    size = VIEWPORTS[viewport]
    touch = size["touch"]
    context = _new_context(browser, viewport)
    try:
        page = context.new_page()
        problems = _watch(page)
        page.goto(fresh_url)
        _press(page.get_by_role("button", name="新規開始"), touch)

        offer = page.get_by_text("夜景の下見", exact=True)
        slot1 = _slot(page, "枠1")
        font_size = page.get_by_label("文字サイズ")
        for name in ["依頼一覧", "保存とロード", "設定"]:
            expect(_menu(page, name)).to_be_visible()
        expect(page.get_by_role("link", name="タイトルへ")).to_be_visible()
        expect(page.get_by_role("button", name="翌日へ")).to_be_visible()
        for content in [offer, slot1, font_size]:
            expect(content).to_be_hidden()
        _assert_fits(page, size["width"])

        _press(_menu(page, "依頼一覧"), touch)
        expect(offer).to_be_visible()
        _press(_menu(page, "保存とロード"), touch)
        expect(slot1).to_be_visible()
        expect(offer).to_be_hidden()
        _press(_menu(page, "設定"), touch)
        expect(font_size).to_be_visible()
        expect(slot1).to_be_hidden()
        expect(page.get_by_role("button", name="翌日へ")).to_be_visible()
        _assert_fits(page, size["width"])
        _press(_menu(page, "設定"), touch)
        expect(font_size).to_be_hidden()
        assert problems == []
    finally:
        context.close()


@pytest.mark.parametrize("viewport", VIEWPORTS)
def test_タイトル画面のロード一覧は見出しだけを見せ開閉できる(
    browser: Browser, fresh_url: str, viewport
):
    size = VIEWPORTS[viewport]
    touch = size["touch"]
    context = _new_context(browser, viewport)
    try:
        page = context.new_page()
        problems = _watch(page)
        page.goto(f"{fresh_url}/title")

        heading = page.locator("#slots > summary")
        auto = _slot(page, "自動")
        expect(heading).to_have_text("ロード")
        expect(auto).to_be_hidden()
        _press(heading, touch)
        expect(auto).to_be_visible()
        _assert_fits(page, size["width"])
        _press(heading, touch)
        expect(auto).to_be_hidden()
        assert problems == []
    finally:
        context.close()


def _start_session(page: Page, url: str, touch: bool) -> None:
    page.goto(url)
    _press(page.get_by_role("button", name="新規開始"), touch)
    _expand(_menu(page, "依頼一覧"), touch)
    offer = (
        page.locator("#requests").get_by_role("listitem").filter(has_text="夜景の下見")
    )
    _press(offer.get_by_text("夜景の下見", exact=True), touch)
    _press(offer.get_by_role("button", name="受注"), touch)
    _press(page.get_by_role("button", name="セッション開始"), touch)
    expect(page.get_by_text("1ターン目", exact=True)).to_be_visible()


def _command(page: Page, number: int) -> Locator:
    return page.locator(f'#commands button[data-number="{number}"]')


@pytest.mark.parametrize(
    "viewport", [name for name, size in VIEWPORTS.items() if not size["touch"]]
)
def test_キーボードだけで番号入力と矢印でコマンドを実行しセッションを終える(
    browser: Browser, fresh_url: str, viewport
):
    context = _new_context(browser, viewport)
    other = _new_context(browser, viewport)
    try:
        page = context.new_page()
        problems = _watch(page)
        _start_session(page, fresh_url, False)
        keyboard = page.keyboard
        number_input = page.locator("#number-input")
        expect(number_input).to_be_hidden()

        keyboard.press("1")
        expect(number_input).to_be_visible()
        expect(number_input).to_contain_text("1")
        expect(_command(page, 1)).to_have_class(re.compile(r"\bmatch\b"))
        keyboard.press("1")
        expect(number_input).to_contain_text("11")
        expect(_command(page, 11)).to_have_class(re.compile(r"\bmatch\b"))
        expect(_command(page, 1)).not_to_have_class(re.compile(r"\bmatch\b"))
        keyboard.press("Backspace")
        expect(_command(page, 1)).to_have_class(re.compile(r"\bmatch\b"))
        keyboard.press("Escape")
        expect(number_input).to_be_hidden()
        expect(_command(page, 1)).not_to_have_class(re.compile(r"\bmatch\b"))

        # 複数桁の番号をEnterで確定すると、同じ番号のまま解除に変わる
        keyboard.type("11")
        keyboard.press("Enter")
        expect(page.get_by_text("2ターン目", exact=True)).to_be_visible()
        expect(_command(page, 11)).to_have_text("11 香水解除")
        expect(number_input).to_be_hidden()

        # 矢印で選んでEnterで実行する
        keyboard.press("ArrowDown")
        expect(_command(page, 1)).to_be_focused()
        keyboard.press("Enter")
        expect(page.get_by_text("3ターン目", exact=True)).to_be_visible()

        # 未読の口上がある間は番号を受け付けず、Enterで次の口上へ送る
        expect(_shown_line(page)).to_have_text("「いい香りだね」")
        keyboard.press("1")
        expect(number_input).to_be_hidden()
        keyboard.press("Enter")
        expect(_shown_line(page)).to_have_text("「へえ、面白いね。続けて」")
        expect(_command(page, 1)).to_be_focused()
        expect(page.get_by_text("3ターン目", exact=True)).to_be_visible()

        # Spaceでも送れ、Escで残りをスキップできる
        keyboard.press("Enter")
        expect(page.get_by_text("4ターン目", exact=True)).to_be_visible()
        keyboard.press("Space")
        expect(_shown_line(page)).to_have_text("「へえ、面白いね。続けて」")
        expect(_command(page, 1)).to_be_focused()
        keyboard.press("Enter")
        expect(page.get_by_text("5ターン目", exact=True)).to_be_visible()
        keyboard.press("Escape")
        expect(_shown_line(page)).to_have_text("「へえ、面白いね。続けて」")
        expect(_command(page, 1)).to_be_focused()
        expect(page.get_by_text("5ターン目", exact=True)).to_be_visible()

        # 別の端末で同じターンに戻る
        second = other.new_page()
        problems += _watch(second)
        second.goto(fresh_url)
        expect(second.get_by_text("5ターン目", exact=True)).to_be_visible()

        # 確認を取り消すと終了しない
        dialogs: list[str] = []

        def dismiss(dialog: Dialog) -> None:
            dialogs.append(dialog.message)
            dialog.dismiss()

        page.once("dialog", dismiss)
        keyboard.type("31")
        keyboard.press("Enter")
        expect(page.get_by_text("5ターン目", exact=True)).to_be_visible()
        assert dialogs == ["セッションを終了しますか？"]

        page.once("dialog", lambda dialog: dialog.accept())
        keyboard.type("31")
        keyboard.press("Enter")
        expect(page.get_by_role("heading", name="セッション結果")).to_be_visible()
        expect(page.get_by_role("link", name="拠点へ戻る")).to_be_focused()
        keyboard.press("Enter")
        expect(page.get_by_text("本日のセッション 実施済み")).to_be_visible()
        assert problems == []
    finally:
        context.close()
        other.close()


@pytest.mark.parametrize("viewport", VIEWPORTS)
def test_クリックやタップでコマンドを実行し古い画面の操作は実行不可を示す(
    browser: Browser, fresh_url: str, viewport
):
    size = VIEWPORTS[viewport]
    touch = size["touch"]
    context = _new_context(browser, viewport)
    other = _new_context(browser, viewport)
    try:
        page = context.new_page()
        problems = _watch(page)
        _start_session(page, fresh_url, touch)
        _assert_fits(page, size["width"])
        stale = other.new_page()
        problems += _watch(stale)
        stale.goto(fresh_url)

        _press(_command(page, 11), touch)
        expect(page.get_by_text("2ターン目", exact=True)).to_be_visible()
        expect(page.locator("#session-status")).to_contain_text("装着 香水")

        _press(_command(stale, 11), touch)
        expect(stale.get_by_role("alert")).to_have_text(
            "実行できません：現在は選べないコマンドです"
        )
        expect(stale.get_by_text("2ターン目", exact=True)).to_be_visible()
        expect(_command(stale, 11)).to_have_text("11 香水解除")

        _press(_command(page, 2), touch)
        expect(page.get_by_text("3ターン目", exact=True)).to_be_visible()
        _press(_shown_line(page), touch)
        expect(page.locator("#log .entry").last).to_contain_text("キス 失敗")
        _assert_fits(page, size["width"])

        page.once("dialog", lambda dialog: dialog.accept())
        _press(_command(page, 31), touch)
        expect(page.get_by_role("heading", name="セッション結果")).to_be_visible()
        _assert_fits(page, size["width"])
        _press(page.get_by_role("link", name="拠点へ戻る"), touch)
        expect(page.get_by_text("本日のセッション 実施済み")).to_be_visible()
        assert problems == []
    finally:
        context.close()
        other.close()


def _shown_line(page: Page) -> Locator:
    return page.locator("#dialogue .line:not([hidden])")


def _log_entries(page: Page, turn: int) -> Locator:
    return page.locator(f'#log .turn[data-turn="{turn}"] .entry')


@pytest.mark.parametrize("viewport", VIEWPORTS)
def test_口上を1件ずつ送りスキップしてもターンを消費せずログに残る(
    browser: Browser, fresh_url: str, viewport
):
    touch = VIEWPORTS[viewport]["touch"]
    context = _new_context(browser, viewport)
    try:
        page = context.new_page()
        problems = _watch(page)
        _start_session(page, fresh_url, touch)

        # 口上が1件だけのターンは送りを待たずにコマンドを選べる
        _press(_command(page, 11), touch)
        expect(page.get_by_text("2ターン目", exact=True)).to_be_visible()
        expect(_shown_line(page)).to_have_text("「香水をつけたよ」")
        expect(_command(page, 1)).to_be_enabled()

        # 未読の口上がある間はコマンドを選べず、ログも送った分だけ見える
        _press(_command(page, 21), touch)
        expect(page.get_by_text("3ターン目", exact=True)).to_be_visible()
        expect(_shown_line(page)).to_have_text("「いい香りだね」")
        expect(_command(page, 1)).to_be_disabled()
        entries = _log_entries(page, 2)
        expect(entries.nth(0)).to_be_visible()
        expect(entries.nth(1)).to_be_hidden()

        _press(_shown_line(page), touch)
        expect(_shown_line(page)).to_have_text("「照明オンにしたよ」")
        expect(entries.nth(1)).to_be_visible()
        expect(_command(page, 1)).to_be_enabled()
        expect(page.get_by_text("3ターン目", exact=True)).to_be_visible()

        # 残りをまとめてスキップしても、スキップした口上はログで読める
        _press(_command(page, 22), touch)
        expect(page.get_by_text("4ターン目", exact=True)).to_be_visible()
        expect(_shown_line(page)).to_have_text("「いい香りだね」")
        _press(page.get_by_role("button", name="スキップ"), touch)
        expect(_shown_line(page)).to_have_text("「BGMオンにしたよ」")
        expect(_log_entries(page, 3)).to_have_count(3)
        for entry in _log_entries(page, 3).all():
            expect(entry).to_be_visible()
        expect(page.get_by_role("button", name="スキップ")).to_be_hidden()
        expect(_command(page, 1)).to_be_enabled()
        expect(page.get_by_text("4ターン目", exact=True)).to_be_visible()
        _assert_fits(page, VIEWPORTS[viewport]["width"])
        assert problems == []
    finally:
        context.close()


@pytest.mark.parametrize("viewport", ["デスクトップPC"])
def test_タイプライター表示は途中で全文を出し設定はブラウザごとに残る(
    browser: Browser, fresh_url: str, viewport
):
    context = _new_context(browser, viewport)
    other = _new_context(browser, viewport)
    try:
        page = context.new_page()
        problems = _watch(page)
        page.clock.install()
        _start_session(page, fresh_url, False)
        page.get_by_text("設定", exact=True).click()
        page.get_by_label("口上の表示").select_option("typewriter")
        page.get_by_label("速度").select_option("slow")

        # 遅い（毎秒15文字）では150ミリ秒で2文字まで出る
        page.clock.pause_at(page.evaluate("Date.now()") + 60_000)
        _command(page, 11).click()
        expect(page.get_by_text("2ターン目", exact=True)).to_be_visible()
        page.clock.run_for(150)
        expect(_shown_line(page)).to_have_text("「香")
        expect(_command(page, 1)).to_be_disabled()
        _shown_line(page).click()
        expect(_shown_line(page)).to_have_text("「香水をつけたよ」")
        expect(_command(page, 1)).to_be_enabled()

        # 速い（毎秒60文字）では90ミリ秒で5文字まで出る。全文を出したら次の操作で次の口上へ
        page.get_by_text("設定", exact=True).click()
        page.get_by_label("速度").select_option("fast")
        _command(page, 21).click()
        expect(page.get_by_text("3ターン目", exact=True)).to_be_visible()
        page.clock.run_for(90)
        expect(_shown_line(page)).to_have_text("「いい香り")
        _shown_line(page).click()
        expect(_shown_line(page)).to_have_text("「いい香りだね」")
        _shown_line(page).click()
        page.clock.run_for(1000)
        expect(_shown_line(page)).to_have_text("「照明オンにしたよ」")
        expect(_command(page, 1)).to_be_enabled()
        page.clock.resume()

        # 再読み込みでは送りを再生せず、設定はこのブラウザにだけ残る
        page.reload()
        expect(_shown_line(page)).to_have_text("「照明オンにしたよ」")
        expect(_command(page, 1)).to_be_enabled()
        expect(page.get_by_label("口上の表示")).to_have_value("typewriter")
        expect(page.get_by_label("速度")).to_have_value("fast")
        second = other.new_page()
        problems += _watch(second)
        second.goto(fresh_url)
        expect(second.get_by_label("口上の表示")).to_have_value("instant")
        expect(second.get_by_label("速度")).to_have_value("normal")
        assert problems == []
    finally:
        context.close()
        other.close()


@pytest.mark.parametrize("viewport", ["デスクトップPC"])
def test_デバッグ表示で判定と補正の計算過程をログに出し設定はブラウザごとに残る(
    browser: Browser, fresh_url: str, viewport
):
    context = _new_context(browser, viewport)
    other = _new_context(browser, viewport)
    try:
        page = context.new_page()
        problems = _watch(page)
        _start_session(page, fresh_url, False)
        _command(page, 2).click()
        expect(page.get_by_text("2ターン目", exact=True)).to_be_visible()
        debug = page.locator("#log .entry .debug").last
        expect(debug).to_be_hidden()

        page.get_by_text("設定", exact=True).click()
        page.get_by_label("デバッグ表示").check()
        expect(debug).to_be_visible()
        expect(debug).to_contain_text("成功条件 好感度30未満のため必ず失敗")
        expect(debug).to_contain_text("コマンド実行力 20")

        page.reload()
        expect(page.locator("#log .entry .debug").last).to_be_visible()
        second = other.new_page()
        problems += _watch(second)
        second.goto(fresh_url)
        expect(second.get_by_text("2ターン目", exact=True)).to_be_visible()
        expect(second.locator("#log .entry .debug").last).to_be_hidden()
        assert problems == []
    finally:
        context.close()
        other.close()


FONT_SIZES = {"小": "14px", "中": "16px", "大": "20px"}


@pytest.mark.parametrize("viewport", ["デスクトップPC"])
def test_文字サイズを3段階から選ぶと全画面に反映され設定はブラウザごとに残る(
    browser: Browser, fresh_url: str, viewport
):
    context = _new_context(browser, viewport)
    other = _new_context(browser, viewport)
    try:
        page = context.new_page()
        problems = _watch(page)
        page.goto(f"{fresh_url}/title")
        root = page.locator("html")
        expect(root).to_have_css("font-size", FONT_SIZES["中"])

        page.get_by_text("設定", exact=True).click()
        size = page.get_by_label("文字サイズ")
        for label, pixels in FONT_SIZES.items():
            size.select_option(label=label)
            expect(root).to_have_css("font-size", pixels)

        page.reload()
        expect(root).to_have_css("font-size", FONT_SIZES["大"])
        page.get_by_role("button", name="新規開始").click()
        expect(page.get_by_role("heading", name="拠点")).to_be_visible()
        expect(root).to_have_css("font-size", FONT_SIZES["大"])
        page.get_by_text("設定", exact=True).click()
        expect(page.get_by_label("文字サイズ")).to_have_value("large")
        _accept(page, "夜景の下見", False)
        page.get_by_role("button", name="セッション開始").click()
        expect(page.get_by_text("1ターン目", exact=True)).to_be_visible()
        expect(root).to_have_css("font-size", FONT_SIZES["大"])

        second = other.new_page()
        problems += _watch(second)
        second.goto(fresh_url)
        expect(second.get_by_text("1ターン目", exact=True)).to_be_visible()
        expect(second.locator("html")).to_have_css("font-size", FONT_SIZES["中"])
        assert problems == []
    finally:
        context.close()
        other.close()


@pytest.mark.parametrize("viewport", VIEWPORTS)
def test_詳細欄の開閉はコマンド実行と再読込の後も残り別のブラウザでは閉じている(
    browser: Browser, fresh_url: str, viewport
):
    touch = VIEWPORTS[viewport]["touch"]
    context = _new_context(browser, viewport)
    other = _new_context(browser, viewport)
    try:
        page = context.new_page()
        problems = _watch(page)
        _start_session(page, fresh_url, touch)
        parts = page.locator("#details table")
        expect(parts).to_be_hidden()

        _press(page.get_by_text("詳細", exact=True), touch)
        expect(parts).to_be_visible()
        _press(_command(page, 1), touch)
        expect(page.get_by_text("2ターン目", exact=True)).to_be_visible()
        expect(page.locator("#details table")).to_be_visible()
        page.reload()
        expect(page.locator("#details table")).to_be_visible()

        second = other.new_page()
        problems += _watch(second)
        second.goto(fresh_url)
        expect(second.get_by_text("2ターン目", exact=True)).to_be_visible()
        expect(second.locator("#details table")).to_be_hidden()

        _press(page.get_by_text("詳細", exact=True), touch)
        expect(page.locator("#details table")).to_be_hidden()
        page.reload()
        expect(page.get_by_text("2ターン目", exact=True)).to_be_visible()
        expect(page.locator("#details table")).to_be_hidden()
        assert problems == []
    finally:
        context.close()
        other.close()


def _play(page: Page, number: int, touch: bool) -> None:
    """コマンドを実行し、口上の送りが始まれば残りをスキップする。"""
    turn = page.locator("#session-status li").first.inner_text()
    _press(_command(page, number), touch)
    expect(page.locator("#session-status li").first).not_to_have_text(turn)
    skip = page.locator("#dialogue-skip")
    if skip.is_visible():
        _press(skip, touch)
    expect(_command(page, 31)).to_be_enabled()


@pytest.mark.parametrize("viewport", ["デスクトップPC"])
def test_公開パスを指定すると接頭辞付きのURLだけで新規開始からセッションと保存まで操作できる(
    browser: Browser, tmp_path: Path, viewport
):
    root = "/city-of-night"
    with _serve(tmp_path, "--root-path", root) as server:
        context = _new_context(browser, viewport)
        try:
            page = context.new_page()
            problems = _watch(page)
            paths: list[str] = []
            page.on("request", lambda request: paths.append(urlsplit(request.url).path))
            _start_session(page, f"{server}{root}/", False)
            _play(page, 2, False)
            page.once("dialog", lambda dialog: dialog.accept())
            _press(_command(page, 31), False)
            expect(page.get_by_role("heading", name="セッション結果")).to_be_visible()
            _press(page.get_by_role("link", name="拠点へ戻る"), False)
            expect(page.get_by_text("本日のセッション 実施済み")).to_be_visible()
            _open_slots(page, False)
            _press(_slot(page, "枠1").get_by_role("button", name="保存"), False)
            expect(page.get_by_role("status")).to_have_text("枠1に保存しました")
            assert paths
            assert [path for path in paths if not path.startswith(root + "/")] == []
            assert problems == []
        finally:
            context.close()


def _open_settings(page: Page, touch: bool) -> None:
    _press(page.get_by_text("設定", exact=True), touch)
    expect(page.get_by_label("文字サイズ")).to_be_visible()


@pytest.mark.parametrize("viewport", VIEWPORTS)
def test_最大の文字サイズで詳細や設定を開き長いログを残しても全画面がはみ出さない(
    browser: Browser, fresh_url: str, viewport
):
    size = VIEWPORTS[viewport]
    width, touch = size["width"], size["touch"]
    context = _new_context(browser, viewport)
    try:
        page = context.new_page()
        problems = _watch(page)
        page.on("dialog", lambda dialog: dialog.accept())
        page.goto(f"{fresh_url}/title")
        _open_settings(page, touch)
        page.get_by_label("文字サイズ").select_option(label="大")
        _assert_fits(page, width)

        _open_slots(page, touch)
        _assert_fits(page, width)
        _press(page.get_by_role("button", name="新規開始"), touch)
        for name in ["保存とロード", "設定"]:
            _press(_menu(page, name), touch)
            _assert_fits(page, width)
        _press(_menu(page, "依頼一覧"), touch)
        offer = page.locator("#requests").get_by_role("listitem").first
        _press(offer.locator("summary"), touch)
        expect(offer.get_by_role("button", name="受注")).to_be_visible()
        _assert_fits(page, width)

        _press(offer.get_by_role("button", name="受注"), touch)
        expect(page.locator("#contract")).to_be_visible()
        _press(page.get_by_role("button", name="セッション開始"), touch)
        _press(page.get_by_text("詳細", exact=True), touch)
        _open_settings(page, touch)
        for number in [11, 12, 21, 22, 1, 2, 1, 2, 12, 22]:
            _play(page, number, touch)
        expect(page.get_by_text("11ターン目", exact=True)).to_be_visible()
        _assert_fits(page, width)

        _press(_command(page, 31), touch)
        expect(page.locator("#session-result")).to_be_visible()
        _assert_fits(page, width)
        _press(page.get_by_role("link", name="拠点へ戻る"), touch)
        expect(page.get_by_text("本日のセッション 実施済み")).to_be_visible()
        _assert_fits(page, width)
        _next_day(page, touch)
        _assert_fits(page, width)
        _press(page.get_by_role("link", name="拠点へ戻る"), touch)
        expect(page.get_by_text("本日のセッション 未実施")).to_be_visible()
        _press(page.get_by_role("button", name="精算"), touch)
        expect(page.get_by_role("heading", name="精算結果")).to_be_visible()
        _assert_fits(page, width)
        assert problems == []
    finally:
        context.close()


@pytest.mark.parametrize("engine", ENGINES)
def test_横画面のスマートフォンでもはみ出さずタップでコマンドを実行できる(
    playwright: Playwright, fresh_url: str, engine
):
    browser = getattr(playwright, engine).launch()
    context = browser.new_context(
        viewport={"width": 844, "height": 390}, has_touch=True
    )
    try:
        page = context.new_page()
        problems = _watch(page)
        _start_session(page, fresh_url, True)
        _play(page, 1, True)
        expect(page.get_by_text("2ターン目", exact=True)).to_be_visible()
        _assert_fits(page, 844)
        assert problems == []
    finally:
        context.close()
        browser.close()


def _accept(page: Page, title: str, touch: bool) -> None:
    _expand(_menu(page, "依頼一覧"), touch)
    offer = page.locator("#requests").get_by_role("listitem").filter(has_text=title)
    _press(offer.get_by_text(title, exact=True), touch)
    _press(offer.get_by_role("button", name="受注"), touch)
    expect(page.get_by_text(f"契約中の依頼 {title}", exact=True)).to_be_visible()


def _next_day(page: Page, touch: bool) -> None:
    _press(page.get_by_role("button", name="翌日へ"), touch)
    expect(page.locator("#day-result")).to_be_visible()


@pytest.mark.parametrize("viewport", VIEWPORTS)
def test_翌日へ進み任意精算と満了時の自動精算の結果から拠点に戻れる(
    browser: Browser, fresh_url: str, viewport
):
    size = VIEWPORTS[viewport]
    touch = size["touch"]
    context = _new_context(browser, viewport)
    try:
        page = context.new_page()
        problems = _watch(page)
        page.goto(fresh_url)
        _press(page.get_by_role("button", name="新規開始"), touch)
        _accept(page, "初めての朗読", touch)

        _next_day(page, touch)
        result = page.locator("#day-result")
        expect(result).to_contain_text("2日目になりました")
        expect(result).to_contain_text("アカリ 体力 100 → 100/100")
        _assert_fits(page, size["width"])
        _press(page.get_by_role("link", name="拠点へ戻る"), touch)
        expect(page.get_by_text("残り日数 2", exact=True)).to_be_visible()

        # 任意精算は、取り消すと送信しない
        dialogs: list[str] = []

        def dismiss(dialog: Dialog) -> None:
            dialogs.append(dialog.message)
            dialog.dismiss()

        settle = page.locator("#contract").get_by_role("button", name="精算")
        page.once("dialog", dismiss)
        _press(settle, touch)
        expect(page.locator("#contract")).to_be_visible()
        assert dialogs == ["未達成の目標があります。この依頼を精算しますか？"]

        page.once("dialog", lambda dialog: dialog.accept())
        _press(settle, touch)
        settlement = page.locator("#settlement")
        expect(settlement).to_contain_text("初めての朗読 未達成")
        expect(settlement).to_contain_text("支払額 0 G")
        _assert_fits(page, size["width"])
        _press(page.get_by_role("link", name="拠点へ戻る"), touch)
        expect(page.get_by_text("契約中の依頼 なし", exact=True)).to_be_visible()

        # 2日目に3日間の依頼を受注すると、4日目に翌日へ進むと満了する
        _accept(page, "夜景の下見", touch)
        for _ in range(2):
            _next_day(page, touch)
            expect(page.locator("#settlement")).to_have_count(0)
            _press(page.get_by_role("link", name="拠点へ戻る"), touch)
        _next_day(page, touch)
        expect(page.locator("#day-result")).to_contain_text("5日目になりました")
        expect(page.locator("#settlement")).to_contain_text("夜景の下見 未達成")
        _assert_fits(page, size["width"])
        _press(page.get_by_role("link", name="拠点へ戻る"), touch)
        expect(page.get_by_text("契約中の依頼 なし", exact=True)).to_be_visible()
        expect(page.get_by_text("所持金 0", exact=True)).to_be_visible()
        assert problems == []
    finally:
        context.close()


class _Player:
    """1種類の入力方法だけで画面を操作する。"""

    def __init__(self, page: Page, method: str) -> None:
        self.page = page
        self.method = method

    def press(self, locator: Locator) -> None:
        if self.method == "キーボード":
            self._focus(locator)
            self.page.keyboard.press("Enter")
        elif self.method == "マウス":
            locator.click()
        else:
            locator.tap()

    def toggle(self, summary: Locator) -> None:
        """折りたたみを開閉する。キーボードではSpaceで開閉する。"""
        if self.method == "キーボード":
            self._focus(summary)
            self.page.keyboard.press("Space")
        else:
            self.press(summary)

    def expand(self, summary: Locator) -> None:
        """折りたたみが閉じていれば開く。"""
        if not summary.evaluate("element => element.parentElement.open"):
            self.toggle(summary)

    def command(self, number: int) -> None:
        if self.method == "キーボード":
            self.page.keyboard.type(str(number))
            self.page.keyboard.press("Enter")
        else:
            self.press(_command(self.page, number))

    def advance(self) -> None:
        if self.method == "キーボード":
            self.page.keyboard.press("Space")
        else:
            self.press(_shown_line(self.page))

    def skip(self) -> None:
        if self.method == "キーボード":
            self.page.keyboard.press("Escape")
        else:
            self.press(self.page.get_by_role("button", name="スキップ"))

    def play(self, number: int, turn: int) -> None:
        """コマンドを実行し、口上の送りが始まれば残りをスキップする。"""
        self.command(number)
        expect(self.page.get_by_text(f"{turn}ターン目", exact=True)).to_be_visible()
        if self.page.locator("#dialogue-skip").is_visible():
            self.skip()
        expect(_command(self.page, 31)).to_be_enabled()

    def _focus(self, locator: Locator) -> None:
        """Tabだけでフォーカスを移す。"""
        expect(locator).to_be_visible()
        for _ in range(80):
            if locator.evaluate("element => element === document.activeElement"):
                return
            self.page.keyboard.press("Tab")
        raise AssertionError("Tabでフォーカスできない")


PLAYTHROUGHS = [
    ("キーボード", "デスクトップPC"),
    ("キーボード", "ノートPC"),
    ("マウス", "デスクトップPC"),
    ("マウス", "ノートPC"),
    ("タッチ", "スマートフォン標準"),
    ("タッチ", "スマートフォン小型"),
]


@pytest.mark.parametrize(("method", "viewport"), PLAYTHROUGHS)
def test_1種類の入力方法だけで新規開始から試作終了まで通しプレイできる(
    browser: Browser, tmp_path: Path, method: str, viewport: str
):
    width = VIEWPORTS[viewport]["width"]
    context = _new_context(browser, viewport)
    other = _new_context(browser, viewport)
    dialogs: list[str] = []

    def accept(dialog: Dialog) -> None:
        dialogs.append(dialog.message)
        dialog.accept()

    try:
        with _serve(tmp_path) as url:
            page = context.new_page()
            problems = _watch(page)
            page.on("dialog", accept)
            player = _Player(page, method)
            page.goto(url)
            player.press(page.get_by_role("button", name="新規開始"))
            expect(page.get_by_text("1日目", exact=True)).to_be_visible()

            # 受注
            player.toggle(_menu(page, "依頼一覧"))
            offer = (
                page.locator("#requests")
                .get_by_role("listitem")
                .filter(has_text="夜景の下見")
            )
            player.toggle(offer.locator("summary"))
            player.press(offer.get_by_role("button", name="受注"))
            expect(
                page.get_by_text("契約中の依頼 夜景の下見", exact=True)
            ).to_be_visible()
            _assert_fits(page, width)

            # 1日目の育成：口上を1件ずつ送り、次のターンは残りをスキップする
            player.press(page.get_by_role("button", name="セッション開始"))
            expect(page.get_by_text("1ターン目", exact=True)).to_be_visible()
            player.play(11, 2)
            player.command(1)
            expect(page.get_by_text("3ターン目", exact=True)).to_be_visible()
            expect(_shown_line(page)).to_have_text("「いい香りだね」")
            expect(_command(page, 1)).to_be_disabled()
            player.advance()
            expect(_shown_line(page)).to_have_text("「へえ、面白いね。続けて」")
            expect(_command(page, 1)).to_be_enabled()
            player.command(1)
            expect(page.get_by_text("4ターン目", exact=True)).to_be_visible()
            expect(_shown_line(page)).to_have_text("「いい香りだね」")
            player.skip()
            expect(_shown_line(page)).to_have_text("「へえ、面白いね。続けて」")
            for entry in _log_entries(page, 3).all():
                expect(entry).to_be_visible()
            expect(page.get_by_text("4ターン目", exact=True)).to_be_visible()
            _assert_fits(page, width)

            # 再接続：別のブラウザと再読み込みで、送りを再生せず同じターンに戻る
            second = other.new_page()
            problems += _watch(second)
            second.goto(url)
            expect(second.get_by_text("4ターン目", exact=True)).to_be_visible()
            expect(_shown_line(second)).to_have_text("「へえ、面白いね。続けて」")
            page.reload()
            expect(page.locator("#log .turn")).to_have_count(3)
            expect(page.get_by_text("4ターン目", exact=True)).to_be_visible()
            expect(_shown_line(page)).to_have_text("「へえ、面白いね。続けて」")
            expect(_command(page, 1)).to_be_enabled()

            player.command(31)
            expect(page.get_by_role("heading", name="セッション結果")).to_be_visible()
            _assert_fits(page, width)
            player.press(page.get_by_role("link", name="拠点へ戻る"))
            expect(page.get_by_text("本日のセッション 実施済み")).to_be_visible()

            # 2日目の育成で両方の目標を達成する
            player.press(page.get_by_role("button", name="翌日へ"))
            expect(page.locator("#day-result")).to_contain_text("2日目になりました")
            _assert_fits(page, width)
            player.press(page.get_by_role("link", name="拠点へ戻る"))
            player.press(page.get_by_role("button", name="セッション開始"))
            expect(page.get_by_text("1ターン目", exact=True)).to_be_visible()
            for turn, number in enumerate([1, 1, 2, 2, 2], start=2):
                player.play(number, turn)
            expect(page.locator("#log .entry").last).to_contain_text("キス 成功")
            player.command(31)
            expect(page.get_by_role("heading", name="セッション結果")).to_be_visible()
            player.press(page.get_by_role("link", name="拠点へ戻る"))
            contract = page.locator("#contract")
            expect(contract.get_by_text("好感度 30以上 達成")).to_be_visible()
            expect(contract.get_by_text("Mアビリティ Lv1以上 達成")).to_be_visible()

            # 全達成で精算し、後続の依頼が現れる
            player.press(contract.get_by_role("button", name="精算"))
            settlement = page.locator("#settlement")
            expect(settlement).to_contain_text("夜景の下見 全達成")
            expect(settlement).to_contain_text("全達成ボーナス 50 G")
            expect(settlement).to_contain_text("支払額 300 G")
            expect(settlement).to_contain_text("新しい依頼 撮影の練習")
            _assert_fits(page, width)
            player.press(page.get_by_role("link", name="拠点へ戻る"))
            expect(page.get_by_text("所持金 300", exact=True)).to_be_visible()

            # 手動枠に保存し、タイトルからロードして再開する
            player.toggle(page.locator("#slots > summary"))
            slot1 = _slot(page, "枠1")
            player.press(slot1.get_by_role("button", name="保存"))
            expect(slot1).to_contain_text("枠1 2日目 所持金 300")
            player.press(page.get_by_role("link", name="タイトルへ"))
            expect(
                page.get_by_role("heading", name="City of Night", level=1)
            ).to_be_visible()
            player.toggle(page.locator("#slots > summary"))
            player.press(_slot(page, "枠1").get_by_role("button", name="ロード"))
            expect(page.get_by_text("2日目", exact=True)).to_be_visible()
            expect(page.get_by_text("所持金 300", exact=True)).to_be_visible()

        # サーバーを再起動しても、報酬や回復を重複させずに自動枠から再開する
        with _serve(tmp_path) as url:
            page.goto(url)
            expect(page.get_by_text("2日目", exact=True)).to_be_visible()
            expect(page.get_by_text("所持金 300", exact=True)).to_be_visible()
            expect(page.get_by_text("契約中の依頼 なし", exact=True)).to_be_visible()

            # 残りの依頼を育成せずに精算し、候補を使い切ると試作終了になる。
            # 撮影の練習は、夜景の下見で上げた好感度で目標の一つを満たす
            results = {
                "初めての朗読": "未達成",
                "撮影の練習": "部分達成",
                "音合わせ": "未達成",
            }
            for title, outcome in results.items():
                player.expand(_menu(page, "依頼一覧"))
                offer = (
                    page.locator("#requests")
                    .get_by_role("listitem")
                    .filter(has_text=title)
                )
                player.toggle(offer.locator("summary"))
                player.press(offer.get_by_role("button", name="受注"))
                player.press(
                    page.locator("#contract").get_by_role("button", name="精算")
                )
                expect(page.locator("#settlement")).to_contain_text(
                    f"{title} {outcome}"
                )
                if title != "音合わせ":
                    expect(page.locator("#prototype-end")).to_have_count(0)
                    player.press(page.get_by_role("link", name="拠点へ戻る"))
            expect(page.locator("#prototype-end")).to_contain_text("試作終了")
            _assert_fits(page, width)
            player.press(page.get_by_role("link", name="拠点へ戻る"))
            expect(page.locator("#prototype-end")).to_contain_text("試作終了")
            expect(page.get_by_role("button", name="翌日へ")).to_have_count(0)
            expect(_menu(page, "依頼一覧")).to_have_count(0)
            expect(page.locator("#requests")).to_have_count(0)
            expect(page.get_by_text("所持金 500", exact=True)).to_be_visible()
            _assert_fits(page, width)

        assert dialogs == [
            "セッションを終了しますか？",
            "セッションを終了しますか？",
            "この依頼を精算しますか？",
            "進行中のゲームを破棄して枠1をロードしますか？",
            "未達成の目標があります。この依頼を精算しますか？",
            "未達成の目標があります。この依頼を精算しますか？",
            "未達成の目標があります。この依頼を精算しますか？",
        ]
        assert problems == []
    finally:
        context.close()
        other.close()
