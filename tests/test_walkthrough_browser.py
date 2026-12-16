"""スマホ縦画面とPCで、下書きから公開までをPiと同じ公開パスの下で通して確かめる（#86）。

コンテンツはサンプルの複製を一時的なGitリポジトリにコミットして使い、送信先には一時的な
bareリポジトリを使う。
"""

import re
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import Browser, Page, Playwright, expect, sync_playwright

from .test_browser import (
    ENGINES,
    VIEWPORTS,
    _accept,
    _assert_fits,
    _command,
    _new_context,
    _open_slots,
    _play,
    _press,
    _serve,
    _slot,
    _watch,
)
from .test_publish import _changed, _git, _remote, _repo

ROOT = "/city-of-night"
WALK_VIEWPORTS = ["ノートPC", "スマートフォン標準", "スマートフォン小型"]
AKARI_TALK = "アカリ・会話・成功・開始時の好感度50以上・候補1"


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


def _paths(page: Page) -> list[str]:
    """ページが送ったリクエストのパスを集める。"""
    paths: list[str] = []
    page.on("request", lambda request: paths.append(urlsplit(request.url).path))
    return paths


def _outside(paths: list[str]) -> list[str]:
    return [path for path in paths if not path.startswith(ROOT + "/")]


def _save(page: Page, touch: bool) -> None:
    _press(page.get_by_role("button", name="下書き保存"), touch)
    expect(page.get_by_role("status")).to_have_text("下書きを保存しました")


@pytest.mark.parametrize("viewport", WALK_VIEWPORTS)
def test_公開パスの下で台詞人物依頼を新規追加し保存して開き直し再編集してプレビューできる(
    browser: Browser, tmp_path: Path, viewport
):
    size = VIEWPORTS[viewport]
    touch = size["touch"]
    content = _repo(tmp_path)
    with _serve(tmp_path, "--content-dir", str(content), "--root-path", ROOT) as url:
        context = _new_context(browser, viewport)
        page = context.new_page()
        problems = _watch(page)
        paths = _paths(page)
        try:
            # 台詞：既存の台詞表に規則と候補を追加する
            page.goto(f"{url}{ROOT}/title")
            _press(page.get_by_role("link", name="台詞の編集"), touch)
            page.get_by_label("人物").select_option(label="アカリ")
            page.get_by_label("コマンド").select_option(label="会話")
            page.get_by_label("成否").select_option(label="成功")
            _press(page.get_by_role("button", name="絞り込む"), touch)
            _press(page.get_by_role("link", name=AKARI_TALK), touch)
            with page.expect_response(lambda r: r.request.method == "POST"):
                _press(page.get_by_role("button", name="規則を追加"), touch)
            page.get_by_label("規則5・条件1の判定項目", exact=True).select_option(
                label="好感度"
            )
            page.get_by_label("規則5・条件1の以上", exact=True).fill("90")
            page.get_by_label("規則5・候補1", exact=True).fill("「月がきれいだね」")
            with page.expect_response(lambda r: r.request.method == "POST"):
                _press(
                    page.get_by_role("button", name="規則5・候補1をプレビュー"), touch
                )
            expect(
                page.get_by_role("region", name="プレビュー").locator(".dialogue .line")
            ).to_have_text("「月がきれいだね」")
            _assert_fits(page, size["width"])
            _save(page, touch)
            _press(page.get_by_role("link", name="台詞の一覧へ"), touch)
            _press(page.get_by_role("link", name=AKARI_TALK), touch)
            expect(page.get_by_label("規則5・候補1", exact=True)).to_have_value(
                "「月がきれいだね」"
            )
            page.get_by_label("規則5・候補1", exact=True).fill("「星もきれいだね」")
            _save(page, touch)
            page.reload()
            expect(page.get_by_label("規則5・候補1", exact=True)).to_have_value(
                "「星もきれいだね」"
            )
            _assert_fits(page, size["width"])

            # 人物：新しい人物を作り、一覧から開き直して直す
            page.goto(f"{url}{ROOT}/title")
            _press(page.get_by_role("link", name="人物の編集"), touch)
            _press(page.get_by_role("link", name="新しい人物"), touch)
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
            _press(page.get_by_role("button", name="プレビュー"), touch)
            expect(page.get_by_role("region", name="プレビュー")).to_contain_text(
                "ハル 22歳 花屋"
            )
            _assert_fits(page, size["width"])
            _save(page, touch)
            _press(page.get_by_role("link", name="人物の一覧へ"), touch)
            _press(page.get_by_role("link", name="ハル（haru）"), touch)
            expect(page.get_by_label("職業")).to_have_value("花屋")
            page.get_by_label("職業").fill("生花店の店員")
            _save(page, touch)
            page.reload()
            expect(page.get_by_label("職業")).to_have_value("生花店の店員")
            _assert_fits(page, size["width"])

            # 依頼：新しい依頼を作り、一覧から開き直して直す
            page.goto(f"{url}{ROOT}/title")
            _press(page.get_by_role("link", name="依頼の編集"), touch)
            _press(page.get_by_role("link", name="新しい依頼"), touch)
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
            _press(page.get_by_role("button", name="プレビュー"), touch)
            expect(page.get_by_role("region", name="プレビュー")).to_contain_text(
                "夜の朗読会"
            )
            _assert_fits(page, size["width"])
            _save(page, touch)
            page.goto(f"{url}{ROOT}/editor/requests")
            _press(page.get_by_role("link", name="夜の朗読会（akari4）"), touch)
            expect(page.get_by_label("タイトル")).to_have_value("夜の朗読会")
            page.get_by_label("タイトル").fill("真夜中の朗読会")
            _save(page, touch)
            page.reload()
            expect(page.get_by_label("タイトル")).to_have_value("真夜中の朗読会")
            _assert_fits(page, size["width"])

            assert urlsplit(page.url).path.startswith(ROOT + "/")
            assert paths
            assert _outside(paths) == []
            assert problems == []
        finally:
            context.close()


def _snapshot(directory: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in sorted(directory.iterdir())}


def test_2端末の古い保存とセッション開始後の反映を拒否し編集中もターンと保存枠が変わらない(
    browser: Browser, tmp_path: Path
):
    content = _repo(tmp_path)
    requests_before = (content / "requests.json").read_bytes()
    with _serve(tmp_path, "--content-dir", str(content), "--root-path", ROOT) as url:
        pc = _new_context(browser, "ノートPC")
        phone = _new_context(browser, "スマートフォン標準")
        try:
            pc_page = pc.new_page()
            phone_page = phone.new_page()
            problems = _watch(pc_page)
            phone_problems = _watch(phone_page)
            paths = _paths(pc_page)
            phone_paths = _paths(phone_page)

            # PCで新規開始して受注し、手動枠に保存する
            pc_page.goto(f"{url}{ROOT}/title")
            _press(pc_page.get_by_role("button", name="新規開始"), False)
            _accept(pc_page, "夜景の下見", False)
            _open_slots(pc_page, False)
            _press(_slot(pc_page, "枠1").get_by_role("button", name="保存"), False)
            expect(pc_page.get_by_role("status")).to_have_text("枠1に保存しました")

            # 同じ依頼を2端末で開き、PCが先に保存するとスマホの古い保存は拒否される
            editor = f"{url}{ROOT}/editor/requests/akari1"
            pc_page.goto(editor)
            phone_page.goto(editor)
            pc_page.get_by_label("タイトル").fill("PCで直した朗読")
            _save(pc_page, False)
            phone_page.get_by_label("タイトル").fill("スマホで直した朗読")
            _press(phone_page.get_by_role("button", name="下書き保存"), True)
            expect(phone_page.get_by_role("alert")).to_contain_text(
                "別の端末で先に保存されています"
            )
            expect(phone_page.get_by_label("タイトル")).to_have_value(
                "スマホで直した朗読"
            )
            pc_page.reload()
            expect(pc_page.get_by_label("タイトル")).to_have_value("PCで直した朗読")

            # PCで反映画面を開いた後、スマホでセッションを始めて1ターン進める
            pc_page.goto(f"{url}{ROOT}/editor/apply")
            phone_page.goto(f"{url}{ROOT}/")
            _press(phone_page.get_by_role("button", name="セッション開始"), True)
            expect(phone_page.get_by_text("1ターン目", exact=True)).to_be_visible()
            _play(phone_page, 2, True)
            expect(phone_page.get_by_text("2ターン目", exact=True)).to_be_visible()
            saves = _snapshot(tmp_path / "saves")
            assert set(saves) >= {"auto.json", "slot1.json"}

            # セッション開始後の反映は拒否され、コンテンツは変わらない
            _press(pc_page.get_by_role("checkbox", name="依頼：初めての朗読"), False)
            _press(pc_page.get_by_role("button", name="選んだ下書きを反映"), False)
            expect(pc_page.get_by_role("alert")).to_contain_text(
                "セッション中は反映できません"
            )
            assert (content / "requests.json").read_bytes() == requests_before

            # 編集中の保存とプレビューでも、ターンも自動枠・手動枠も変わらない
            pc_page.goto(editor)
            pc_page.get_by_label("説明").fill("編集を続ける。")
            _press(pc_page.get_by_role("button", name="プレビュー"), False)
            expect(pc_page.get_by_role("region", name="プレビュー")).to_contain_text(
                "編集を続ける。"
            )
            _save(pc_page, False)
            assert _snapshot(tmp_path / "saves") == saves
            phone_page.reload()
            expect(phone_page.get_by_text("2ターン目", exact=True)).to_be_visible()
            assert _snapshot(tmp_path / "saves") == saves

            assert _outside(paths) == []
            assert _outside(phone_paths) == []
            # 古い保存と反映の拒否はどちらも409で応え、Chromiumはそれをコンソールに記録する
            conflict = "status of 409 (Conflict)"
            assert [p for p in problems if conflict not in p] == []
            assert [p for p in phone_problems if conflict not in p] == []
        finally:
            pc.close()
            phone.close()


def _talk(page: Page) -> None:
    """セッションで会話を実行し、口上の送りが始まれば残りをスキップする。"""
    turn = page.locator("#session-status li").first.inner_text()
    _press(page.get_by_role("button", name=re.compile(r"^\d+ 会話$")), True)
    expect(page.locator("#session-status li").first).not_to_have_text(turn)
    skip = page.locator("#dialogue-skip")
    if skip.is_visible():
        _press(skip, True)


def test_未完成の人物を残して選んで反映しゲームで確かめ複数回の反映を再起動後にまとめて公開できる(
    browser: Browser, tmp_path: Path
):
    size = VIEWPORTS["スマートフォン小型"]
    content = _repo(tmp_path)
    remote = _remote(tmp_path, content.parent)
    pushed = _git(remote, "rev-parse", "HEAD").strip()
    options = ("--content-dir", str(content), "--root-path", ROOT)
    context = _new_context(browser, "スマートフォン小型")
    try:
        with _serve(tmp_path, *options) as url:
            page = context.new_page()
            problems = _watch(page)
            paths = _paths(page)
            page.goto(f"{url}{ROOT}/title")
            _press(page.get_by_role("button", name="新規開始"), True)
            _accept(page, "初めての朗読", True)

            # 未完成の人物を下書きに残し、完成した台詞の下書きを書く
            page.goto(f"{url}{ROOT}/editor/characters/new")
            page.get_by_label("ID").fill("haru")
            page.get_by_label("名前").fill("ハル")
            _save(page, True)
            page.goto(f"{url}{ROOT}/editor/dialogue/akari/talk/success")
            page.get_by_label("通常の台詞・候補1", exact=True).fill(
                "「反映で届いた台詞」"
            )
            _save(page, True)

            # 台詞だけを選んで反映する
            page.goto(f"{url}{ROOT}/")
            _press(page.get_by_role("link", name="ゲームに反映"), True)
            expect(
                page.get_by_text("人物：ハル（新しい人物）（未完成）")
            ).to_be_visible()
            expect(page.get_by_role("checkbox")).to_have_count(1)
            _press(page.get_by_role("checkbox", name="アカリ・会話・成功"), True)
            _assert_fits(page, size["width"])
            _press(page.get_by_role("button", name="選んだ下書きを反映"), True)
            expect(page.get_by_role("status")).to_contain_text("反映しました")

            # 再起動せずにゲームで反映した台詞を確かめる
            _press(page.get_by_role("link", name="ゲームに戻る"), True)
            _press(page.get_by_role("button", name="セッション開始"), True)
            _talk(page)
            expect(page.locator("#log")).to_contain_text("「反映で届いた台詞」")
            page.once("dialog", lambda dialog: dialog.accept())
            _press(_command(page, 31), True)
            _press(page.get_by_role("link", name="拠点へ戻る"), True)

            # 2回目の反映：契約中の依頼のタイトルを直す
            page.goto(f"{url}{ROOT}/editor/requests/akari1")
            page.get_by_label("タイトル").fill("初めての朗読会")
            _save(page, True)
            page.goto(f"{url}{ROOT}/editor/apply")
            _press(page.get_by_role("checkbox", name="依頼：初めての朗読"), True)
            _press(page.get_by_role("button", name="選んだ下書きを反映"), True)
            expect(page.get_by_role("status")).to_contain_text("反映しました")
            _press(page.get_by_role("link", name="ゲームに戻る"), True)
            expect(
                page.get_by_text("契約中の依頼 初めての朗読会", exact=True)
            ).to_be_visible()
            assert _outside(paths) == []
            assert problems == []

        # 再起動しても進行・下書き・反映済みの一覧が残り、まとめて公開できる
        with _serve(tmp_path, *options) as url:
            page = context.new_page()
            problems = _watch(page)
            paths = _paths(page)
            page.goto(f"{url}{ROOT}/title")
            _press(page.get_by_role("link", name="拠点に戻る"), True)
            expect(
                page.get_by_text("契約中の依頼 初めての朗読会", exact=True)
            ).to_be_visible()
            expect(page.get_by_text("本日のセッション 実施済み")).to_be_visible()

            page.goto(f"{url}{ROOT}/editor/characters")
            expect(page.get_by_role("link", name="ハル（haru）")).to_contain_text(
                "下書きあり"
            )
            page.goto(f"{url}{ROOT}/editor/apply")
            applied = page.get_by_role("region", name="反映済み（未公開）")
            expect(applied).to_contain_text("アカリ・会話・成功")
            expect(applied).to_contain_text("依頼：初めての朗読会")
            _press(page.get_by_role("link", name="公開前に差分を確認する"), True)
            expect(
                page.get_by_role("region", name="dialogue/akari.json")
            ).to_contain_text("「反映で届いた台詞」")
            expect(page.get_by_role("region", name="requests.json")).to_contain_text(
                "初めての朗読会"
            )
            expect(page.locator(".publish-file")).to_have_count(2)
            expect(page.get_by_text("公開できません")).to_have_count(0)
            _assert_fits(page, size["width"])
            _press(page.get_by_role("button", name="公開する"), True)
            expect(page.get_by_role("status")).to_have_text("公開しました")

            commits = _git(remote, "rev-list", f"{pushed}..HEAD").split()
            assert len(commits) == 1
            assert sorted(_changed(remote, commits[0])) == [
                "content/dialogue/akari.json",
                "content/requests.json",
            ]
            page.goto(f"{url}{ROOT}/editor/apply")
            expect(
                page.get_by_text("人物：ハル（新しい人物）（未完成）")
            ).to_be_visible()
            expect(
                page.get_by_role("region", name="反映済み（未公開）")
            ).to_contain_text("まだありません")
            assert _outside(paths) == []
            assert problems == []
    finally:
        context.close()
