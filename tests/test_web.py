import re
from dataclasses import replace
from pathlib import Path
from types import MappingProxyType

import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient

from city_of_night import game
from city_of_night.__main__ import main
from city_of_night.web import create_app

from .content import SAMPLE, sample


def test_トップページにタイトル画面のHTMLが返る(tmp_path: Path):
    response = TestClient(create_app(tmp_path, SAMPLE)).get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "<title>City of Night</title>" in response.text
    assert "<h1>City of Night</h1>" in response.text


@pytest.mark.parametrize(
    ("path", "content_type"),
    [
        ("/static/htmx.min.js", "text/javascript"),
        ("/static/app.js", "text/javascript"),
        ("/static/app.css", "text/css"),
    ],
)
def test_タイトル画面が参照する静的ファイルを配信する(
    tmp_path: Path, path, content_type
):
    client = TestClient(create_app(tmp_path, SAMPLE))
    assert f'"{path}"' in client.get("/").text
    response = client.get(path)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith(content_type)
    assert response.content


ROOT = "/city-of-night"


@pytest.mark.parametrize(
    "path", ["/static/htmx.min.js", "/static/app.js", "/static/app.css"]
)
def test_公開パスを指定すると静的ファイルを接頭辞付きで参照し接頭辞なしでも配信する(
    tmp_path: Path, path
):
    client = TestClient(create_app(tmp_path, SAMPLE, root_path=ROOT))
    page = client.get("/").text
    assert f'"{ROOT}{path}"' in page
    assert f'"{path}"' not in page
    assert client.get(path).status_code == 200
    assert client.get(ROOT + path).status_code == 200


def test_公開パスを指定すると新規開始後に接頭辞付きの拠点へ転送する(tmp_path: Path):
    client = TestClient(create_app(tmp_path, SAMPLE, root_path=ROOT))
    response = client.post("/new", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == f"{ROOT}/"


def test_公開パスを指定すると各画面のURLがすべて接頭辞付きになる(tmp_path: Path):
    client = TestClient(create_app(tmp_path, SAMPLE, root_path=ROOT))
    pages = {"新規開始後の拠点": client.post("/new").text}
    pages["タイトル"] = client.get("/title").text
    pages["保存枠"] = client.post("/save/1", headers={"HX-Request": "true"}).text
    pages["受注後の拠点"] = client.post("/accept/akari1").text
    pages["セッション"] = client.post("/session/start").text
    pages["成果"] = client.post("/session/finish").text
    pages["翌日"] = client.post("/next-day").text
    pages["精算結果"] = client.post("/settle").text
    for name, html in pages.items():
        urls = re.findall(r'(?:href|src|action|hx-get|hx-post)="(/[^"]*)"', html)
        assert urls, name
        assert [url for url in urls if not url.startswith(ROOT + "/")] == [], name


@pytest.mark.parametrize(
    ("argv", "host", "port"),
    [
        (["--web"], "127.0.0.1", 8000),
        (["--web", "--host", "0.0.0.0", "--port", "8123"], "0.0.0.0", 8123),
    ],
)
def test_webオプションで指定した待受先にサーバーを起動する(
    monkeypatch, argv, host, port
):
    calls = []
    monkeypatch.setattr(
        uvicorn, "run", lambda app, **options: calls.append((app, options))
    )
    main([*argv, "--content-dir", str(SAMPLE)])
    [(app, options)] = calls
    assert isinstance(app, FastAPI)
    assert options["host"] == host
    assert options["port"] == port


def test_webオプションで公開パスを指定すると接頭辞付きのURLを返すサーバーを起動する(
    monkeypatch, tmp_path: Path
):
    calls = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **options: calls.append(app))
    main(
        [
            "--content-dir",
            str(SAMPLE),
            "--web",
            "--save-dir",
            str(tmp_path),
            "--root-path",
            ROOT,
        ]
    )
    [app] = calls
    assert f'"{ROOT}/static/app.css"' in TestClient(app).get("/").text


def test_保存がなければタイトルから新規開始して拠点に入る(tmp_path: Path):
    client = TestClient(create_app(tmp_path, SAMPLE))
    assert "新規開始" in client.get("/").text

    response = client.post("/new")

    assert response.status_code == 200
    assert response.url.path == "/"
    assert "1日目" in response.text
    assert "所持金 0" in response.text
    assert "契約中の依頼 なし" in response.text
    assert "本日のセッション 未実施" in response.text


def test_再起動すると新規開始時の自動保存から拠点に戻る(tmp_path: Path):
    TestClient(create_app(tmp_path, SAMPLE)).post("/new")

    response = TestClient(create_app(tmp_path, SAMPLE)).get("/")

    assert "1日目" in response.text
    assert "新規開始" not in response.text


def test_拠点で手動枠に保存すると枠一覧に日付と所持金が表示される(tmp_path: Path):
    client = TestClient(create_app(tmp_path, SAMPLE))
    client.post("/new")

    response = client.post("/save/3")

    assert response.status_code == 200
    assert "枠3に保存しました" in response.text
    page = client.get("/").text
    assert "枠3 1日目 所持金 0" in page
    assert "枠1 空き" in page


def test_タイトルから手動枠をロードすると拠点に入り再起動後も続きから始まる(
    tmp_path: Path,
):
    saved = game.new_game(sample(), tmp_path)
    saved.next_day()
    saved.next_day()
    saved.save(4)
    client = TestClient(create_app(tmp_path, SAMPLE))
    client.post("/new")

    title = client.get("/title").text
    assert "新規開始" in title
    assert "枠4 3日目 所持金 0" in title
    response = client.post("/load/4")

    assert response.url.path == "/"
    assert "3日目" in response.text
    assert "3日目" in TestClient(create_app(tmp_path, SAMPLE)).get("/").text


@pytest.mark.parametrize("slot", ["7", "11", "x"])
def test_ロードできない枠を指定しても進行中のゲームは変わらない(tmp_path: Path, slot):
    client = TestClient(create_app(tmp_path, SAMPLE))
    client.post("/new")

    response = client.post(f"/load/{slot}")

    assert response.status_code == 404
    assert "1日目" in client.get("/").text


def test_保存できない枠を指定すると理由を表示し枠は作られない(tmp_path: Path):
    client = TestClient(create_app(tmp_path, SAMPLE))
    client.post("/new")

    response = client.post("/save/11")

    assert "保存できません：手動保存の枠は1〜10で指定してください" in response.text
    assert "枠11" not in client.get("/").text


def test_拠点からタイトルに移動できる(tmp_path: Path):
    client = TestClient(create_app(tmp_path, SAMPLE))
    client.post("/new")

    assert 'href="/title"' in client.get("/").text


def _split_footer(html: str) -> tuple[str, str]:
    """拠点のHTMLを、フッターより前の本文とフッターに分ける。"""
    match = re.search(r'<footer id="home-menu".*?</footer>', html, re.DOTALL)
    assert match is not None, "#home-menu がない"
    return html[: match.start()], match.group()


def _menu_entries(footer: str) -> list[str]:
    """フッターの入口（折りたたみの見出しとリンク）を並び順に返す。"""
    pattern = r"<summary>(.*?)</summary>|<a [^>]*>(.*?)</a>"
    return [summary or link for summary, link in re.findall(pattern, footer)]


def _menus(footer: str) -> list[str]:
    """フッター直下の折りたたみの開始タグを返す。"""
    return re.findall(r'<details name="home-menu"[^>]*>', footer)


def test_拠点の本文に状態と日々の操作を残しフッターに5項目の入口を閉じてまとめる(
    tmp_path: Path,
):
    client = TestClient(create_app(tmp_path, SAMPLE))
    client.post("/new")

    body, footer = _split_footer(client.post("/accept/rei1").text)

    for text in ["1日目", "所持金 0", "本日のセッション 未実施"]:
        assert text in body
    assert 'id="contract"' in body
    assert 'action="/session/start"' in body
    assert 'action="/next-day"' in body
    for section in [
        'id="requests"',
        'id="slots"',
        'id="settings"',
        'href="/title"',
        'href="/editor/dialogue"',
    ]:
        assert section not in body
    assert [
        entry
        for entry in _menu_entries(footer)
        if entry in {"依頼一覧", "保存とロード", "台詞の編集", "タイトルへ", "設定"}
    ] == ["依頼一覧", "保存とロード", "台詞の編集", "タイトルへ", "設定"]
    assert 'href="/title"' in footer
    menus = _menus(footer)
    assert len(menus) == 3
    assert [menu for menu in menus if " open" in menu] == []


def test_試作終了後の拠点のフッターには依頼一覧の入口を出さない(tmp_path: Path):
    saved = game.new_game(sample(), tmp_path)
    for request_id in ["akari1", "rei1", "mio1"]:
        saved.accept_request(request_id)
        saved.settle()
    saved.autosave()

    _, footer = _split_footer(TestClient(create_app(tmp_path, SAMPLE)).get("/").text)

    assert "依頼一覧" not in _menu_entries(footer)
    assert _menu_entries(footer) == [
        "保存とロード",
        "台詞の編集",
        "人物の編集",
        "依頼の編集",
        "コマンドの編集",
        "素質の編集",
        "ゲームに反映",
        "タイトルへ",
        "設定",
    ]


def test_拠点で保存すると開いた保存枠の中身だけを結果に差し替える(tmp_path: Path):
    client = TestClient(create_app(tmp_path, SAMPLE))
    client.post("/new")
    page = client.get("/").text
    target = re.search(r'hx-post="/save/2" hx-target="(#[\w-]+)"', page)
    assert target is not None

    response = client.post("/save/2", headers={"HX-Request": "true"}).text

    # 折りたたみごと差し替えると開閉状態が失われるため、見出しの内側だけを返す
    assert re.match(rf'\s*<[a-z]+ id="{target.group(1)[1:]}"', response)
    assert re.search(
        rf'<details [^>]*id="slots"[^>]*>\s*<summary>保存とロード</summary>\s*<[a-z]+ id="{target.group(1)[1:]}"',
        page,
    )
    assert "<details" not in response
    assert "<summary>" not in response
    assert "枠2に保存しました" in response
    assert "枠2 1日目 所持金 0" in response


def test_タイトル画面の保存枠はロードの見出しの下に閉じてまとめる(tmp_path: Path):
    client = TestClient(create_app(tmp_path, SAMPLE))
    client.post("/new")
    client.post("/save/1")

    title = client.get("/title").text

    match = re.search(
        r'<details [^>]*id="slots"[^>]*>\s*<summary>(.*?)</summary>', title
    )
    assert match is not None
    assert match.group(1) == "ロード"
    assert " open" not in match.group()
    assert "枠1 1日目 所持金 0" in title


def test_web版はsave_dirの保存先を使い旧save_jsonを変更しない(
    monkeypatch, tmp_path: Path
):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "save.json").write_text('{"old": true}', encoding="utf8")
    apps = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **options: apps.append(app))
    main(["--content-dir", str(SAMPLE), "--web", "--save-dir", "web-saves"])
    client = TestClient(apps[0])

    client.post("/new")
    client.post("/save/1")
    client.post("/load/1")

    assert (
        "1日目" in TestClient(create_app(tmp_path / "web-saves", SAMPLE)).get("/").text
    )
    assert (tmp_path / "save.json").read_text(encoding="utf8") == '{"old": true}'


def _section(html: str, section_id: str) -> str:
    match = re.search(rf'<section id="{section_id}".*?</section>', html, re.DOTALL)
    assert match is not None, f"#{section_id} がない"
    return match.group()


def test_拠点に初期3候補と受注前に公開する項目を表示する(tmp_path: Path):
    client = TestClient(create_app(tmp_path, SAMPLE))

    requests = _section(client.post("/new").text, "requests")

    for title in ["初めての朗読", "夜景の下見", "音合わせ"]:
        assert f"<summary>{title}</summary>" in requests
    assert requests.count("<details") == 3
    for text in [
        "初めての朗読に向けてアカリと信頼を築く。",
        "アカリ 24歳 書店員",
        "休日は朗読会に通う。",
        "契約期間 3日",
        "好感度 40以上 100 G",
        "Mアビリティ Lv1以上 150 G",
        "全達成ボーナス 50 G",
    ]:
        assert text in requests


def test_受注すると契約中の対象者の状態と目標の達成状況を表示する(tmp_path: Path):
    saved = game.new_game(sample(), tmp_path)
    akari = saved.people["akari"]
    saved.update_person(replace(akari.character, affection=45.5), 72)
    saved.autosave()
    client = TestClient(create_app(tmp_path, SAMPLE))

    response = client.post("/accept/akari1")

    assert response.status_code == 200
    assert response.url.path == "/"
    assert "契約中の依頼 初めての朗読" in response.text
    assert "残り日数 3" in response.text
    assert _gauges(response.text, "contract") == {
        "体力": ({"min": "0", "max": "100", "value": "72"}, "72/100"),
        "好感度": ({"min": "-100", "max": "100", "value": "45.5"}, "45.5"),
    }
    contract = _section(response.text, "contract")
    for text in [
        "B Lv0",
        "M Lv0",
        "好感度 40以上 達成",
        "Mアビリティ Lv1以上 未達成",
    ]:
        assert text in contract


def test_受注を自動保存し再起動後も契約が続く(tmp_path: Path):
    TestClient(create_app(tmp_path, SAMPLE)).post("/new")
    TestClient(create_app(tmp_path, SAMPLE)).post("/accept/mio1")

    page = TestClient(create_app(tmp_path, SAMPLE)).get("/").text

    assert "契約中の依頼 音合わせ" in page
    assert "体力 90/90" in _text(_section(page, "contract"))


@pytest.mark.parametrize(
    ("request_id", "reason"),
    [("rei1", "すでに契約中です"), ("akari1", "すでに契約中です")],
)
def test_契約中に受注すると拒否し契約は変わらない(tmp_path: Path, request_id, reason):
    client = TestClient(create_app(tmp_path, SAMPLE))
    client.post("/new")
    client.post("/accept/akari1")

    response = client.post(f"/accept/{request_id}")

    assert response.status_code == 409
    assert f"受注できません：{reason}" in response.text
    assert "契約中の依頼 初めての朗読" in client.get("/").text


@pytest.mark.parametrize("request_id", ["akari2", "unknown"])
def test_候補にない依頼は受注できない(tmp_path: Path, request_id):
    client = TestClient(create_app(tmp_path, SAMPLE))
    client.post("/new")

    response = client.post(f"/accept/{request_id}")

    assert response.status_code == 409
    assert "受注できません：候補にない依頼です" in response.text
    assert "契約中の依頼 なし" in client.get("/").text


def test_受注の自動保存に失敗すると受注前に戻り再試行できる(tmp_path: Path):
    client = TestClient(create_app(tmp_path, SAMPLE))
    client.post("/new")
    auto = tmp_path / "auto.json"
    auto.unlink()
    auto.mkdir()

    response = client.post("/accept/akari1")

    assert response.status_code == 503
    assert "自動保存に失敗しました。もう一度受注してください" in response.text
    assert "契約中の依頼 なし" in client.get("/").text

    auto.rmdir()
    retried = client.post("/accept/akari1")

    assert "契約中の依頼 初めての朗読" in retried.text
    assert (
        "契約中の依頼 初めての朗読"
        in TestClient(create_app(tmp_path, SAMPLE)).get("/").text
    )


def test_契約中は受注ボタンを出さず契約中の依頼を候補から除く(tmp_path: Path):
    client = TestClient(create_app(tmp_path, SAMPLE))
    before = _section(client.post("/new").text, "requests")
    for request_id in ["akari1", "rei1", "mio1"]:
        assert f'action="/accept/{request_id}"' in before

    after = _section(client.post("/accept/akari1").text, "requests")

    assert "/accept/" not in after
    assert "初めての朗読" not in after
    assert "<summary>夜景の下見</summary>" in after
    assert "<summary>音合わせ</summary>" in after


def _assert_hides_private(html: str) -> None:
    """受注前の応答に、育成で変わる状態と達成状況が含まれないことを確かめる。"""
    assert 'id="contract"' not in html
    for text in ["体力", "52.25", "63", "Lv1 ", "B Lv", "未達成"]:
        assert text not in html


def test_再登場した人物の状態は受注前のHTMLと拒否の応答に含めない(tmp_path: Path):
    saved = game.new_game(sample(), tmp_path)
    akari = saved.people["akari"].character
    levels = MappingProxyType({**akari.ability_levels, "M": 1})
    saved.update_person(replace(akari, affection=52.25, ability_levels=levels), 63)
    saved.accept_request("akari1")
    assert saved.settle().completed
    client = TestClient(create_app(tmp_path, SAMPLE))

    page = client.get("/").text
    rejected = client.post("/accept/akari3")

    assert "<summary>二人で読む物語</summary>" in page
    assert "アカリ 24歳 書店員" in page
    _assert_hides_private(page)
    assert rejected.status_code == 409
    _assert_hides_private(rejected.text)


# セッション画面のコマンドはHTMXで送信する
HTMX = {"HX-Request": "true"}


def _start_session(tmp_path: Path) -> TestClient:
    client = TestClient(create_app(tmp_path, SAMPLE), headers=HTMX)
    client.post("/new")
    client.post("/accept/akari1")
    client.post("/session/start")
    return client


def _commands(html: str) -> list[tuple[str, str, str]]:
    """コマンド一覧の（番号, 表示名, 送信先）を表示順に返す。"""
    return re.findall(
        r'hx-post="(/session/[^"]+)".*?data-number="(\d+)"[^>]*>\s*\d+ ([^<]+?)\s*</button>',
        _section(html, "commands"),
        re.DOTALL,
    )


def test_拠点からセッションを開始するとカテゴリ別に固定番号のコマンドを表示する(
    tmp_path: Path,
):
    client = _start_session(tmp_path)

    page = client.get("/").text

    commands = _section(page, "commands")
    headings = re.findall(r"<h3>(.+?)</h3>", commands)
    assert headings == ["基本", "装着", "環境", "その他"]
    assert _commands(page) == [
        ("/session/action/talk", "1", "会話"),
        ("/session/action/kiss", "2", "キス"),
        ("/session/action/equip_perfume", "11", "香水装着"),
        ("/session/action/equip_accessory", "12", "アクセサリー装着"),
        ("/session/action/enable_light", "21", "照明オン"),
        ("/session/action/enable_bgm", "22", "BGMオン"),
        ("/session/finish", "31", "セッション終了"),
    ]
    status = _text(_section(page, "session-status"))
    for text in ["アカリ", "1ターン目", "体力 100/100", "ムード 20", "好感度 30"]:
        assert text in status


def _gauges(
    html: str, section_id: str = "session-status"
) -> dict[str, tuple[dict[str, str], str]]:
    """ゲージを {項目名: (meter要素の属性, 併記した数値)} で返す。"""
    status = _section(html, section_id)
    gauges = {}
    for label, attributes, text in re.findall(
        r'<li class="gauge"><span class="label">(.+?)</span>\s*'
        r"<meter([^>]*)>.*?</meter>\s*<span class=\"value\">(.+?)</span></li>",
        status,
        re.DOTALL,
    ):
        gauges[label] = (dict(re.findall(r'(\w+)="([^"]*)"', attributes)), text)
    return gauges


def test_上限のある値はゲージと数値を併記し好感度は未確定の増減を区別する(
    tmp_path: Path,
):
    client = _start_session(tmp_path)

    assert _gauges(client.get("/").text) == {
        "体力": ({"min": "0", "max": "100", "value": "100"}, "100/100"),
        "ムード": ({"min": "0", "max": "100", "value": "20"}, "20"),
        "好感度": ({"min": "-100", "max": "100", "value": "30"}, "30"),
        "潤滑": ({"min": "0", "max": "1", "value": "0"}, "0%"),
    }
    talked = _gauges(client.post("/session/action/talk").text)
    assert talked["体力"] == ({"min": "0", "max": "100", "value": "95"}, "95/100")
    assert talked["ムード"] == ({"min": "0", "max": "100", "value": "60"}, "60")
    # 好感度の増減はセッション終了まで確定しないため、開始時の値に併記する
    assert talked["好感度"] == (
        {"min": "-100", "max": "100", "value": "35"},
        "30（+5）",
    )


def _text(html: str) -> str:
    """タグを除き、画面に見える文字を空白1つで区切って返す。"""
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).strip()


def _details(html: str) -> tuple[list[list[str]], dict[str, str]]:
    """詳細欄の部位別の表の各行と、それ以外の {見出し: 内容} を返す。"""
    match = re.search(r'<details id="details".*?</details>', html, re.DOTALL)
    assert match is not None, "#details がない"
    rows = [
        [_text(cell) for cell in re.findall(r"<t[hd]>(.*?)</t[hd]>", row)]
        for row in re.findall(r"<tr>(.*?)</tr>", match.group(), re.DOTALL)
    ]
    items = re.findall(r"<dt>(.*?)</dt>\s*<dd>(.*?)</dd>", match.group(), re.DOTALL)
    return rows, {_text(term): _text(value) for term, value in items}


def test_詳細欄に部位別の快感と経験と成長と成果と目標の達成状況を表示する(
    tmp_path: Path,
):
    client = _start_session(tmp_path)
    client.post("/session/action/talk")

    rows, items = _details(client.post("/session/action/kiss").text)

    assert rows == [
        ["", "累積快感", "経験", "獲得経験"],
        ["B", "0", "0", "0"],
        ["C", "0", "0", "0"],
        ["V", "0", "0", "0"],
        ["A", "0", "0", "0"],
        ["M", "0.055", "0", "5.5"],
    ]
    assert items == {
        "アビリティ": "B Lv0 C Lv0 V Lv0 A Lv0 M Lv0",
        "素質": "trait_1・trait_3",
        "刻印": "なし",
        "セッション成果": "好感度 +15",
        "依頼の目標": "好感度 40以上 未達成 Mアビリティ Lv1以上 未達成",
    }


def test_コマンドを実行するとターンが進み装着と解除は同じ番号を共有する(tmp_path: Path):
    client = _start_session(tmp_path)

    response = client.post("/session/action/equip_perfume")

    assert response.status_code == 200
    status = _section(response.text, "session-status")
    assert "2ターン目" in status
    assert "装着 香水" in status
    assert ("/session/action/remove_perfume", "11", "香水解除") in _commands(
        response.text
    )
    assert "/session/action/equip_perfume" not in response.text
    assert "2ターン目" in client.get("/").text


def test_処理時点で選べないコマンドは実行不可としてターンを進めない(tmp_path: Path):
    client = _start_session(tmp_path)
    client.post("/session/action/equip_perfume")

    response = client.post("/session/action/equip_perfume")

    assert response.status_code == 409
    assert "実行できません：現在は選べないコマンドです" in response.text
    assert "2ターン目" in _section(response.text, "session-status")


def test_判定に失敗したコマンドは実行失敗としてターンを消費する(tmp_path: Path):
    client = _start_session(tmp_path)

    response = client.post("/session/action/kiss")

    assert response.status_code == 200
    assert _log(response.text)[-1] == (
        "1",
        "キス 失敗",
        "「……まだ、そういう気分じゃないの」",
    )
    assert "2ターン目" in _section(response.text, "session-status")


def _changes(html: str) -> list[list[tuple[str, str]]]:
    """ログの各項目の増減を（色分けのクラス, 表示）の一覧で返す。"""
    entries = re.findall(
        r'<div class="entry[^"]*"[^>]*>(.*?)</div>', _section(html, "log"), re.DOTALL
    )
    return [
        re.findall(r'<span class="change ?(up|down|)">(.*?)</span>', entry)
        for entry in entries
    ]


def test_ログに自動実行と選択行動ごとの増減を符号と色分けで残す(tmp_path: Path):
    client = _start_session(tmp_path)
    client.post("/session/action/equip_perfume")
    client.post("/session/action/talk")
    client.post("/session/action/talk")

    page = client.post("/session/action/kiss").text

    assert _changes(page) == [
        [("", "装着 香水")],
        [("down", "体力 -1"), ("up", "ムード +10")],
        [("down", "体力 -5"), ("up", "ムード +40"), ("up", "好感度 +5")],
        [("down", "体力 -1"), ("up", "ムード +10")],
        [("down", "体力 -5"), ("up", "ムード +20"), ("up", "好感度 +5")],
        [("down", "体力 -1")],
        [
            ("down", "体力 -10"),
            ("up", "好感度 +10"),
            ("up", "潤滑 +0.0375"),
            ("up", "M快感 +0.075"),
            ("up", "M経験 +7.5"),
        ],
    ]


def _debug(html: str) -> list[list[str]]:
    """ログの各項目に含めるデバッグ表示の行を返す。"""
    blocks = re.findall(
        r'<ul class="debug">(.*?)</ul>', _section(html, "log"), re.DOTALL
    )
    return [re.findall(r"<li>(.*?)</li>", block) for block in blocks]


def test_ログの各項目に判定条件と補正と計算過程をデバッグ表示として含める(
    tmp_path: Path,
):
    client = _start_session(tmp_path)
    client.post("/session/action/equip_perfume")

    page = client.post("/session/action/kiss").text

    debug = _debug(page)
    assert len(debug) == 3
    assert debug[0][1] == "成功条件 常に成功  コマンド実行力・実行難度 なし"
    assert debug[1] == ["実行後のムード 30"]
    assert debug[2][1:3] == [
        "成功条件 ムード50以上かつ好感度30以上",
        "コマンド実行力 20  実行難度 50",
    ]
    assert "ムード 直接 0  間接 0" in debug[2]


def test_判定のないコマンドと自動実行のログには成否を表示しない(tmp_path: Path):
    client = _start_session(tmp_path)
    client.post("/session/action/equip_perfume")
    client.post("/session/action/talk")
    client.post("/session/action/talk")

    page = client.post("/session/action/kiss").text

    assert [command for _, command, _ in _log(page)] == [
        "香水装着",
        "【自動】香水",
        "会話",
        "【自動】香水",
        "会話",
        "【自動】香水",
        "キス 成功",
    ]


def _lines(html: str) -> list[str]:
    """最新の口上欄の口上を送る順に返す。"""
    return re.findall(r'<p class="line"[^>]*>(.*?)</p>', _section(html, "dialogue"))


def test_最新の口上欄に自動実行から選択行動まで発生順に口上を並べる(tmp_path: Path):
    client = _start_session(tmp_path)
    client.post("/session/action/equip_perfume")
    client.post("/session/action/enable_bgm")

    page = client.post("/session/action/talk").text

    assert _lines(page) == [
        "「いい香りだね」",
        "「この曲、好きだな」",
        "「ふふっ、そうなんだ」",
    ]
    assert _lines(client.get("/").text) == _lines(page)


def _log(html: str) -> list[tuple[str, str, str]]:
    """ログの（ターン, コマンド, 口上）を記録順に返す。"""
    log = _section(html, "log")
    entries = []
    for turn, body in re.findall(
        r'<li class="turn"[^>]*>\s*<h3>(\d+)ターン目</h3>(.*?)(?=<li class="turn"|</ol>)',
        log,
        re.DOTALL,
    ):
        entries += [
            (turn, command, said)
            for command, said in re.findall(
                r'<p class="command">(.*?)</p>\s*<p class="said">(.*?)</p>', body
            )
        ]
    return entries


def test_ログにセッション開始からの全ターンを残し新しいセッションでは空になる(
    tmp_path: Path,
):
    client = TestClient(create_app(tmp_path, SAMPLE), headers=HTMX)
    client.post("/new")
    client.post("/accept/akari1")
    client.post("/save/1")
    client.post("/session/start")
    client.post("/session/action/equip_perfume")

    page = client.post("/session/action/talk").text

    assert _log(page) == [
        ("1", "香水装着", "「香水をつけたよ」"),
        ("2", "【自動】香水", "「いい香りだね」"),
        ("2", "会話", "「ふふっ、そうなんだ」"),
    ]
    assert _log(client.get("/").text) == _log(page)
    client.post("/session/finish")
    client.post("/load/1")
    assert _log(client.post("/session/start", follow_redirects=True).text) == []


def test_行動せずに終了すると成果を表示し拠点で実施済みになる(tmp_path: Path):
    client = _start_session(tmp_path)

    response = client.post("/session/finish")

    assert response.status_code == 200
    result = _section(response.text, "session-result")
    assert "変更なし" in result
    assert 'href="/"' in result
    home = TestClient(create_app(tmp_path, SAMPLE)).get("/").text
    assert "本日のセッション 実施済み" in home
    assert "セッション開始" not in home


def test_終了すると変化した成果を表示する(tmp_path: Path):
    client = _start_session(tmp_path)
    client.post("/session/action/talk")

    finished = client.post("/session/finish").text
    result = _section(finished, "session-result")

    rows = [
        [_text(cell) for cell in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", row)]
        for row in re.findall(r"<tr>(.*?)</tr>", result, re.DOTALL)
    ]
    assert rows == [
        ["項目", "開始時", "増減", "確定後"],
        ["好感度", "30", "+5", "35"],
    ]
    # 増減は符号と色で示す
    assert '<td class="change up">+5</td>' in result
    assert _gauges(finished, "session-result") == {
        "体力": ({"min": "0", "max": "100", "value": "95"}, "95/100"),
    }


def test_ターン終了時に体力が負なら成果を確定し体力1で強制終了する(tmp_path: Path):
    saved = game.new_game(sample(), tmp_path)
    saved.update_person(saved.people["akari"].character, 3)
    saved.autosave()
    client = TestClient(create_app(tmp_path, SAMPLE))
    client.post("/accept/akari1")
    client.post("/session/start")

    response = client.post("/session/action/talk")

    assert response.status_code == 200
    result = _section(response.text, "session-result")
    assert "体力が尽きたためセッションを終了しました" in result
    assert "好感度 30 +5 35" in _text(result)
    assert "体力 1/100" in _text(result)
    home = client.get("/").text
    assert "本日のセッション 実施済み" in home
    assert "体力 1/100" in _text(_section(home, "contract"))


def test_終了時の自動保存に失敗するとセッションに戻り再試行できる(tmp_path: Path):
    client = _start_session(tmp_path)
    client.post("/session/action/talk")
    auto = tmp_path / "auto.json"
    auto.unlink()
    auto.mkdir()

    response = client.post("/session/finish")

    assert response.status_code == 503
    assert "自動保存に失敗しました。もう一度終了してください" in response.text
    assert "2ターン目" in _section(client.get("/").text, "session-status")

    auto.rmdir()
    retried = client.post("/session/finish")

    assert "好感度 30 +5 35" in _text(_section(retried.text, "session-result"))
    assert (
        "本日のセッション 実施済み"
        in TestClient(create_app(tmp_path, SAMPLE)).get("/").text
    )


def test_強制終了の保存に失敗すると終了だけを選べ再試行できる(tmp_path: Path):
    saved = game.new_game(sample(), tmp_path)
    saved.update_person(saved.people["akari"].character, 3)
    saved.autosave()
    client = TestClient(create_app(tmp_path, SAMPLE))
    client.post("/accept/akari1")
    client.post("/session/start")
    auto = tmp_path / "auto.json"
    auto.unlink()
    auto.mkdir()

    response = client.post("/session/action/talk")

    assert response.status_code == 503
    assert "自動保存に失敗しました。もう一度終了してください" in response.text
    assert _commands(response.text) == [("/session/finish", "31", "セッション終了")]
    assert "data-confirm" not in _section(response.text, "commands")

    auto.rmdir()
    result = _section(client.post("/session/finish").text, "session-result")
    assert "体力 1/100" in _text(result)


def test_HTMXを介さずに実行すると拠点へ転送し再読み込みでは再実行しない(
    tmp_path: Path,
):
    client = TestClient(create_app(tmp_path, SAMPLE))
    client.post("/new")
    client.post("/accept/akari1")
    client.post("/session/start")

    response = client.post("/session/action/talk", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/"
    page = client.get("/").text
    assert "2ターン目" in _section(page, "session-status")
    assert "data-play" not in page
    assert "2ターン目" in _section(client.get("/").text, "session-status")


def test_HTMXを介さずに終了すると成果を1回だけ表示し再読み込みでは拠点に戻る(
    tmp_path: Path,
):
    client = TestClient(create_app(tmp_path, SAMPLE))
    client.post("/new")
    client.post("/accept/akari1")
    client.post("/session/start")
    client.post("/session/action/talk")

    response = client.post("/session/finish", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/"
    result = client.get("/").text
    assert "好感度 30 +5 35" in _text(_section(result, "session-result"))
    reloaded = client.get("/").text
    assert 'id="session-result"' not in reloaded
    assert "本日のセッション 実施済み" in reloaded


def test_HTMXを介さずに体力が尽きると成果を1回だけ表示する(tmp_path: Path):
    saved = game.new_game(sample(), tmp_path)
    saved.update_person(saved.people["akari"].character, 3)
    saved.autosave()
    client = TestClient(create_app(tmp_path, SAMPLE))
    client.post("/accept/akari1")
    client.post("/session/start")

    response = client.post("/session/action/talk", follow_redirects=False)

    assert response.status_code == 303
    result = client.get("/").text
    assert "体力が尽きたためセッションを終了しました" in result
    assert 'id="session-result"' not in client.get("/").text


def test_セッションがなければ終了も実行も実行不可になる(tmp_path: Path):
    client = TestClient(create_app(tmp_path, SAMPLE))
    client.post("/new")

    for path in ["/session/finish", "/session/action/talk"]:
        response = client.post(path)
        assert response.status_code == 409
        assert "実行できません：進行中のセッションがありません" in response.text


def test_契約中で未実施のときだけ拠点にセッション開始を表示する(tmp_path: Path):
    client = TestClient(create_app(tmp_path, SAMPLE))
    assert "/session/start" not in client.post("/new").text

    assert 'action="/session/start"' in client.post("/accept/akari1").text


def _with_akari(tmp_path: Path, stamina: int, affection: float = 30, level: int = 0):
    """アカリの状態を変えた保存から起動し、初めての朗読を受注したクライアントを返す。"""
    saved = game.new_game(sample(), tmp_path)
    akari = saved.people["akari"].character
    levels = MappingProxyType({**akari.ability_levels, "M": level})
    saved.update_person(
        replace(akari, affection=affection, ability_levels=levels), stamina
    )
    saved.autosave()
    client = TestClient(create_app(tmp_path, SAMPLE))
    client.post("/accept/akari1")
    return client


def test_翌日へ進むと日付と契約中の対象者の体力回復を表示する(tmp_path: Path):
    client = _with_akari(tmp_path, 60)
    assert 'action="/next-day"' in client.get("/").text

    response = client.post("/next-day")

    assert response.status_code == 200
    result = _section(response.text, "day-result")
    assert "2日目になりました" in result
    assert "アカリ 体力 60 → 100/100" in result
    assert 'href="/"' in response.text
    home = client.get("/").text
    assert "2日目" in home
    assert "残り日数 2" in home
    assert "体力 100/100" in _text(_section(home, "contract"))


def test_翌日へは拠点へ転送して結果を1回だけ表示し再読み込みで日付を進めない(
    tmp_path: Path,
):
    client = _with_akari(tmp_path, 60)

    response = client.post("/next-day", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/"
    result = client.get("/").text
    assert "2日目になりました" in _section(result, "day-result")
    reloaded = client.get("/").text
    assert 'id="day-result"' not in reloaded
    assert "2日目" in reloaded


def test_全達成で任意精算すると目標別の報酬と後続依頼の解放を表示する(tmp_path: Path):
    client = _with_akari(tmp_path, 100, affection=40, level=1)
    contract = _section(client.get("/").text, "contract")
    assert re.search(
        r'<form method="post" action="/settle" data-confirm="[^"]+">', contract
    )

    response = client.post("/settle")

    assert response.status_code == 200
    result = _section(response.text, "settlement")
    for text in [
        "初めての朗読 全達成",
        "好感度 40以上 達成 100 G",
        "Mアビリティ Lv1以上 達成 150 G",
        "全達成ボーナス 50 G",
        "支払額 300 G",
        "所持金 300",
        "新しい依頼 二人で読む物語",
    ]:
        assert text in result
    assert 'href="/"' in response.text
    home = client.get("/").text
    assert "契約中の依頼 なし" in home
    assert "所持金 300" in home
    assert "<summary>二人で読む物語</summary>" in _section(home, "requests")


@pytest.mark.parametrize(
    ("affection", "level", "outcome", "goals", "payment"),
    [
        (
            40,
            0,
            "部分達成",
            ["好感度 40以上 達成 100 G", "Mアビリティ Lv1以上 未達成 0 G"],
            100,
        ),
        (
            39,
            0,
            "未達成",
            ["好感度 40以上 未達成 0 G", "Mアビリティ Lv1以上 未達成 0 G"],
            0,
        ),
    ],
)
def test_未達成の目標があれば達成分だけ支払い後続依頼は解放しない(
    tmp_path: Path, affection, level, outcome, goals, payment
):
    client = _with_akari(tmp_path, 100, affection=affection, level=level)

    result = _section(client.post("/settle").text, "settlement")

    assert f"初めての朗読 {outcome}" in result
    for text in goals:
        assert text in result
    assert "全達成ボーナス" not in result
    assert f"支払額 {payment} G" in result
    assert "新しい依頼" not in result
    assert "初めての朗読" not in _section(client.get("/").text, "requests")


def test_精算は拠点へ転送して結果を1回だけ表示し再読み込みで再精算しない(
    tmp_path: Path,
):
    client = _with_akari(tmp_path, 100, affection=40, level=1)

    response = client.post("/settle", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/"
    result = client.get("/").text
    assert "支払額 300 G" in _text(_section(result, "settlement"))
    reloaded = client.get("/").text
    assert 'id="settlement"' not in reloaded
    assert "所持金 300" in reloaded
    assert "契約中の依頼 なし" in reloaded


def test_最終日に翌日へ進むと自動精算して結果を表示する(tmp_path: Path):
    client = _with_akari(tmp_path, 0, affection=40, level=1)
    client.post("/next-day")
    client.post("/next-day")

    response = client.post("/next-day")

    assert response.status_code == 200
    assert "4日目になりました" in _section(response.text, "day-result")
    assert "アカリ 体力 100 → 100/100" in _section(response.text, "day-result")
    result = _section(response.text, "settlement")
    assert "初めての朗読 全達成" in result
    assert "支払額 300 G" in result
    assert "新しい依頼 二人で読む物語" in result
    home = client.get("/").text
    assert "契約中の依頼 なし" in home
    assert "所持金 300" in home


def test_満了で自動精算した後に再起動しても報酬と回復は重複しない(tmp_path: Path):
    client = _with_akari(tmp_path, 0, affection=40, level=1)
    for _ in range(3):
        client.post("/next-day")

    home = TestClient(create_app(tmp_path, SAMPLE)).get("/").text

    assert "4日目" in home
    assert "所持金 300" in home
    assert "契約中の依頼 なし" in home
    restarted = TestClient(create_app(tmp_path, SAMPLE))
    result = restarted.post("/next-day").text
    assert "settlement" not in result
    assert "所持金 300" in restarted.get("/").text


def test_未達成を含め候補が尽きると精算結果と拠点に試作終了を表示する(tmp_path: Path):
    saved = game.new_game(sample(), tmp_path)
    for request_id in ["akari1", "rei1"]:
        saved.accept_request(request_id)
        saved.settle()
    saved.autosave()
    client = TestClient(create_app(tmp_path, SAMPLE))
    client.post("/accept/mio1")
    assert "試作終了" not in client.get("/").text

    response = client.post("/settle")

    assert "音合わせ 未達成" in _section(response.text, "settlement")
    assert "試作終了" in _section(response.text, "prototype-end")
    home = TestClient(create_app(tmp_path, SAMPLE)).get("/").text
    assert "試作終了" in _section(home, "prototype-end")
    assert "/next-day" not in home
    assert "/accept/" not in home
    assert 'hx-post="/save/1"' in home


def test_精算と翌日へは進められない状況では理由を表示し状態を変えない(tmp_path: Path):
    client = TestClient(create_app(tmp_path, SAMPLE))
    client.post("/new")

    response = client.post("/settle")

    assert response.status_code == 409
    assert "精算できません：契約中の依頼がありません" in response.text

    client.post("/accept/akari1")
    client.post("/session/start")
    for path, message in [
        ("/settle", "精算できません：進行中のセッションがあります"),
        ("/next-day", "進められません：進行中のセッションがあります"),
    ]:
        response = client.post(path)
        assert response.status_code == 409
        assert message in response.text
    assert "1ターン目" in _section(client.get("/").text, "session-status")
    client.post("/session/finish")
    home = client.get("/").text
    assert "1日目" in home
    assert "契約中の依頼 初めての朗読" in home


@pytest.mark.parametrize(
    ("path", "message", "saved"),
    [
        ("/settle", "自動保存に失敗しました。もう一度精算してください", "所持金 300"),
        ("/next-day", "自動保存に失敗しました。もう一度翌日へ進んでください", "2日目"),
    ],
)
def test_精算と翌日への自動保存に失敗すると操作前に戻り再試行できる(
    tmp_path: Path, path, message, saved
):
    client = _with_akari(tmp_path, 60, affection=40, level=1)
    auto = tmp_path / "auto.json"
    auto.unlink()
    auto.mkdir()

    response = client.post(path)

    assert response.status_code == 503
    assert message in response.text
    home = client.get("/").text
    assert "1日目" in home
    assert "所持金 0" in home
    assert "体力 60/100" in _text(_section(home, "contract"))

    auto.rmdir()
    assert client.post(path).status_code == 200
    assert saved in TestClient(create_app(tmp_path, SAMPLE)).get("/").text
