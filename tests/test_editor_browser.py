from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import (
    Browser,
    Page,
    Playwright,
    Route,
    expect,
    sync_playwright,
)

from .test_browser import (
    ENGINES,
    VIEWPORTS,
    _assert_fits,
    _new_context,
    _press,
    _serve,
    _watch,
)

LABEL = "アカリ・会話・成功・開始時の好感度50以上・Mアビリティ Lv.0"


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


@pytest.fixture
def fresh_url(tmp_path: Path) -> Iterator[str]:
    with _serve(tmp_path) as url:
        yield url


def _open_line(page: Page, url: str, touch: bool) -> None:
    """タイトルから台詞の一覧に入り、絞り込んでアカリの会話成功の台詞を開く。"""
    page.goto(f"{url}/title")
    _press(page.get_by_role("link", name="台詞の編集"), touch)
    page.get_by_label("人物").select_option(label="アカリ")
    page.get_by_label("コマンド").select_option(label="会話")
    page.get_by_label("成否").select_option(label="成功")
    _press(page.get_by_role("button", name="絞り込む"), touch)
    _press(page.get_by_role("link", name=LABEL), touch)
    expect(page.get_by_label("台詞")).to_be_visible()


@pytest.mark.parametrize("viewport", VIEWPORTS)
def test_タイトルから台詞を絞り込んで下書き保存し再読み込み後も続きを書ける(
    browser: Browser, fresh_url: str, viewport
):
    size = VIEWPORTS[viewport]
    touch = size["touch"]
    context = _new_context(browser, viewport)
    page = context.new_page()
    problems = _watch(page)
    try:
        _open_line(page, fresh_url, touch)
        _assert_fits(page, size["width"])
        page.get_by_label("台詞").fill("「夜更けまで話していたいね」")
        _press(page.get_by_role("button", name="下書き保存"), touch)
        expect(page.get_by_role("status")).to_have_text("下書きを保存しました")
        _assert_fits(page, size["width"])

        page.reload()
        expect(page.get_by_label("台詞")).to_have_value("「夜更けまで話していたいね」")
        _press(page.get_by_role("link", name="台詞の一覧へ"), touch)
        expect(page.get_by_role("link", name=LABEL)).to_contain_text("下書きあり")
        assert problems == []
    finally:
        context.close()


def _abort(route: Route) -> None:
    route.abort()


def _fail(route: Route) -> None:
    route.fulfill(status=500, body="Internal Server Error")


@pytest.mark.parametrize("failure", [_abort, _fail], ids=["通信切断", "サーバーエラー"])
def test_保存の通信に失敗すると成功と表示せず入力を残す(
    browser: Browser, fresh_url: str, failure
):
    context = _new_context(browser, "スマートフォン小型")
    page = context.new_page()
    try:
        _open_line(page, fresh_url, True)
        page.route(
            "**/editor/dialogue/akari/**",
            lambda route: (
                failure(route) if route.request.method == "POST" else route.continue_()
            ),
        )
        page.get_by_label("台詞").fill("「送れなかった台詞」")
        page.get_by_role("button", name="下書き保存").tap()

        expect(page.get_by_role("alert")).to_contain_text("保存できません")
        expect(page.get_by_text("下書きを保存しました")).to_have_count(0)
        expect(page.get_by_label("台詞")).to_have_value("「送れなかった台詞」")

        page.unroute("**/editor/dialogue/akari/**")
        page.get_by_role("button", name="下書き保存").tap()
        expect(page.get_by_role("status")).to_have_text("下書きを保存しました")
        expect(page.get_by_role("alert")).to_have_count(0)
    finally:
        context.close()


def test_PCで保存した後のスマホからの古い保存は拒否され入力を残して最新版を確認できる(
    browser: Browser, fresh_url: str
):
    pc = _new_context(browser, "ノートPC")
    phone = _new_context(browser, "スマートフォン標準")
    try:
        pc_page = pc.new_page()
        phone_page = phone.new_page()
        _open_line(pc_page, fresh_url, False)
        _open_line(phone_page, fresh_url, True)

        pc_page.get_by_label("台詞").fill("「PCで書いた台詞」")
        pc_page.get_by_role("button", name="下書き保存").click()
        expect(pc_page.get_by_role("status")).to_have_text("下書きを保存しました")
        phone_page.get_by_label("台詞").fill("「スマホで書いた台詞」")
        phone_page.get_by_role("button", name="下書き保存").tap()

        expect(phone_page.get_by_role("alert")).to_contain_text(
            "別の端末で先に保存されています"
        )
        expect(phone_page.get_by_label("台詞")).to_have_value("「スマホで書いた台詞」")
        expect(phone_page.locator(".latest")).to_contain_text("「PCで書いた台詞」")
        pc_page.reload()
        expect(pc_page.get_by_label("台詞")).to_have_value("「PCで書いた台詞」")

        # 最新版を確認した上で保存し直すと、スマホの入力で上書きできる
        phone_page.get_by_role("button", name="下書き保存").tap()
        expect(phone_page.get_by_role("status")).to_have_text("下書きを保存しました")
        pc_page.reload()
        expect(pc_page.get_by_label("台詞")).to_have_value("「スマホで書いた台詞」")
    finally:
        pc.close()
        phone.close()
