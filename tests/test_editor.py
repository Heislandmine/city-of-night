import json
import re
import shutil
from html.parser import HTMLParser
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient

from city_of_night.__main__ import main
from city_of_night.web import create_app

from .content import SAMPLE

AKARI_TALK = "/editor/dialogue/akari/talk/success/3/1"
AKARI_TALK_LABEL = "アカリ・会話・成功・開始時の好感度50以上・候補1"
AKARI_TABLE = "/editor/dialogue/akari/talk/success"


class _FormReader(HTMLParser):
    """form_id の入力欄の値を集める。ボタンは含めない。"""

    def __init__(self, form_id: str = "table-editor") -> None:
        super().__init__()
        self._form_id = form_id
        self.fields: dict[str, str] = {}
        self._inside = False
        self._textarea: str | None = None
        self._select: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {key: value or "" for key, value in attrs}
        if tag == "form" and values.get("id") == self._form_id:
            self._inside = True
        if not self._inside:
            return
        name = values.get("name")
        if tag == "input" and name:
            # ブラウザと同じく、チェックのないチェックボックスは送らない
            if values.get("type") != "checkbox" or "checked" in values:
                self.fields[name] = values.get("value", "")
        elif tag == "textarea" and name:
            self._textarea = name
            self.fields[name] = ""
        elif tag == "select" and name:
            self._select = name
            self.fields[name] = ""
        elif tag == "option" and self._select and "selected" in values:
            self.fields[self._select] = values.get("value", "")

    def handle_endtag(self, tag: str) -> None:
        if tag == "form":
            self._inside = False
        elif tag == "textarea":
            self._textarea = None
        elif tag == "select":
            self._select = None

    def handle_data(self, data: str) -> None:
        if self._textarea:
            self.fields[self._textarea] += data


def _form(html: str, form_id: str = "table-editor") -> dict[str, str]:
    """編集画面の入力欄の値。既定は台詞表の入力欄。"""
    reader = _FormReader(form_id)
    reader.feed(html)
    reader.close()
    assert reader.fields, f"{form_id} の入力欄がない"
    return reader.fields


def test_台詞表を開くと規則の条件と候補と通常の台詞を優先順に入力欄へ並べる(
    tmp_path: Path,
):
    client = TestClient(create_app(tmp_path, SAMPLE, draft_dir=tmp_path / "drafts"))

    page = client.get(AKARI_TABLE)

    assert page.status_code == 200
    assert "アカリ・会話・成功" in page.text
    form = _form(page.text)
    assert form["version"] == "0"
    assert {key: form[key] for key in form if key.startswith("rule-1-")} == {
        "rule-1-conds": "1",
        "rule-1-cond-1-item": "affection",
        "rule-1-cond-1-min": "80",
        "rule-1-cond-1-max": "",
        "rule-1-lines": "2",
        "rule-1-line-1": "「あなたといると、時間が止まればいいのにって思う」",
        "rule-1-line-2": "「ねえ、もっと近くにいてもいい？」",
    }
    assert form["rules"] == "4"
    assert form["rule-2-cond-2-item"] == "ability.M"
    assert form["rule-2-cond-2-min"] == "1"
    assert form["rule-3-line-1"] == "「あなたと話すと、つい時間を忘れちゃうね」"
    assert form["default-lines"] == "1"
    assert form["default-line-1"] == "「ふふっ、そうなんだ」"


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


def test_一覧の台詞から台詞表の該当する候補へ移り下書きのある表の候補すべてに印を付ける(
    tmp_path: Path,
):
    drafts = tmp_path / "drafts"
    client = TestClient(create_app(tmp_path / "saves", SAMPLE, draft_dir=drafts))
    listed = client.get("/editor/dialogue", params={"character": "akari"}).text
    assert re.search(
        rf'<a class="dialogue-item" href="{AKARI_TABLE}#rule-3-line-1">\s*'
        rf"<span>{AKARI_TALK_LABEL}</span>",
        listed,
    )
    assert f'href="{AKARI_TABLE}#default-line-1"' in listed
    assert "下書きあり" not in listed

    client.post(AKARI_TABLE, data=_form(client.get(AKARI_TABLE).text) | {"op": "save"})

    listed = client.get("/editor/dialogue", params={"character": "akari"}).text
    marked = re.findall(
        r'<a class="dialogue-item"[^>]*>\s*<span>([^<]*)</span>'
        r'(?:(?!</a>).)*<span class="draft-mark">下書きあり</span>',
        listed,
    )
    assert len(marked) == 6
    assert all(label.startswith("アカリ・会話・成功・") for label in marked)


def test_旧URLの候補を開くと台詞表の該当する候補へ転送する(tmp_path: Path):
    client = TestClient(create_app(tmp_path, SAMPLE, draft_dir=tmp_path / "drafts"))

    for path, anchor in [
        (AKARI_TALK, "rule-3-line-1"),
        ("/editor/dialogue/akari/talk/success/default/1", "default-line-1"),
    ]:
        response = client.get(path, follow_redirects=False)
        assert response.status_code == 303
        assert response.headers["location"] == f"{AKARI_TABLE}#{anchor}"


def _snapshot(directory: Path) -> dict[str, bytes]:
    return {
        str(path.relative_to(directory)): path.read_bytes()
        for path in sorted(directory.rglob("*"))
        if path.is_file()
    }


def test_空の台詞を下書き保存してもゲームは元の台詞を使う(tmp_path: Path):
    saves = tmp_path / "saves"
    client = TestClient(create_app(saves, SAMPLE, draft_dir=tmp_path / "drafts"))
    client.post("/new")
    client.post("/accept/akari1")
    form = _form(client.get(AKARI_TABLE).text)
    form["default-line-1"] = ""

    assert _form(_post(client, form, "save"))["default-line-1"] == ""

    client.post("/session/start")
    page = client.post("/session/action/talk", headers={"HX-Request": "true"}).text
    assert "「ふふっ、そうなんだ」" in page


def test_下書きは選択中のコンテンツディレクトリごとに分かれる(tmp_path: Path):
    other = tmp_path / "other"
    shutil.copytree(SAMPLE, other)
    drafts = tmp_path / "drafts"
    sample = TestClient(create_app(tmp_path / "saves", SAMPLE, draft_dir=drafts))
    form = _form(sample.get(AKARI_TABLE).text)
    form["default-line-1"] = "「サンプルの下書き」"
    _post(sample, form, "save")

    page = TestClient(create_app(tmp_path / "saves", other, draft_dir=drafts)).get(
        AKARI_TABLE
    )

    form = _form(page.text)
    assert form["default-line-1"] == "「ふふっ、そうなんだ」"
    assert form["version"] == "0"


def test_PCで保存した後にスマホから古い版で保存すると拒否し入力と最新版を表示する(
    tmp_path: Path,
):
    client = TestClient(create_app(tmp_path, SAMPLE, draft_dir=tmp_path / "drafts"))
    opened = _form(client.get(AKARI_TABLE).text)
    _post(client, opened | {"default-line-1": "「PCで書いた台詞」"}, "save")
    phone = opened | {"default-line-1": "「スマホで書いた台詞」"}

    response = client.post(
        AKARI_TABLE, data=phone | {"op": "save"}, headers={"HX-Request": "true"}
    )

    assert response.status_code == 409
    assert "別の端末で先に保存されています" in response.text
    form = _form(response.text)
    assert form["default-line-1"] == "「スマホで書いた台詞」"
    assert form["version"] == "1"
    latest = re.search(
        r'<section class="latest".*?</section>', response.text, re.DOTALL
    )
    assert latest is not None
    assert "「PCで書いた台詞」" in latest.group(0)
    assert "下書きを保存しました" not in response.text
    assert _form(client.get(AKARI_TABLE).text)["default-line-1"] == "「PCで書いた台詞」"

    # 最新版を確認した上で保存し直すと、スマホの入力で上書きできる
    _post(client, form, "save")
    assert (
        _form(client.get(AKARI_TABLE).text)["default-line-1"]
        == "「スマホで書いた台詞」"
    )


@pytest.mark.parametrize("op", ["save", "add-line:1", "preview:1:1"])
@pytest.mark.parametrize(
    "headers",
    [
        {"Sec-Fetch-Site": "cross-site"},
        {"Origin": "https://evil.example"},
        {"Origin": "null"},
    ],
)
def test_外部サイトからの送信は拒否する(tmp_path: Path, headers, op):
    client = TestClient(create_app(tmp_path, SAMPLE, draft_dir=tmp_path / "drafts"))
    form = _form(client.get(AKARI_TABLE).text)

    response = client.post(
        AKARI_TABLE,
        data=form | {"default-line-1": "「外部から」", "op": op},
        headers=headers,
    )

    assert response.status_code == 403
    assert "「外部から」" not in response.text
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
    form = _form(client.get(AKARI_TABLE).text) | {"default-line-1": "「同じ画面から」"}

    _post(client, form, "save", **headers)

    assert _form(client.get(AKARI_TABLE).text)["default-line-1"] == "「同じ画面から」"


@pytest.mark.parametrize(
    "path",
    [
        "/editor/dialogue/nobody/talk/success",
        "/editor/dialogue/akari/talk/failure",
        "/editor/dialogue/akari/dance/success",
        "/editor/dialogue/akari/equip_perfume/failure",
        "/editor/dialogue/akari/perfume/failure",
        "/editor/dialogue/nobody/equip_perfume/success",
        "/editor/dialogue/..%2F..%2Fsaves%2Fauto/talk/success",
        "/editor/dialogue/akari/talk/..%2F..%2Fx",
    ],
)
def test_台詞ファイルになくゲームも使わない台詞表は開けず保存もしない(
    tmp_path: Path, path
):
    client = TestClient(create_app(tmp_path, SAMPLE, draft_dir=tmp_path / "drafts"))
    form = _form(client.get(AKARI_TABLE).text)

    assert client.get(path).status_code == 404
    # %2F を含むパスは旧URL（GETだけ受け付ける）の形になり、405で拒否されることもある
    assert client.post(path, data=form | {"op": "save"}).status_code in (404, 405)
    assert not (tmp_path / "drafts").exists()


@pytest.mark.parametrize(
    "path",
    [
        "/editor/dialogue/akari/talk/success/9/1",
        "/editor/dialogue/akari/talk/success/default/2",
        "/editor/dialogue/akari/talk/success/0/1",
        "/editor/dialogue/akari/talk/failure/1/1",
    ],
)
def test_旧URLで台詞ファイルにない位置は転送しない(tmp_path: Path, path):
    client = TestClient(create_app(tmp_path, SAMPLE, draft_dir=tmp_path / "drafts"))

    assert client.get(path, follow_redirects=False).status_code == 404


@pytest.mark.parametrize(
    "change",
    [{"rules": "1000"}, {"rules": "x"}, {"rule-1-lines": "-1"}, {"version": ""}],
)
def test_入力欄の数や版番号が読めない送信は拒否する(tmp_path: Path, change):
    client = TestClient(create_app(tmp_path, SAMPLE, draft_dir=tmp_path / "drafts"))
    form = _form(client.get(AKARI_TABLE).text) | change

    response = client.post(AKARI_TABLE, data=form | {"op": "save"})

    assert response.status_code == 400
    assert not (tmp_path / "drafts").exists()


def test_下書きを書き込めないと保存成功と表示せず入力を残す(tmp_path: Path):
    blocked = tmp_path / "drafts"
    blocked.write_text("ディレクトリを作れないようにする", encoding="utf-8")
    client = TestClient(create_app(tmp_path, SAMPLE, draft_dir=blocked))
    form = _form(client.get(AKARI_TABLE).text)
    form = _form(_post(client, form, "add-line:1"))
    form["rule-1-line-3"] = "「保存したい台詞」"

    response = client.post(
        AKARI_TABLE, data=form | {"op": "save"}, headers={"HX-Request": "true"}
    )

    assert response.status_code == 503
    assert "保存できません" in response.text
    assert "下書きを保存しました" not in response.text
    assert _form(response.text) == form


ROOT = "/city-of-night"


def test_公開パスを指定すると編集画面のURLがすべて接頭辞付きになり保存後も接頭辞付きで戻る(
    tmp_path: Path,
):
    client = TestClient(
        create_app(tmp_path, SAMPLE, root_path=ROOT, draft_dir=tmp_path / "drafts")
    )
    client.post("/new")
    form = _form(client.get(ROOT + AKARI_TABLE).text)

    def post(op: str) -> str:
        return client.post(
            ROOT + AKARI_TABLE, data=form | {"op": op}, headers={"HX-Request": "true"}
        ).text

    pages = {
        "タイトル": client.get("/title").text,
        "拠点": client.get("/").text,
        "一覧": client.get(ROOT + "/editor/dialogue").text,
        "編集": client.get(ROOT + AKARI_TABLE).text,
        "プレビュー": post("preview:1:1"),
        "保存結果": post("save"),
    }
    assert f'href="{ROOT}/editor/dialogue"' in pages["タイトル"]
    assert f'href="{ROOT}/editor/dialogue"' in pages["拠点"]
    for name, html in pages.items():
        urls = re.findall(r'(?:href|src|action|hx-get|hx-post)="(/[^"]*)"', html)
        assert urls, name
        assert [url for url in urls if not url.startswith(ROOT + "/")] == [], name

    response = client.post(
        ROOT + AKARI_TABLE,
        data=form | {"version": "1", "op": "save"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == f"{ROOT}{AKARI_TABLE}?saved=1"
    response = client.get(ROOT + AKARI_TALK, follow_redirects=False)
    assert response.headers["location"] == f"{ROOT}{AKARI_TABLE}#rule-3-line-1"


def _save_akari(app) -> None:
    client = TestClient(app)
    client.post(AKARI_TABLE, data=_form(client.get(AKARI_TABLE).text) | {"op": "save"})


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

    _save_akari(app)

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

    _save_akari(app)

    assert list((tmp_path / "drafts").glob("sample_content-*/dialogue/akari.json"))


def test_下書きを書いた後に元の台詞表が変わると編集画面で知らせる(tmp_path: Path):
    content = tmp_path / "content"
    shutil.copytree(SAMPLE, content)
    drafts = tmp_path / "drafts"
    client = TestClient(create_app(tmp_path / "saves", content, draft_dir=drafts))
    form = _form(client.get(AKARI_TABLE).text) | {"default-line-1": "「書きかけ」"}
    _post(client, form, "save")
    assert "元の台詞が変わっています" not in client.get(AKARI_TABLE).text
    path = content / "dialogue" / "akari.json"
    path.write_text(
        path.read_text(encoding="utf-8").replace(
            "「あなたと話すと、つい時間を忘れちゃうね」", "「書き換えられた台詞」"
        ),
        encoding="utf-8",
    )

    page = TestClient(create_app(tmp_path / "saves", content, draft_dir=drafts)).get(
        AKARI_TABLE
    )

    assert "元の台詞が変わっています" in page.text
    changed = re.search(
        r'<section class="latest" role="note">.*?</section>', page.text, re.DOTALL
    )
    assert changed is not None
    assert "「あなたと話すと、つい時間を忘れちゃうね」" in changed.group(0)
    assert _form(page.text)["default-line-1"] == "「書きかけ」"


def test_候補ごとに保存した旧形式の下書きを台詞表を開いたときに取り込む(
    tmp_path: Path,
):
    drafts = tmp_path / "drafts"
    client = TestClient(create_app(tmp_path / "saves", SAMPLE, draft_dir=drafts))
    _post(client, _form(client.get("/editor/dialogue/mio/talk/success").text), "save")
    [directory] = drafts.glob("sample_content-*/dialogue")
    old = "「あなたと話すと、つい時間を忘れちゃうね」"
    legacy = {
        "akari/talk/success/3/1": {
            "text": "「旧下書き」",
            "version": 2,
            "original": old,
        },
        "akari/talk/success/default/1": {
            "text": "「旧通常」",
            "version": 1,
            "original": "「ふふっ、そうなんだ」",
        },
        "akari/talk/success/9/1": {"text": "「範囲外」", "version": 1, "original": ""},
        "akari/kiss/success/default/1": {
            "text": "「キスの旧下書き」",
            "version": 1,
            "original": "「……ちょっと照れるね」",
        },
    }
    (directory / "akari.json").write_text(
        json.dumps(legacy, ensure_ascii=False), encoding="utf-8"
    )
    listed = client.get("/editor/dialogue", params={"character": "akari"}).text
    assert listed.count("下書きあり") == 6 + 4

    form = _form(client.get(AKARI_TABLE).text)

    assert form["version"] == "0"
    assert form["rule-3-line-1"] == "「旧下書き」"
    assert form["default-line-1"] == "「旧通常」"
    assert form["rule-1-line-1"] == "「あなたといると、時間が止まればいいのにって思う」"
    assert "「範囲外」" not in client.get(AKARI_TABLE).text
    _post(client, form, "save")
    saved = json.loads((directory / "akari.json").read_text(encoding="utf-8"))
    assert sorted(saved) == ["akari/kiss/success/default/1", "akari/talk/success"]
    assert _form(client.get(AKARI_TABLE).text)["rule-3-line-1"] == "「旧下書き」"
    kiss = _form(client.get("/editor/dialogue/akari/kiss/success").text)
    assert kiss["default-line-1"] == "「キスの旧下書き」"


def _post(client: TestClient, form: dict[str, str], op: str, **headers: str) -> str:
    """入力欄の値とボタンの操作を送り、HTMXと同じく入力欄の部分を受け取る。"""
    response = client.post(
        AKARI_TABLE,
        data=form | {"op": op},
        headers={"HX-Request": "true", **headers},
    )
    assert response.status_code == 200, response.text
    return response.text


def test_既存の規則に候補を追加して保存すると再起動後も元の候補と並んで残る(
    tmp_path: Path,
):
    drafts = tmp_path / "drafts"
    client = TestClient(create_app(tmp_path / "saves", SAMPLE, draft_dir=drafts))
    form = _form(client.get(AKARI_TABLE).text)

    form = _form(_post(client, form, "add-line:1"))
    assert form["rule-1-lines"] == "3"
    assert form["rule-1-line-3"] == ""
    form["rule-1-line-3"] = "「今夜はずっと一緒にいたいな」"
    saved = _post(client, form, "save")

    assert "下書きを保存しました" in saved
    restarted = TestClient(create_app(tmp_path / "saves", SAMPLE, draft_dir=drafts))
    form = _form(restarted.get(AKARI_TABLE).text)
    assert form["version"] == "1"
    assert [form[f"rule-1-line-{k}"] for k in (1, 2, 3)] == [
        "「あなたといると、時間が止まればいいのにって思う」",
        "「ねえ、もっと近くにいてもいい？」",
        "「今夜はずっと一緒にいたいな」",
    ]
    assert form["rule-1-cond-1-min"] == "80"
    assert form["rule-3-line-1"] == "「あなたと話すと、つい時間を忘れちゃうね」"
    assert form["default-line-1"] == "「ふふっ、そうなんだ」"


def test_ボタンの操作では保存せず通常の台詞の編集を保存しても他の人物の下書きや定義と保存枠を変えない(
    tmp_path: Path,
):
    content = tmp_path / "content"
    shutil.copytree(SAMPLE, content)
    saves, drafts = tmp_path / "saves", tmp_path / "drafts"
    client = TestClient(create_app(saves, content, draft_dir=drafts))
    client.post("/new")
    client.post("/accept/akari1")
    client.post("/save/1")
    mio = "/editor/dialogue/mio/talk/success"
    mio_form = _form(client.get(mio).text)
    mio_form["default-line-1"] = "「ミオの下書き」"
    client.post(mio, data=mio_form | {"op": "save"})
    before = {
        "content": _snapshot(content),
        "saves": _snapshot(saves),
        "drafts": _snapshot(drafts),
    }

    form = _form(client.get(AKARI_TABLE).text)
    form = _form(_post(client, form, "add-line:default"))
    form["default-line-1"] = "「書き直した通常の台詞」"
    form["default-line-2"] = "「通常の台詞の候補2」"
    form = _form(_post(client, form, "add-line:2"))

    assert _snapshot(drafts) == before["drafts"]
    assert _form(client.get(AKARI_TABLE).text)["default-lines"] == "1"
    _post(client, form, "save")
    form = _form(client.get(AKARI_TABLE).text)
    assert [form["default-line-1"], form["default-line-2"]] == [
        "「書き直した通常の台詞」",
        "「通常の台詞の候補2」",
    ]
    assert form["rule-2-lines"] == "2"
    assert _form(client.get(mio).text)["default-line-1"] == "「ミオの下書き」"
    assert _snapshot(content) == before["content"]
    assert _snapshot(saves) == before["saves"]


def _rules(form: dict[str, str]) -> list[str]:
    """規則ごとの最初の候補を優先順に並べる。"""
    return [form[f"rule-{r}-line-1"] for r in range(1, int(form["rules"]) + 1)]


def test_規則と条件を追加し上へ下へで優先順を変えて保存すると開き直しても順序と候補が残る(
    tmp_path: Path,
):
    drafts = tmp_path / "drafts"
    client = TestClient(create_app(tmp_path / "saves", SAMPLE, draft_dir=drafts))
    form = _form(client.get(AKARI_TABLE).text)

    form = _form(_post(client, form, "add-rule"))
    assert form["rules"] == "5"
    assert (form["rule-5-conds"], form["rule-5-lines"]) == ("1", "1")
    form |= {
        "rule-5-cond-1-item": "affection",
        "rule-5-cond-1-min": "90",
        "rule-5-line-1": "「新しい規則の台詞」",
    }
    form = _form(_post(client, form, "add-condition:5"))
    form |= {"rule-5-cond-2-item": "ability.M", "rule-5-cond-2-min": "2"}
    new = "「新しい規則の台詞」"
    form = _form(_post(client, form, "down:5"))  # 最後の規則は下へ動かない
    assert _rules(form).index(new) == 4
    for r in (5, 4, 3, 2):
        form = _form(_post(client, form, f"up:{r}"))
    assert _rules(form).index(new) == 0
    form = _form(_post(client, form, "up:1"))  # 先頭の規則は上へ動かない
    form = _form(_post(client, form, "down:1"))
    assert _rules(form).index(new) == 1
    form = _form(_post(client, form, "up:2"))
    _post(client, form, "save")

    form = _form(
        TestClient(create_app(tmp_path / "saves", SAMPLE, draft_dir=drafts))
        .get(AKARI_TABLE)
        .text
    )
    assert _rules(form)[0] == "「新しい規則の台詞」"
    assert [
        (form[f"rule-1-cond-{c}-item"], form[f"rule-1-cond-{c}-min"]) for c in (1, 2)
    ] == [("affection", "90"), ("ability.M", "2")]
    assert _rules(form)[1:] == [
        "「あなたといると、時間が止まればいいのにって思う」",
        "「気づいたら、あなたに何でも話してるね」",
        "「あなたと話すと、つい時間を忘れちゃうね」",
        "「ふふっ、もう少し話していたいな」",
    ]


def test_候補と条件と規則を削除できる(tmp_path: Path):
    client = TestClient(create_app(tmp_path, SAMPLE, draft_dir=tmp_path / "drafts"))
    form = _form(client.get(AKARI_TABLE).text)

    form = _form(_post(client, form, "remove-line:1:1"))
    assert (form["rule-1-lines"], form["rule-1-line-1"]) == (
        "1",
        "「ねえ、もっと近くにいてもいい？」",
    )
    form = _form(_post(client, form, "remove-condition:2:1"))
    assert (form["rule-2-conds"], form["rule-2-cond-1-item"]) == ("1", "ability.M")
    form = _form(_post(client, form, "remove-rule:3"))
    assert _rules(form) == [
        "「ねえ、もっと近くにいてもいい？」",
        "「気づいたら、あなたに何でも話してるね」",
        "「ふふっ、もう少し話していたいな」",
    ]
    form = _form(_post(client, form, "remove-line:default:1"))
    assert form["default-lines"] == "0"
    # 範囲外の位置は何も変えない
    assert _form(_post(client, form, "remove-line:9:1")) == form
    assert _form(_post(client, form, "remove-condition:1:5")) == form


def _problems(html: str) -> list[str]:
    match = re.search(r'<ul class="problems"[^>]*>(.*?)</ul>', html, re.DOTALL)
    return re.findall(r"<li>([^<]*)</li>", match.group(1)) if match else []


def test_未完成の入力は理由を表示し未完成のまま保存できる(tmp_path: Path):
    client = TestClient(create_app(tmp_path, SAMPLE, draft_dir=tmp_path / "drafts"))
    form = _form(client.get(AKARI_TABLE).text)
    assert _problems(client.get(AKARI_TABLE).text) == []

    form = _form(_post(client, form, "add-rule"))
    form |= {"rule-1-cond-1-min": "八十", "rule-2-cond-1-max": "3"}
    form = _form(_post(client, form, "add-condition:3"))
    form |= {"rule-3-cond-2-item": "ability.B"}
    form = _form(_post(client, form, "add-line:2"))
    form = _form(_post(client, form, "remove-line:4:1"))
    form = _form(_post(client, form, "remove-line:default:1"))
    form |= {"rule-5-line-1": "「新しい規則」"}
    page = _post(client, form, "save")

    assert "下書きを保存しました" in page
    assert _problems(page) == [
        "規則1：条件1の以上が数値ではありません",
        "規則2：条件1の以上が以下より大きくなっています",
        "規則2：候補2が空です",
        "規則3：条件2に以上か以下の数値がありません",
        "規則4：候補がありません",
        "規則5：条件1の判定項目を選んでください",
        "規則5：条件1に以上か以下の数値がありません",
        "通常の台詞：候補がありません",
    ]
    assert _problems(client.get(AKARI_TABLE).text) == _problems(page)


def _preview(html: str) -> dict[str, str]:
    """プレビュー欄の人物名・口上・ログの行。"""
    match = re.search(r'<section class="preview".*?name="version"', html, re.DOTALL)
    assert match is not None, "プレビューがない"
    body = match.group(0)

    def text(css: str) -> str:
        found = re.search(rf'class="{css}"[^>]*>([^<]*)<', body)
        assert found is not None, css
        return found.group(1)

    return {
        "人物": text("preview-name"),
        "条件": text("preview-rule"),
        "口上": text("line"),
        "コマンド": text("command"),
        "ログ": text("said"),
    }


def test_候補を指定すると未保存の入力をゲーム画面に近い表示で確認でき進行と保存枠を変えない(
    tmp_path: Path,
):
    saves, drafts = tmp_path / "saves", tmp_path / "drafts"
    client = TestClient(create_app(saves, SAMPLE, draft_dir=drafts))
    client.post("/new")
    client.post("/accept/akari1")
    client.post("/save/1")
    client.post("/session/start")
    client.post("/session/action/talk")
    before = {"saves": _snapshot(saves), "screen": client.get("/").text}
    form = _form(client.get(AKARI_TABLE).text)
    form["rule-1-line-2"] = "「プレビューしたい台詞」"

    page = _post(client, form, "preview:1:2")

    assert _preview(page) == {
        "人物": "アカリ",
        "条件": "規則1・候補2（開始時の好感度80以上）",
        "口上": "「プレビューしたい台詞」",
        "コマンド": "会話 成功",
        "ログ": "「プレビューしたい台詞」",
    }
    assert _form(page)["rule-1-line-2"] == "「プレビューしたい台詞」"
    assert _preview(_post(client, form, "preview:default:1"))["条件"] == (
        "通常の台詞・候補1（どの規則にも一致しないとき）"
    )
    assert {"saves": _snapshot(saves), "screen": client.get("/").text} == before
    assert not drafts.exists()


def test_登録済みの人物のまだない装着の台詞表を空のひな形から書き下書き保存とプレビューができる(
    tmp_path: Path,
):
    drafts = tmp_path / "drafts"
    client = TestClient(create_app(tmp_path, SAMPLE, draft_dir=drafts))
    path = "/editor/dialogue/akari/equip_perfume/success"

    page = client.get(path)

    assert page.status_code == 200
    assert "アカリ・香水装着・成功" in page.text
    form = _form(page.text)
    assert (form["version"], form["rules"], form["default-lines"]) == ("0", "0", "1")
    assert form["default-line-1"] == ""
    form["default-line-1"] = "「似合うかな」"
    preview = client.post(
        path, data=form | {"op": "preview:default:1"}, headers={"HX-Request": "true"}
    )
    assert _preview(preview.text)["コマンド"] == "香水装着 成功"
    saved = client.post(path, data=form | {"op": "save"}, follow_redirects=False)
    assert saved.status_code == 303
    reopened = _form(client.get(path).text)
    assert (reopened["version"], reopened["default-line-1"]) == ("1", "「似合うかな」")


def _options(html: str, name: str) -> list[str]:
    """選択欄 name の選択肢の値を並び順に返す。"""
    match = re.search(
        rf'<select[^>]*name="{name}"[^>]*>(.*?)</select>', html, re.DOTALL
    )
    assert match is not None, name
    return re.findall(r'<option value="([^"]*)"', match.group(1))


def test_セッション中の値の判定項目を今の項目の後に選べ時点を付けずに表示する(
    tmp_path: Path,
):
    client = TestClient(create_app(tmp_path, SAMPLE, draft_dir=tmp_path / "drafts"))
    page = client.get(AKARI_TABLE).text

    options = [value for value in _options(page, "rule-1-cond-1-item") if value]
    assert options == [
        "affection",
        *(f"ability.{part}" for part in "BCVAM"),
        "mood",
        "stamina",
        "lubrication",
        *(f"pleasure.{part}" for part in "BCVAM"),
    ]

    form = _form(page)
    form = _form(_post(client, form, "add-condition:1"))
    form = _form(_post(client, form, "add-condition:1"))
    form = _form(_post(client, form, "add-condition:1"))
    form |= {
        "rule-1-cond-1-item": "mood",
        "rule-1-cond-1-min": "60",
        "rule-1-cond-2-item": "stamina",
        "rule-1-cond-2-max": "2",
        "rule-1-cond-3-item": "lubrication",
        "rule-1-cond-3-min": "0.5",
        "rule-1-cond-4-item": "pleasure.M",
        "rule-1-cond-4-min": "0.5",
    }
    page = _post(client, form, "save")

    assert "下書きを保存しました" in page
    assert _problems(page) == []
    assert _preview(_post(client, form, "preview:1:1"))["条件"] == (
        "規則1・候補1（ムード60以上、体力2以下、潤滑0.5以上、累積M快感0.5以上）"
    )


def test_セッション中の値の条件も数値でなければ未完成とし範囲外の値は理由にしない(
    tmp_path: Path,
):
    client = TestClient(create_app(tmp_path, SAMPLE, draft_dir=tmp_path / "drafts"))
    form = _form(client.get(AKARI_TABLE).text)
    form = _form(_post(client, form, "add-condition:1"))
    form |= {
        "rule-1-cond-1-item": "mood",
        "rule-1-cond-1-min": "百五十",
        "rule-1-cond-2-item": "lubrication",
        "rule-1-cond-2-min": "2",
        "rule-2-cond-1-item": "mood",
        "rule-2-cond-1-min": "150",
    }

    page = _post(client, form, "save")

    assert _problems(page) == ["規則1：条件1の以上が数値ではありません"]


def _session_values(html: str) -> tuple[bool, list[str]]:
    """「セッション中の値」の欄が開いているかと、その中の入力欄の名前。"""
    match = re.search(
        r"<details([^>]*)>\s*<summary>セッション中の値</summary>(.*?)</details>",
        html,
        re.DOTALL,
    )
    assert match is not None, "セッション中の値の欄がない"
    return "open" in match.group(1), re.findall(
        r'<input[^>]*name="([^"]*)"', match.group(2)
    )


def test_台詞一覧のセッション中の値の欄は最初は閉じ8項目の入力欄をまとめる(
    tmp_path: Path,
):
    page = TestClient(create_app(tmp_path, SAMPLE)).get("/editor/dialogue").text

    assert _session_values(page) == (
        False,
        [
            "mood",
            "stamina",
            "lubrication",
            *(f"pleasure_{part}" for part in "BCVAM"),
        ],
    )


def _with_mood_rule(tmp_path: Path) -> Path:
    """アカリの会話の成功を、ムード60以上の規則と通常の台詞だけにした一時コピー。"""
    directory = tmp_path / "content"
    shutil.copytree(SAMPLE, directory)
    path = directory / "dialogue" / "akari.json"
    dialogue = json.loads(path.read_text(encoding="utf-8"))
    dialogue["talk"]["success"] = {
        "rules": [
            {"conditions": [{"item": "mood", "min": 60}], "lines": ["「高まった」"]}
        ],
        "default": ["「通常」"],
    }
    path.write_text(json.dumps(dialogue, ensure_ascii=False), encoding="utf-8")
    return directory


@pytest.mark.parametrize(
    ("mood", "items", "chosen"),
    [
        ("60", ["ムード60以上・候補1", "通常の台詞・候補1"], ["ムード60以上・候補1"]),
        ("59", ["通常の台詞・候補1"], ["通常の台詞・候補1"]),
    ],
)
def test_セッション中の値を入れるとその値でゲームが選ぶ規則に印を付け欄を開いて表示する(
    tmp_path: Path, mood, items, chosen
):
    client = TestClient(create_app(tmp_path, _with_mood_rule(tmp_path)))

    page = _akari_talk(client, mood=mood)

    prefix = "アカリ・会話・成功・"
    assert _items(page) == [prefix + item for item in items]
    assert _chosen(page) == [prefix + item for item in chosen]
    opened, _ = _session_values(page)
    assert opened
    assert f'value="{mood}"' in page
