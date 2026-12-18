import json
import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import (
    Browser,
    Dialog,
    Page,
    Playwright,
    Route,
    expect,
    sync_playwright,
)

from .content import SAMPLE
from .test_browser import (
    ENGINES,
    VIEWPORTS,
    _assert_fits,
    _new_context,
    _press,
    _serve,
    _watch,
)
from .test_publish import _repo

LABEL = "アカリ・会話・成功・開始時の好感度50以上・候補1"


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


FIELD = "規則3・候補1"


def _open_line(page: Page, url: str, touch: bool) -> None:
    """タイトルから台詞の一覧に入り、絞り込んでアカリの会話成功の台詞表を開く。"""
    page.goto(f"{url}/title")
    _press(page.get_by_role("link", name="台詞の編集"), touch)
    page.get_by_label("人物").select_option(label="アカリ")
    page.get_by_label("コマンド").select_option(label="会話")
    page.get_by_label("成否").select_option(label="成功")
    _press(page.get_by_role("button", name="絞り込む"), touch)
    _press(page.get_by_role("link", name=LABEL), touch)
    expect(page.get_by_label(FIELD, exact=True)).to_be_visible()


def _op(page: Page, name: str, touch: bool) -> None:
    """台詞表のボタンを押し、入力欄が差し替わるまで待つ。"""
    with page.expect_response(lambda r: r.request.method == "POST"):
        _press(page.get_by_role("button", name=name, exact=True), touch)


@pytest.mark.parametrize("viewport", VIEWPORTS)
def test_規則と候補を追加し並べ替えてプレビューし下書き保存すると再読み込み後も残る(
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

        _op(page, "規則を追加", touch)
        page.get_by_label("規則5・条件1の判定項目", exact=True).select_option(
            label="好感度"
        )
        page.get_by_label("規則5・条件1の以上", exact=True).fill("90")
        page.get_by_label("規則5・候補1", exact=True).fill(
            "「夜更けまで話していたいね」"
        )
        _op(page, "規則5に候補を追加", touch)
        page.get_by_label("規則5・候補2", exact=True).fill("「もう帰したくないな」")
        for r in (5, 4, 3, 2):
            _op(page, f"規則{r}を上へ", touch)
        expect(page.get_by_label("規則1・条件1の以上", exact=True)).to_have_value("90")
        expect(page.get_by_role("button", name="規則1を上へ")).to_be_disabled()
        _assert_fits(page, size["width"])

        _op(page, "規則1・候補2をプレビュー", touch)
        preview = page.get_by_role("region", name="プレビュー")
        expect(preview).to_be_in_viewport()
        expect(preview.locator(".dialogue .line")).to_have_text(
            "「もう帰したくないな」"
        )
        expect(preview).to_contain_text("会話 成功")
        _assert_fits(page, size["width"])

        _press(page.get_by_role("button", name="下書き保存"), touch)
        expect(page.get_by_role("status")).to_have_text("下書きを保存しました")
        page.reload()
        expect(page.get_by_label("規則1・候補1", exact=True)).to_have_value(
            "「夜更けまで話していたいね」"
        )
        expect(page.get_by_label("規則1・候補2", exact=True)).to_have_value(
            "「もう帰したくないな」"
        )
        expect(page.get_by_label(FIELD.replace("3", "4"), exact=True)).to_have_value(
            "「あなたと話すと、つい時間を忘れちゃうね」"
        )
        _assert_fits(page, size["width"])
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
        page.get_by_label(FIELD, exact=True).fill("「送れなかった台詞」")
        page.get_by_role("button", name="下書き保存").tap()

        expect(page.get_by_role("alert")).to_contain_text("保存できません")
        expect(page.get_by_text("下書きを保存しました")).to_have_count(0)
        expect(page.get_by_label(FIELD, exact=True)).to_have_value(
            "「送れなかった台詞」"
        )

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

        pc_page.get_by_label(FIELD, exact=True).fill("「PCで書いた台詞」")
        pc_page.get_by_role("button", name="下書き保存").click()
        expect(pc_page.get_by_role("status")).to_have_text("下書きを保存しました")
        phone_page.get_by_label(FIELD, exact=True).fill("「スマホで書いた台詞」")
        phone_page.get_by_role("button", name="下書き保存").tap()

        expect(phone_page.get_by_role("alert")).to_contain_text(
            "別の端末で先に保存されています"
        )
        expect(phone_page.get_by_label(FIELD, exact=True)).to_have_value(
            "「スマホで書いた台詞」"
        )
        expect(phone_page.locator(".latest")).to_contain_text("「PCで書いた台詞」")
        pc_page.reload()
        expect(pc_page.get_by_label(FIELD, exact=True)).to_have_value(
            "「PCで書いた台詞」"
        )

        # 最新版を確認した上で保存し直すと、スマホの入力で上書きできる
        phone_page.get_by_role("button", name="下書き保存").tap()
        expect(phone_page.get_by_role("status")).to_have_text("下書きを保存しました")
        pc_page.reload()
        expect(pc_page.get_by_label(FIELD, exact=True)).to_have_value(
            "「スマホで書いた台詞」"
        )
    finally:
        pc.close()
        phone.close()


@pytest.mark.parametrize("viewport", VIEWPORTS)
def test_下書きを選んでゲームに反映すると反映済みに並び未完成の下書きは選べない(
    browser: Browser, tmp_path: Path, viewport
):
    size = VIEWPORTS[viewport]
    touch = size["touch"]
    content = Path(shutil.copytree(SAMPLE, tmp_path / "content"))
    with _serve(tmp_path, "--content-dir", str(content)) as url:
        context = _new_context(browser, viewport)
        page = context.new_page()
        problems = _watch(page)
        try:
            _open_line(page, url, touch)
            page.get_by_label("通常の台詞・候補1", exact=True).fill("「反映する台詞」")
            _press(page.get_by_role("button", name="下書き保存"), touch)
            expect(page.get_by_role("status")).to_have_text("下書きを保存しました")
            page.goto(f"{url}/editor/dialogue/akari/kiss/success")
            page.get_by_label("通常の台詞・候補1", exact=True).fill("")
            _press(page.get_by_role("button", name="下書き保存"), touch)
            expect(page.get_by_role("status")).to_have_text("下書きを保存しました")

            page.goto(f"{url}/title")
            _press(page.get_by_role("link", name="ゲームに反映"), touch)
            expect(page.get_by_text("通常の台詞：候補1が空です")).to_be_visible()
            expect(page.get_by_role("checkbox")).to_have_count(1)
            _press(page.get_by_role("checkbox", name="アカリ・会話・成功"), touch)
            _assert_fits(page, size["width"])
            _press(page.get_by_role("button", name="選んだ下書きを反映"), touch)

            expect(page.get_by_role("status")).to_contain_text("反映しました")
            applied = page.get_by_role("region", name="反映済み（未公開）")
            expect(applied).to_contain_text("アカリ・会話・成功")
            expect(page.get_by_text("アカリ・キス・成功（未完成）")).to_be_visible()
            _assert_fits(page, size["width"])
            data = json.loads(
                (content / "dialogue" / "akari.json").read_text(encoding="utf-8")
            )
            assert data["talk"]["success"]["default"] == ["「反映する台詞」"]
            assert problems == []
        finally:
            context.close()


PHONES = [name for name, size in VIEWPORTS.items() if size["touch"]]


def test_スマホで素質を新規保存し名前で検索して再編集できる(
    browser: Browser, fresh_url: str
):
    viewport = "スマートフォン標準"
    context = _new_context(browser, viewport)
    page = context.new_page()
    problems = _watch(page)
    try:
        page.goto(f"{fresh_url}/title")
        page.get_by_role("link", name="素質の編集").tap()
        page.get_by_role("link", name="新しい素質").tap()
        expect(page.get_by_label("ID")).to_have_value("trait_4")
        page.get_by_label("名前").fill("探究心")
        description = "\n知らないことを調べる。\n調べたことは記録する。"
        page.get_by_label("説明").fill(description)
        _assert_fits(page, VIEWPORTS[viewport]["width"])
        page.get_by_role("button", name="下書き保存").tap()
        expect(page.get_by_role("status")).to_have_text("下書きを保存しました")
        page.get_by_role("link", name="素質の一覧へ").tap()
        page.get_by_label("素質名").fill("探究")
        page.get_by_role("button", name="絞り込む").tap()
        expect(page.get_by_role("link", name="社交的")).to_have_count(0)
        page.get_by_role("link", name="探究心（trait_4）").tap()
        expect(page.get_by_label("説明")).to_have_value(description)
        page.get_by_label("名前").fill("旺盛な探究心")
        page.get_by_role("button", name="下書き保存").tap()
        expect(page.get_by_role("status")).to_have_text("下書きを保存しました")
        page.reload()
        expect(page.get_by_label("名前")).to_have_value("旺盛な探究心")
        expect(page.get_by_label("説明")).to_have_value(description)
        _assert_fits(page, VIEWPORTS[viewport]["width"])
        assert problems == []
    finally:
        context.close()


@pytest.mark.parametrize("viewport", PHONES)
def test_スマホで新しい人物と台詞表を書いてまとめて反映すると反映済みに並ぶ(
    browser: Browser, tmp_path: Path, viewport
):
    size = VIEWPORTS[viewport]
    content = Path(shutil.copytree(SAMPLE, tmp_path / "content"))
    with _serve(tmp_path, "--content-dir", str(content)) as url:
        context = _new_context(browser, viewport)
        page = context.new_page()
        problems = _watch(page)
        try:
            page.goto(f"{url}/title")
            _press(page.get_by_role("link", name="人物の編集"), True)
            _press(page.get_by_role("link", name="新しい人物"), True)
            values = {
                "ID": "haru",
                "名前": "ハル",
                "年齢": "22",
                "職業": "花屋",
                "紹介文": "朝の市場で花を選ぶのが日課。",
                "初期好感度": "20",
                "最大体力": "90",
            }
            for label, value in values.items():
                page.get_by_label(label).fill(value)
            for part in "BCVAM":
                page.get_by_label(f"{part}経験").fill("0")
            _press(page.get_by_role("button", name="プレビュー"), True)
            expect(page.get_by_role("region", name="プレビュー")).to_contain_text(
                "ハル 22歳 花屋"
            )
            _assert_fits(page, size["width"])
            _press(page.get_by_role("button", name="下書き保存"), True)
            expect(page.get_by_role("status")).to_have_text("下書きを保存しました")

            for name in ("ハル・会話・成功", "ハル・キス・成功", "ハル・キス・失敗"):
                _press(page.get_by_role("link", name=name), True)
                page.get_by_label("通常の台詞・候補1", exact=True).fill(f"「{name}」")
                _press(page.get_by_role("button", name="下書き保存"), True)
                expect(page.get_by_role("status")).to_have_text("下書きを保存しました")
                page.goto(f"{url}/editor/characters/haru")

            page.goto(f"{url}/title")
            _press(page.get_by_role("link", name="ゲームに反映"), True)
            for name in (
                "人物：ハル（新しい人物）",
                "ハル・会話・成功",
                "ハル・キス・成功",
                "ハル・キス・失敗",
            ):
                _press(page.get_by_role("checkbox", name=name), True)
            _assert_fits(page, size["width"])
            _press(page.get_by_role("button", name="選んだ下書きを反映"), True)

            expect(page.get_by_role("status")).to_contain_text("反映しました")
            applied = page.get_by_role("region", name="反映済み（未公開）")
            expect(applied).to_contain_text("人物：ハル")
            expect(applied).to_contain_text("ハル・キス・失敗")
            assert (content / "characters" / "haru.json").exists()
            assert (content / "dialogue" / "haru.json").exists()
            assert problems == []
        finally:
            context.close()


@pytest.mark.parametrize("viewport", PHONES)
def test_スマホで新しい依頼を書いて保存すると再読み込み後も残り反映すると反映済みに並ぶ(
    browser: Browser, tmp_path: Path, viewport
):
    size = VIEWPORTS[viewport]
    content = Path(shutil.copytree(SAMPLE, tmp_path / "content"))
    with _serve(tmp_path, "--content-dir", str(content)) as url:
        context = _new_context(browser, viewport)
        page = context.new_page()
        problems = _watch(page)
        try:
            page.goto(f"{url}/title")
            _press(page.get_by_role("link", name="依頼の編集"), True)
            _press(page.get_by_role("link", name="新しい依頼"), True)
            values = {
                "ID": "akari4",
                "タイトル": "夜の朗読会",
                "説明": "閉店後の書店でアカリと朗読会を開く。",
                "契約期間": "3",
                "目標1の目標値": "10",
                "目標1の報酬": "100",
            }
            for label, value in values.items():
                page.get_by_label(label).fill(value)
            page.get_by_label("対象人物").select_option(label="アカリ")
            _press(page.get_by_role("button", name="目標を追加"), True)
            page.get_by_label("目標2の判定項目").select_option(label="Mアビリティ")
            page.get_by_label("目標2の目標値").fill("0")
            page.get_by_label("目標2の報酬").fill("50")
            _press(page.get_by_role("button", name="プレビュー"), True)
            expect(page.get_by_role("region", name="プレビュー")).to_contain_text(
                "Mアビリティ Lv0以上 50 G"
            )
            _assert_fits(page, size["width"])
            _press(page.get_by_role("button", name="下書き保存"), True)
            expect(page.get_by_role("status")).to_have_text("下書きを保存しました")
            page.reload()
            expect(page.get_by_label("タイトル")).to_have_value("夜の朗読会")
            expect(page.get_by_label("目標2の報酬")).to_have_value("50")

            page.goto(f"{url}/title")
            _press(page.get_by_role("link", name="ゲームに反映"), True)
            _press(page.get_by_role("checkbox", name="依頼：夜の朗読会"), True)
            _assert_fits(page, size["width"])
            _press(page.get_by_role("button", name="選んだ下書きを反映"), True)
            expect(page.get_by_role("status")).to_contain_text("反映しました")
            applied = page.get_by_role("region", name="反映済み（未公開）")
            expect(applied).to_contain_text("依頼：夜の朗読会")
            requests = json.loads((content / "requests.json").read_text("utf-8"))
            assert requests["akari4"]["goals"][1] == {
                "stat": "M",
                "target": 0,
                "reward": 50,
            }
            assert problems == []
        finally:
            context.close()


@pytest.mark.parametrize("viewport", PHONES)
def test_スマホで反映した差分を横スクロールなしに公開前の確認画面で読める(
    browser: Browser, tmp_path: Path, viewport
):
    size = VIEWPORTS[viewport]
    touch = size["touch"]
    content = _repo(tmp_path)
    long_line = "「" + "とても長い台詞" * 20 + "」"
    with _serve(tmp_path, "--content-dir", str(content)) as url:
        context = _new_context(browser, viewport)
        page = context.new_page()
        problems = _watch(page)
        try:
            _open_line(page, url, touch)
            page.get_by_label("通常の台詞・候補1", exact=True).fill(long_line)
            _press(page.get_by_role("button", name="下書き保存"), touch)
            expect(page.get_by_role("status")).to_have_text("下書きを保存しました")
            page.goto(f"{url}/editor/apply")
            _press(page.get_by_role("checkbox", name="アカリ・会話・成功"), touch)
            _press(page.get_by_role("button", name="選んだ下書きを反映"), touch)
            expect(page.get_by_role("status")).to_contain_text("反映しました")

            _press(page.get_by_role("link", name="公開前に差分を確認する"), touch)

            changed = page.get_by_role("region", name="dialogue/akari.json")
            expect(changed).to_contain_text(long_line)
            expect(page.get_by_text("公開できません")).to_have_count(0)
            _assert_fits(page, size["width"])
            assert problems == []
        finally:
            context.close()


@pytest.mark.parametrize("viewport", ["スマートフォン標準"])
def test_スマホで新しいコマンドを書いて保存し反映するとセッションのメニューに出る(
    browser: Browser, tmp_path: Path, viewport
):
    from .test_browser import _command, _start_session

    size = VIEWPORTS[viewport]
    content = Path(shutil.copytree(SAMPLE, tmp_path / "content"))
    with _serve(tmp_path, "--content-dir", str(content)) as url:
        context = _new_context(browser, viewport)
        page = context.new_page()
        problems = _watch(page)
        try:
            page.goto(f"{url}/title")
            _press(page.get_by_role("link", name="コマンドの編集"), True)
            _press(page.get_by_role("link", name="新しいコマンド"), True)
            page.get_by_label("ID").fill("hug")
            page.get_by_label("名前").fill("ハグ")
            page.get_by_label("カテゴリ").select_option(label="基本")
            page.get_by_label("ムードの直接効果").fill("15")
            page.get_by_label("成功の固定文 候補1").fill("「あったかい」")
            _assert_fits(page, size["width"])
            _press(page.get_by_role("button", name="下書き保存"), True)
            expect(page.get_by_role("status")).to_have_text("下書きを保存しました")
            page.reload()
            expect(page.get_by_label("名前")).to_have_value("ハグ")

            page.goto(f"{url}/title")
            _press(page.get_by_role("link", name="ゲームに反映"), True)
            _press(page.get_by_role("checkbox", name="コマンド：ハグ"), True)
            _press(page.get_by_role("button", name="選んだ下書きを反映"), True)
            expect(page.get_by_role("status")).to_contain_text("反映しました")
            applied = page.get_by_role("region", name="反映済み（未公開）")
            expect(applied).to_contain_text("コマンド：ハグ")
            commands = json.loads((content / "commands.json").read_text("utf-8"))
            assert commands["hug"]["mood"] == 15

            _start_session(page, url, True)
            expect(_command(page, 3)).to_contain_text("ハグ")
            _assert_fits(page, size["width"])
            assert problems == []
        finally:
            context.close()


@pytest.mark.parametrize("viewport", PHONES)
def test_スマホで依頼の削除を確認で取り消すと何も送らず承認すると削除予定になり反映で消える(
    browser: Browser, tmp_path: Path, viewport
):
    size = VIEWPORTS[viewport]
    content = Path(shutil.copytree(SAMPLE, tmp_path / "content"))
    with _serve(tmp_path, "--content-dir", str(content)) as url:
        context = _new_context(browser, viewport)
        page = context.new_page()
        problems = _watch(page)
        posts: list[str] = []
        page.on(
            "request",
            lambda r: posts.append(r.url) if r.method == "POST" else None,
        )
        try:
            page.goto(f"{url}/editor/requests/akari3")
            dialogs: list[str] = []

            def dismiss(dialog: Dialog) -> None:
                dialogs.append(dialog.message)
                dialog.dismiss()

            page.once("dialog", dismiss)
            _press(page.get_by_role("button", name="削除する"), True)
            expect(page.get_by_role("button", name="削除する")).to_be_visible()
            assert dialogs == [
                (
                    "この依頼を削除しますか？編集中の下書きは失われます。"
                    "ゲームに反映するまでコンテンツは変わりません"
                )
            ]
            assert posts == []

            page.once("dialog", lambda dialog: dialog.accept())
            _press(page.get_by_role("button", name="削除する"), True)
            expect(
                page.get_by_role("link", name="朗読会の本番（akari3）")
            ).to_contain_text("削除予定")
            _assert_fits(page, size["width"])

            page.goto(f"{url}/editor/apply")
            _press(
                page.get_by_role("checkbox", name="依頼：朗読会の本番（削除）"), True
            )
            _press(page.get_by_role("button", name="選んだ下書きを反映"), True)
            expect(page.get_by_role("status")).to_contain_text("反映しました")
            applied = page.get_by_role("region", name="反映済み（未公開）")
            expect(applied).to_contain_text("依頼：朗読会の本番（削除）")
            requests = json.loads((content / "requests.json").read_text("utf-8"))
            assert "akari3" not in requests
            assert problems == []
        finally:
            context.close()
