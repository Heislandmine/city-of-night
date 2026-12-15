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
def _serve(workdir: Path) -> Iterator[str]:
    port = _free_port()
    log = workdir / "server.log"
    with log.open("wb") as output:
        server = subprocess.Popen(
            [sys.executable, "-X", "utf8", "-m", "city_of_night", "--web"]
            + ["--port", str(port)],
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
        expect(_slot(other, "枠1")).to_contain_text("枠1 1日目 所持金 0")
        other.reload()
        expect(other.get_by_text("1日目", exact=True)).to_be_visible()

        _press(other.get_by_role("link", name="タイトルへ"), touch)
        expect(
            other.get_by_role("heading", name="City of Night", level=1)
        ).to_be_visible()
        _assert_fits(other, size["width"])
        other.once("dialog", lambda dialog: dialog.accept())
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
