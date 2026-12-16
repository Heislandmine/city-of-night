import re
import shutil
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient

from city_of_night.__main__ import main
from city_of_night.web import create_app

from .content import SAMPLE

AKARI_TALK = "/editor/dialogue/akari/talk/success/3/1"
AKARI_TALK_LABEL = "アカリ・会話・成功・開始時の好感度50以上・候補1"


def _items(html: str) -> list[str]:
    """一覧に並んだ台詞の条件の表示を返す。"""
    return re.findall(r'<a class="dialogue-item"[^>]*>\s*<span>([^<]*)</span>', html)


def _chosen(html: str) -> list[str]:
    """一覧で「この値で選ばれる」が付いた台詞の条件の表示を返す。"""
    return re.findall(
        r'<a class="dialogue-item"[^>]*>\s*<span>([^<]*)</span>(?:(?!</a>).)*'
        r'<span class="chosen-mark">この値で選ばれる</span>',
        html,
    )


def _version(html: str) -> str:
    match = re.search(r'<input type="hidden" name="version" value="(\d+)">', html)
    assert match is not None, "版番号がない"
    return match.group(1)


def _text(html: str) -> str:
    match = re.search(
        r'<textarea [^>]*name="text"[^>]*>(.*?)</textarea>', html, re.DOTALL
    )
    assert match is not None, "本文の入力欄がない"
    return match.group(1)


def test_タイトルから台詞の一覧に入り規則の条件と候補を日本語で表示する(
    tmp_path: Path,
):
    client = TestClient(create_app(tmp_path, SAMPLE))
    assert 'href="/editor/dialogue"' in client.get("/title").text

    items = _items(client.get("/editor/dialogue").text)

    # アカリ：会話の成功6件（規則の候補5件＋通常の台詞）とキスの成功・失敗の各4件
    # ミオ・レイ：従来形式の会話の成功4件とキスの成功・失敗の各4件
    assert len(items) == 14 + 12 * 2
    assert items[:6] == [
        "アカリ・会話・成功・開始時の好感度80以上・候補1",
        "アカリ・会話・成功・開始時の好感度80以上・候補2",
        "アカリ・会話・成功・開始時の好感度50以上、Mアビリティ Lv.1以上・候補1",
        "アカリ・会話・成功・開始時の好感度50以上・候補1",
        "アカリ・会話・成功・Mアビリティ Lv.1以上・候補1",
        "アカリ・会話・成功・通常の台詞・候補1",
    ]
    assert "レイ・キス・失敗・Mアビリティ Lv.1以上・候補1" in items


def test_人物とコマンドで絞り込むと該当する台詞だけを並べ選んだ条件を残す(
    tmp_path: Path,
):
    client = TestClient(create_app(tmp_path, SAMPLE))

    page = client.get(
        "/editor/dialogue", params={"character": "akari", "command": "kiss"}
    ).text

    items = _items(page)
    assert len(items) == 8
    assert all(item.startswith("アカリ・キス・") for item in items)
    assert '<option value="akari" selected>アカリ</option>' in page
    assert '<option value="kiss" selected>キス</option>' in page


def _akari_talk(client: TestClient, **values: str) -> str:
    params = {"character": "akari", "command": "talk", "outcome": "success"}
    return client.get("/editor/dialogue", params=params | values).text


@pytest.mark.parametrize(
    ("values", "items", "chosen"),
    [
        (
            {"affection": "79", "ability_M": "0"},
            ["開始時の好感度50以上・候補1", "通常の台詞・候補1"],
            ["開始時の好感度50以上・候補1"],
        ),
        (
            {"affection": "80", "ability_M": "0"},
            [
                "開始時の好感度80以上・候補1",
                "開始時の好感度80以上・候補2",
                "開始時の好感度50以上・候補1",
                "通常の台詞・候補1",
            ],
            ["開始時の好感度80以上・候補1", "開始時の好感度80以上・候補2"],
        ),
        (
            {"affection": "30", "ability_M": "0"},
            ["通常の台詞・候補1"],
            ["通常の台詞・候補1"],
        ),
    ],
    ids=["好感度79", "好感度80", "どの規則にも一致しない"],
)
def test_好感度とアビリティの値を入れるとその値で一致する台詞を並べ選ばれるものに印を付ける(
    tmp_path: Path, values, items, chosen
):
    page = _akari_talk(TestClient(create_app(tmp_path, SAMPLE)), **values)

    prefix = "アカリ・会話・成功・"
    assert _items(page) == [prefix + item for item in items]
    assert _chosen(page) == [prefix + item for item in chosen]
    assert f'value="{values["affection"]}"' in page


def test_未入力の項目では絞り込まず選ばれる規則が決まらなければ印を付けない(
    tmp_path: Path,
):
    client = TestClient(create_app(tmp_path, SAMPLE))

    # アビリティが未入力でも、好感度80以上の規則は好感度だけで判定できる
    page = _akari_talk(client, affection="80")
    assert len(_items(page)) == 6
    assert _chosen(page) == [
        "アカリ・会話・成功・開始時の好感度80以上・候補1",
        "アカリ・会話・成功・開始時の好感度80以上・候補2",
    ]

    # 好感度が未入力だと、最初の規則に一致するかが決まらない
    page = _akari_talk(client, ability_M="1")
    assert len(_items(page)) == 6
    assert _chosen(page) == []


def test_台詞を開くと元の台詞を表示し下書き保存すると再起動後も続きを編集できる(
    tmp_path: Path,
):
    drafts = tmp_path / "drafts"
    client = TestClient(create_app(tmp_path / "saves", SAMPLE, draft_dir=drafts))
    page = client.get(AKARI_TALK).text
    assert AKARI_TALK_LABEL in page
    assert _text(page) == "「あなたと話すと、つい時間を忘れちゃうね」"

    response = client.post(
        AKARI_TALK, data={"text": "「書きかけの台詞", "version": _version(page)}
    )

    assert response.status_code == 200
    assert "下書きを保存しました" in response.text
    restarted = TestClient(create_app(tmp_path / "saves", SAMPLE, draft_dir=drafts))
    page = restarted.get(AKARI_TALK).text
    assert _text(page) == "「書きかけの台詞"
    assert "下書きを保存しました" not in page
    listed = restarted.get("/editor/dialogue", params={"character": "akari"}).text
    assert re.search(
        r'<a class="dialogue-item"[^>]*>\s*<span>'
        + AKARI_TALK_LABEL
        + r'</span>\s*<span class="draft-mark">下書きあり</span>',
        listed,
    )
    assert listed.count("下書きあり") == 1


def _snapshot(directory: Path) -> dict[str, bytes]:
    return {
        str(path.relative_to(directory)): path.read_bytes()
        for path in sorted(directory.rglob("*"))
        if path.is_file()
    }


def test_空の台詞も下書き保存でき定義と進行と保存枠を変えない(tmp_path: Path):
    content = tmp_path / "content"
    shutil.copytree(SAMPLE, content)
    saves = tmp_path / "saves"
    client = TestClient(create_app(saves, content, draft_dir=tmp_path / "drafts"))
    client.post("/new")
    client.post("/accept/akari1")
    client.post("/save/1")
    before = {"content": _snapshot(content), "saves": _snapshot(saves)}
    home = client.get("/").text

    response = client.post(AKARI_TALK, data={"text": "", "version": "0"})

    assert response.status_code == 200
    assert _text(response.text) == ""
    assert {"content": _snapshot(content), "saves": _snapshot(saves)} == before
    assert client.get("/").text == home
    client.post("/session/start")
    page = client.post("/session/action/talk", headers={"HX-Request": "true"}).text
    assert "「ふふっ、そうなんだ」" in page


def test_下書きは選択中のコンテンツディレクトリごとに分かれる(tmp_path: Path):
    other = tmp_path / "other"
    shutil.copytree(SAMPLE, other)
    drafts = tmp_path / "drafts"
    sample = TestClient(create_app(tmp_path / "saves", SAMPLE, draft_dir=drafts))
    sample.post(AKARI_TALK, data={"text": "「サンプルの下書き」", "version": "0"})

    page = TestClient(create_app(tmp_path / "saves", other, draft_dir=drafts)).get(
        AKARI_TALK
    )

    assert _text(page.text) == "「あなたと話すと、つい時間を忘れちゃうね」"
    assert _version(page.text) == "0"


def test_PCで保存した後にスマホから古い版で保存すると拒否し入力と最新版を表示する(
    tmp_path: Path,
):
    client = TestClient(create_app(tmp_path, SAMPLE, draft_dir=tmp_path / "drafts"))
    opened = _version(client.get(AKARI_TALK).text)
    client.post(AKARI_TALK, data={"text": "「PCで書いた台詞」", "version": opened})

    response = client.post(
        AKARI_TALK,
        data={"text": "「スマホで書いた台詞」", "version": opened},
        headers={"HX-Request": "true"},
    )

    assert response.status_code == 409
    assert "別の端末で先に保存されています" in response.text
    assert _text(response.text) == "「スマホで書いた台詞」"
    assert "「PCで書いた台詞」" in response.text
    assert "下書きを保存しました" not in response.text
    assert _text(client.get(AKARI_TALK).text) == "「PCで書いた台詞」"


@pytest.mark.parametrize(
    "headers",
    [
        {"Sec-Fetch-Site": "cross-site"},
        {"Origin": "https://evil.example"},
        {"Origin": "null"},
    ],
)
def test_外部サイトからの下書き保存は拒否する(tmp_path: Path, headers):
    client = TestClient(create_app(tmp_path, SAMPLE, draft_dir=tmp_path / "drafts"))

    response = client.post(
        AKARI_TALK, data={"text": "「外部から」", "version": "0"}, headers=headers
    )

    assert response.status_code == 403
    assert (
        _text(client.get(AKARI_TALK).text)
        == "「あなたと話すと、つい時間を忘れちゃうね」"
    )
    assert not (tmp_path / "drafts").exists()


@pytest.mark.parametrize(
    "headers",
    [
        {"Sec-Fetch-Site": "same-origin", "Origin": "http://testserver"},
        {"Origin": "http://testserver"},
    ],
)
def test_同じサイトからの下書き保存は受け付ける(tmp_path: Path, headers):
    client = TestClient(create_app(tmp_path, SAMPLE, draft_dir=tmp_path / "drafts"))

    response = client.post(
        AKARI_TALK, data={"text": "「同じ画面から」", "version": "0"}, headers=headers
    )

    assert response.status_code == 200
    assert _text(client.get(AKARI_TALK).text) == "「同じ画面から」"


@pytest.mark.parametrize(
    "path",
    [
        "/editor/dialogue/nobody/talk/success/1/1",
        "/editor/dialogue/akari/talk/success/9/1",
        "/editor/dialogue/akari/talk/success/default/2",
        "/editor/dialogue/akari/talk/success/0/1",
        "/editor/dialogue/akari/talk/failure/1/1",
        "/editor/dialogue/..%2F..%2Fsaves%2Fauto/talk/success/1/1",
        "/editor/dialogue/akari/talk/success/1/..%2F..%2Fx",
    ],
)
def test_台詞ファイルにない位置は開けず保存もしない(tmp_path: Path, path):
    client = TestClient(create_app(tmp_path, SAMPLE, draft_dir=tmp_path / "drafts"))

    assert client.get(path).status_code == 404
    assert client.post(path, data={"text": "「x」", "version": "0"}).status_code == 404
    assert not (tmp_path / "drafts").exists()


def test_下書きを書き込めないと保存成功と表示せず入力を残す(tmp_path: Path):
    blocked = tmp_path / "drafts"
    blocked.write_text("ディレクトリを作れないようにする", encoding="utf-8")
    client = TestClient(create_app(tmp_path, SAMPLE, draft_dir=blocked))

    response = client.post(
        AKARI_TALK,
        data={"text": "「保存したい台詞」", "version": "0"},
        headers={"HX-Request": "true"},
    )

    assert response.status_code == 503
    assert "保存できません" in response.text
    assert "下書きを保存しました" not in response.text
    assert _text(response.text) == "「保存したい台詞」"
    assert _version(response.text) == "0"


ROOT = "/city-of-night"


def test_公開パスを指定すると編集画面のURLがすべて接頭辞付きになり保存後も接頭辞付きで戻る(
    tmp_path: Path,
):
    client = TestClient(
        create_app(tmp_path, SAMPLE, root_path=ROOT, draft_dir=tmp_path / "drafts")
    )
    client.post("/new")
    pages = {
        "タイトル": client.get("/title").text,
        "拠点": client.get("/").text,
        "一覧": client.get(ROOT + "/editor/dialogue").text,
        "編集": client.get(ROOT + AKARI_TALK).text,
        "保存結果": client.post(
            ROOT + AKARI_TALK,
            data={"text": "「x」", "version": "0"},
            headers={"HX-Request": "true"},
        ).text,
    }
    assert f'href="{ROOT}/editor/dialogue"' in pages["タイトル"]
    assert f'href="{ROOT}/editor/dialogue"' in pages["拠点"]
    for name, html in pages.items():
        urls = re.findall(r'(?:href|src|action|hx-get|hx-post)="(/[^"]*)"', html)
        assert urls, name
        assert [url for url in urls if not url.startswith(ROOT + "/")] == [], name

    response = client.post(
        ROOT + AKARI_TALK,
        data={"text": "「y」", "version": "1"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == f"{ROOT}{AKARI_TALK}?saved=1"


def test_webオプションでdraft_dirを指定するとその場所に下書きを保存する(
    monkeypatch, tmp_path: Path
):
    calls = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **options: calls.append(app))
    drafts = tmp_path / "my-drafts"
    main(
        ["--web", "--content-dir", str(SAMPLE), "--save-dir", str(tmp_path / "saves")]
        + ["--draft-dir", str(drafts)]
    )
    [app] = calls

    TestClient(app).post(AKARI_TALK, data={"text": "「x」", "version": "0"})

    assert [path.parent.name for path in drafts.glob("*/dialogue/akari.json")] == [
        "dialogue"
    ]
    assert not (tmp_path / "saves" / "drafts").exists()


def test_webオプションのdraft_dirは既定で作業ディレクトリのdraftsになる(
    monkeypatch, tmp_path: Path
):
    monkeypatch.chdir(tmp_path)
    calls = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **options: calls.append(app))
    main(["--web", "--content-dir", str(SAMPLE)])
    [app] = calls

    TestClient(app).post(AKARI_TALK, data={"text": "「x」", "version": "0"})

    assert list((tmp_path / "drafts").glob("sample_content-*/dialogue/akari.json"))


def test_下書きを書いた後に元の台詞が変わると編集画面で知らせる(tmp_path: Path):
    content = tmp_path / "content"
    shutil.copytree(SAMPLE, content)
    drafts = tmp_path / "drafts"
    client = TestClient(create_app(tmp_path / "saves", content, draft_dir=drafts))
    client.post(AKARI_TALK, data={"text": "「書きかけ」", "version": "0"})
    assert "元の台詞が変わっています" not in client.get(AKARI_TALK).text
    path = content / "dialogue" / "akari.json"
    path.write_text(
        path.read_text(encoding="utf-8").replace(
            "「あなたと話すと、つい時間を忘れちゃうね」", "「書き換えられた台詞」"
        ),
        encoding="utf-8",
    )

    page = TestClient(create_app(tmp_path / "saves", content, draft_dir=drafts)).get(
        AKARI_TALK
    )

    assert "元の台詞が変わっています" in page.text
    assert "「あなたと話すと、つい時間を忘れちゃうね」" in page.text
    assert _text(page.text) == "「書きかけ」"
