import os
import socket
import subprocess
import sys
import time
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, ConsoleMessage, Playwright, sync_playwright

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


@pytest.fixture(scope="module")
def base_url(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    port = _free_port()
    workdir = tmp_path_factory.mktemp("web")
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
        page.goto(base_url)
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
