"""キャラクターを編集・追加し、必要な台詞と一緒に反映する（#80）。"""

import json
import os
import re
import shutil
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from city_of_night.character_editor import (
    CharacterText,
    character_problems,
    id_problems,
    suggest_id,
)
from city_of_night.web import create_app

from .content import SAMPLE
from .test_apply import _dialogue, _section
from .test_editor import _form, _snapshot

AKARI = "/editor/characters/akari"
FORM = "character-editor"


def _copy(tmp_path: Path) -> Path:
    return Path(shutil.copytree(SAMPLE, tmp_path / "content"))


def _client(tmp_path: Path, content: Path = SAMPLE) -> TestClient:
    return TestClient(
        create_app(
            tmp_path / "saves",
            content,
            draft_dir=tmp_path / "drafts",
            choose_line=lambda candidates: candidates[0],
        )
    )


def test_既存の人物を開くと定義を入力欄に並べ下書き保存すると開き直しても残りコンテンツは変わらない(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    before = _snapshot(content)
    client = _client(tmp_path, content)

    form = _form(client.get(AKARI).text, FORM)
    assert form == {
        "version": "0",
        "name": "アカリ",
        "age": "24",
        "job": "書店員",
        "intro": "休日は朗読会に通う。",
        "affection": "30",
        "exp-B": "0",
        "exp-C": "0",
        "exp-V": "0",
        "exp-A": "0",
        "exp-M": "0",
        "max_stamina": "100",
    }
    changed = form | {"name": "あかり", "affection": "-20", "exp-M": "12.5"}
    response = client.post(AKARI, data=changed | {"op": "save"})
    assert response.status_code == 200, response.text
    assert "下書きを保存しました" in response.text

    restarted = _client(tmp_path, content)
    assert _form(restarted.get(AKARI).text, FORM) == changed | {"version": "1"}
    assert _snapshot(content) == before


def test_PCで保存した後にスマホから古い版で保存すると拒否し入力と最新版を表示する(
    tmp_path: Path,
):
    client = _client(tmp_path)
    phone = _form(client.get(AKARI).text, FORM)
    pc = phone | {"name": "PCの名前"}
    assert client.post(AKARI, data=pc | {"op": "save"}).status_code == 200

    response = client.post(AKARI, data=phone | {"name": "スマホの名前", "op": "save"})

    assert response.status_code == 409
    assert "別の端末で先に保存されています" in response.text
    assert "PCの名前" in response.text
    form = _form(response.text, FORM)
    assert form["name"] == "スマホの名前"
    assert form["version"] == "1"
    assert _form(client.get(AKARI).text, FORM)["name"] == "PCの名前"


@pytest.mark.parametrize(
    "headers",
    [
        {"Sec-Fetch-Site": "cross-site"},
        {"Origin": "https://evil.example"},
    ],
)
def test_外部サイトからの人物の保存は拒否する(tmp_path: Path, headers):
    client = _client(tmp_path)
    form = _form(client.get(AKARI).text, FORM) | {"name": "外部から"}

    response = client.post(AKARI, data=form | {"op": "save"}, headers=headers)

    assert response.status_code == 403
    assert not (tmp_path / "drafts").exists()


def test_人物の下書きを書き込めないと保存成功と表示せず入力を残す(tmp_path: Path):
    blocked = tmp_path / "drafts"
    blocked.write_text("ディレクトリを作れないようにする", encoding="utf-8")
    client = TestClient(create_app(tmp_path, SAMPLE, draft_dir=blocked))
    form = _form(client.get(AKARI).text, FORM) | {"intro": "保存したい紹介文"}

    response = client.post(
        AKARI, data=form | {"op": "save"}, headers={"HX-Request": "true"}
    )

    assert response.status_code == 503
    assert "保存できません" in response.text
    assert "下書きを保存しました" not in response.text
    assert _form(response.text, FORM) == form


def test_版番号が読めない人物の送信は拒否する(tmp_path: Path):
    client = _client(tmp_path)
    form = _form(client.get(AKARI).text, FORM) | {"version": "x"}

    assert client.post(AKARI, data=form | {"op": "save"}).status_code == 400
    assert not (tmp_path / "drafts").exists()


def test_JavaScriptなしの人物の保存は保存済みの編集画面へ転送する(tmp_path: Path):
    client = _client(tmp_path)
    form = _form(client.get(AKARI).text, FORM)

    response = client.post(AKARI, data=form | {"op": "save"}, follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == f"{AKARI}?saved=1"


def _complete() -> CharacterText:
    return CharacterText(
        "ユイ", "0", "学生", "放課後は図書室にいる。", "-100", ("0",) * 5, "1"
    )


def test_境界の値で埋めた人物には未完成の理由がない():
    assert character_problems(_complete()) == []
    upper = replace(_complete(), affection="100", experience=("12.5",) * 5)
    assert character_problems(upper) == []


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        ({"name": " "}, "名前を入力してください"),
        ({"job": ""}, "職業を入力してください"),
        ({"intro": ""}, "紹介文を入力してください"),
        ({"age": "-1"}, "年齢は0以上の整数で入力してください"),
        ({"age": "20.5"}, "年齢は0以上の整数で入力してください"),
        ({"age": ""}, "年齢は0以上の整数で入力してください"),
        ({"affection": "100.1"}, "初期好感度は-100〜100の数値で入力してください"),
        ({"affection": "-101"}, "初期好感度は-100〜100の数値で入力してください"),
        ({"affection": "nan"}, "初期好感度は-100〜100の数値で入力してください"),
        ({"affection": "高い"}, "初期好感度は-100〜100の数値で入力してください"),
        (
            {"experience": ("0", "0", "0", "0", "-0.5")},
            "M経験は0以上の数値で入力してください",
        ),
        (
            {"experience": ("", "0", "0", "0", "0")},
            "B経験は0以上の数値で入力してください",
        ),
        (
            {"experience": ("0", "inf", "0", "0", "0")},
            "C経験は0以上の数値で入力してください",
        ),
        ({"max_stamina": "0"}, "最大体力は1以上の整数で入力してください"),
        ({"max_stamina": "50.5"}, "最大体力は1以上の整数で入力してください"),
    ],
)
def test_入力が足りないか範囲外の項目ごとに未完成の理由を返す(change, problem):
    assert character_problems(replace(_complete(), **change)) == [problem]


def _problems(html: str) -> list[str]:
    box = re.search(r'<ul class="problems">(.*?)</ul>', html, re.DOTALL)
    return re.findall(r"<li>(.*?)</li>", box.group(1)) if box else []


def test_未完成の人物は理由を表示し未完成のまま保存できる(tmp_path: Path):
    client = _client(tmp_path)
    form = _form(client.get(AKARI).text, FORM) | {"age": "", "max_stamina": "0"}

    response = client.post(
        AKARI, data=form | {"op": "save"}, headers={"HX-Request": "true"}
    )

    assert response.status_code == 200
    expected = [
        "年齢は0以上の整数で入力してください",
        "最大体力は1以上の整数で入力してください",
    ]
    assert _problems(response.text) == expected
    assert _problems(client.get(AKARI).text) == expected


def test_プレビューは未保存の入力を依頼一覧の人物の表示で見せ下書きと進行と保存枠を変えない(
    tmp_path: Path,
):
    saves, drafts = tmp_path / "saves", tmp_path / "drafts"
    client = TestClient(create_app(saves, SAMPLE, draft_dir=drafts))
    client.post("/new")
    client.post("/save/1")
    before = {"saves": _snapshot(saves), "screen": client.get("/").text}
    form = _form(client.get(AKARI).text, FORM) | {
        "name": "あかり",
        "age": "25",
        "intro": "<b>朗読</b>が好き。",
    }

    page = client.post(AKARI, data=form | {"op": "preview"})

    assert page.status_code == 200
    preview = re.search(
        r'<section class="preview"[^>]*>(.*?)</section>', page.text, re.DOTALL
    )
    assert preview is not None
    assert (
        "<p>あかり 25歳 書店員<br>&lt;b&gt;朗読&lt;/b&gt;が好き。</p>"
        in preview.group(1)
    )
    assert _form(page.text, FORM) == form
    assert {"saves": _snapshot(saves), "screen": client.get("/").text} == before
    assert not drafts.exists()


@pytest.mark.parametrize("character_id", ["yui", "a", "yui_2", "a" * 32])
def test_英小文字で始まり英小文字と数字と下線で32文字までのIDを受け付ける(character_id):
    assert id_problems(character_id, {"akari"}) == []


@pytest.mark.parametrize(
    ("character_id", "problem"),
    [
        ("", "IDを入力してください"),
        ("Yui", "IDは英小文字で始め、英小文字・数字・_の32文字以内にしてください"),
        ("2yui", "IDは英小文字で始め、英小文字・数字・_の32文字以内にしてください"),
        ("yui-2", "IDは英小文字で始め、英小文字・数字・_の32文字以内にしてください"),
        ("ゆい", "IDは英小文字で始め、英小文字・数字・_の32文字以内にしてください"),
        ("../x", "IDは英小文字で始め、英小文字・数字・_の32文字以内にしてください"),
        ("a" * 33, "IDは英小文字で始め、英小文字・数字・_の32文字以内にしてください"),
        ("yui\n", "IDは英小文字で始め、英小文字・数字・_の32文字以内にしてください"),
        ("akari", "ID akari はすでに使われています"),
    ],
)
def test_規則に合わないIDや使用中のIDを拒否する(character_id, problem):
    assert id_problems(character_id, {"akari"}) == [problem]


def test_自動採番は使われていない最小の番号のIDを返す():
    assert suggest_id({"akari"}) == "chara1"
    assert suggest_id({"chara1", "chara3"}) == "chara2"


NEW = "/editor/characters/new"


def _tables(html: str) -> dict[str, str]:
    """編集画面に並ぶ必要な台詞の台詞表へのリンクと状態。"""
    return dict(
        re.findall(
            r'<a href="(/editor/dialogue/[^"]+)">[^<]*</a>\s*<span class="table-state">([^<]*)</span>',
            html,
        )
    )


def test_自動採番したIDで新しい人物を作ると空の下書きと必要な台詞のひな形ができる(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    before = _snapshot(content)
    client = _client(tmp_path, content)
    assert _form(client.get(NEW).text, "new-character") == {"id": ""}

    suggested = client.post(NEW, data={"id": "", "op": "suggest-id"})
    assert suggested.status_code == 200
    form = _form(suggested.text, "new-character")
    assert form == {"id": "chara1"}
    created = client.post(NEW, data=form | {"op": "create"}, follow_redirects=False)

    assert created.status_code == 303
    assert created.headers["location"] == "/editor/characters/chara1"
    page = client.get("/editor/characters/chara1")
    assert page.status_code == 200
    assert _form(page.text, FORM) == {
        "version": "1",
        "name": "",
        "age": "",
        "job": "",
        "intro": "",
        "affection": "0",
        "exp-B": "0",
        "exp-C": "0",
        "exp-V": "0",
        "exp-A": "0",
        "exp-M": "0",
        "max_stamina": "100",
    }
    assert _problems(page.text) == [
        "名前を入力してください",
        "年齢は0以上の整数で入力してください",
        "職業を入力してください",
        "紹介文を入力してください",
    ]
    assert _tables(page.text) == {
        "/editor/dialogue/chara1/talk/success": "未完成",
        "/editor/dialogue/chara1/kiss/success": "未完成",
        "/editor/dialogue/chara1/kiss/failure": "未完成",
    }
    assert _snapshot(content) == before


@pytest.mark.parametrize("character_id", ["akari", "Bad-ID"])
def test_使用中や規則に合わないIDでは人物を作らず理由と入力を残す(
    tmp_path: Path, character_id
):
    client = _client(tmp_path)

    response = client.post(NEW, data={"id": character_id, "op": "create"})

    assert response.status_code == 409
    assert _form(response.text, "new-character") == {"id": character_id}
    assert "ID" in "".join(_problems(response.text))
    assert not (tmp_path / "drafts").exists()


def test_下書きにある人物と同じIDでは作らない(tmp_path: Path):
    client = _client(tmp_path)
    client.post(NEW, data={"id": "yui", "op": "create"})

    response = client.post(NEW, data={"id": "yui", "op": "create"})

    assert response.status_code == 409
    assert _problems(response.text) == ["ID yui はすでに使われています"]
    assert client.post(NEW, data={"op": "suggest-id"}).status_code == 200


def test_外部サイトからは人物を作らない(tmp_path: Path):
    client = _client(tmp_path)

    response = client.post(
        NEW,
        data={"id": "yui", "op": "create"},
        headers={"Origin": "https://evil.example"},
    )

    assert response.status_code == 403
    assert not (tmp_path / "drafts").exists()


def test_新しい人物の台詞のひな形を台詞表の編集画面で書くと人物の画面で完成と表示する(
    tmp_path: Path,
):
    client = _client(tmp_path)
    client.post(NEW, data={"id": "yui", "op": "create"})
    client.post(
        "/editor/characters/yui",
        data=_form(client.get("/editor/characters/yui").text, FORM)
        | {"name": "ユイ", "op": "save"},
    )
    table = "/editor/dialogue/yui/kiss/failure"

    page = client.get(table)
    assert page.status_code == 200
    assert "ユイ・キス・失敗" in page.text
    form = _form(page.text)
    assert form == {
        "version": "1",
        "rules": "0",
        "default-lines": "1",
        "default-line-1": "",
    }
    response = client.post(
        table, data=form | {"default-line-1": "「まだだめ」", "op": "save"}
    )

    assert response.status_code == 200, response.text
    assert _tables(client.get("/editor/characters/yui").text)[table] == "完成"
    assert client.get("/editor/dialogue/yui/talk/failure").status_code == 404


def _characters(html: str) -> list[str]:
    """キャラクターの一覧の各行の表示（リンク先と文言）。"""
    return [
        f"{href} {re.sub(r'<[^>]+>', ' ', body).split()}"
        for href, body in re.findall(
            r'<a class="dialogue-item" href="([^"]+)">(.*?)</a>', html, re.DOTALL
        )
    ]


def test_タイトルと拠点からキャラクターの一覧に入り登録済みと新しい人物を下書きの状態とともに並べる(
    tmp_path: Path,
):
    client = _client(tmp_path)
    assert 'href="/editor/characters"' in client.get("/title").text
    client.post("/new")
    assert 'href="/editor/characters"' in client.get("/").text
    client.post(NEW, data={"id": "yui", "op": "create"})
    client.post(AKARI, data=_form(client.get(AKARI).text, FORM) | {"op": "save"})

    page = client.get("/editor/characters")

    assert page.status_code == 200
    assert 'href="/editor/characters/new"' in page.text
    assert _characters(page.text) == [
        "/editor/characters/akari ['アカリ', '下書きあり']",
        "/editor/characters/mio ['ミオ']",
        "/editor/characters/rei ['レイ']",
        "/editor/characters/yui ['yui（新しい人物）', '未完成']",
    ]


def _character_file(content: Path, character: str = "akari") -> dict:
    path = content / "characters" / f"{character}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _apply(
    client: TestClient, characters: Sequence[str] = (), tables: Sequence[str] = ()
):
    """反映画面に埋め込まれた版番号のまま、指定した人物と台詞表を選んで反映する。"""
    page = client.get("/editor/apply").text
    versions = dict(
        re.findall(r'name="((?:character-)?version-[^"]+)" value="([^"]*)"', page)
    )
    return client.post(
        "/editor/apply",
        data={"character": list(characters), "table": list(tables)} | versions,
    )


def test_既存の人物の下書きを反映すると人物ファイルの定義だけが変わり新規開始で使われ下書きは消える(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    path = content / "characters" / "akari.json"
    path.write_text(
        json.dumps(_character_file(content) | {"memo": "残す"}, ensure_ascii=False),
        encoding="utf-8",
    )
    client = _client(tmp_path, content)
    form = _form(client.get(AKARI).text, FORM)
    client.post(
        AKARI,
        data=form
        | {
            "name": "あかり",
            "age": "25",
            "affection": "-20.5",
            "exp-M": "40",
            "op": "save",
        },
    )
    assert "キャラクター：アカリ" in client.get("/editor/apply").text

    response = _apply(client, characters=["akari"])

    assert response.status_code == 200, response.text
    assert "反映しました" in response.text
    assert _character_file(content) == {
        "profile": {
            "name": "あかり",
            "age": 25,
            "job": "書店員",
            "intro": "休日は朗読会に通う。",
        },
        "affection": -20.5,
        "experience": {"B": 0, "C": 0, "V": 0, "A": 0, "M": 40},
        "max_stamina": 100,
        "memo": "残す",
    }
    assert path.read_text(encoding="utf-8").endswith("}\n")
    assert _form(client.get(AKARI).text, FORM)["version"] == "0"
    assert "キャラクター：あかり" in _section(
        client.get("/editor/apply").text, "反映済み（未公開）"
    )
    client.post("/new")
    assert "あかり" in client.get("/").text


YUI_TABLES = [
    f"yui/{c}/{o}"
    for c, o in (("talk", "success"), ("kiss", "success"), ("kiss", "failure"))
]


def _create_yui(client: TestClient, **changes: str) -> None:
    """新しい人物ユイを作り、人物の入力欄を埋めて下書き保存する。"""
    client.post(NEW, data={"id": "yui", "op": "create"})
    form = _form(client.get("/editor/characters/yui").text, FORM) | {
        "name": "ユイ",
        "age": "20",
        "job": "学生",
        "intro": "放課後は図書室にいる。",
        "affection": "10",
        "exp-B": "0",
        "exp-C": "0",
        "exp-V": "0",
        "exp-A": "0",
        "exp-M": "5",
        "max_stamina": "80",
    }
    response = client.post(
        "/editor/characters/yui", data=form | changes | {"op": "save"}
    )
    assert response.status_code == 200, response.text


def _write_table(client: TestClient, path: str, line: str) -> None:
    table = f"/editor/dialogue/{path}"
    form = _form(client.get(table).text) | {"default-line-1": line}
    assert client.post(table, data=form | {"op": "save"}).status_code == 200


def test_新しい人物は必要な台詞が揃うまで選べず別の完成した台詞だけを反映できる(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    _create_yui(client)
    _write_table(client, YUI_TABLES[0], "「こんにちは」")
    _write_table(client, "mio/talk/success", "「ミオの新しい台詞」")

    page = client.get("/editor/apply").text
    assert "キャラクター：ユイ（未完成）" in page
    assert "ユイ・キス・成功：通常の台詞：候補1が空です" in page
    assert 'name="character" value="yui"' not in page
    assert 'value="yui/talk/success"' not in page
    response = _apply(client, tables=["mio/talk/success"])

    assert response.status_code == 200, response.text
    assert _dialogue(content, "mio")["talk"]["success"]["default"] == [
        "「ミオの新しい台詞」"
    ]
    assert not (content / "characters" / "yui.json").exists()
    assert not (content / "dialogue" / "yui.json").exists()
    assert "キャラクター：ユイ（未完成）" in client.get("/editor/apply").text


def test_新しい人物を選ぶと必要な台詞と一緒に反映し台詞の一覧と再起動後の定義に現れる(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    _create_yui(client)
    for path, line in zip(
        YUI_TABLES, ("「やあ」", "「えへへ」", "「だめ」"), strict=True
    ):
        _write_table(client, path, line)
    assert 'name="character" value="yui"' in client.get("/editor/apply").text

    response = _apply(client, characters=["yui"])

    assert response.status_code == 200, response.text
    assert "キャラクター：ユイ" in response.text
    assert _character_file(content, "yui") == {
        "profile": {
            "name": "ユイ",
            "age": 20,
            "job": "学生",
            "intro": "放課後は図書室にいる。",
        },
        "affection": 10,
        "experience": {"B": 0, "C": 0, "V": 0, "A": 0, "M": 5},
        "max_stamina": 80,
    }
    assert _dialogue(content, "yui") == {
        "talk": {"success": {"rules": [], "default": ["「やあ」"]}},
        "kiss": {
            "success": {"rules": [], "default": ["「えへへ」"]},
            "failure": {"rules": [], "default": ["「だめ」"]},
        },
    }
    assert "下書きはありません" in response.text
    restarted = _client(tmp_path, content)
    assert (
        "ユイ・会話・成功・通常の台詞・候補1"
        in restarted.get("/editor/dialogue?character=yui").text
    )
    assert "/editor/characters/yui ['ユイ']" in _characters(
        restarted.get("/editor/characters").text
    )


def test_新しい人物の台詞表だけを送っても反映しない(tmp_path: Path):
    content = _copy(tmp_path)
    before = _snapshot(content)
    client = _client(tmp_path, content)
    _create_yui(client)
    for path in YUI_TABLES:
        _write_table(client, path, "「台詞」")

    response = _apply(client, tables=[YUI_TABLES[0]])

    assert response.status_code == 409
    assert "ユイ・会話・成功：新しい人物と一緒に選んでください" in response.text
    assert _snapshot(content) == before


def test_新しい人物の途中のファイルを書き込めないと書いた台詞も消し下書きと元の定義を保つ(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    _create_yui(client)
    for path in YUI_TABLES:
        _write_table(client, path, "「台詞」")
    before = {"content": _snapshot(content), "drafts": _snapshot(tmp_path / "drafts")}
    page = client.get("/editor/apply").text
    replace_file = os.replace

    def fail_on_character(source, target):
        if Path(target).parent.name == "characters" and Path(target).name == "yui.json":
            raise OSError("書き込めない")
        replace_file(source, target)

    monkeypatch.setattr(os, "replace", fail_on_character)
    versions = dict(
        re.findall(r'name="((?:character-)?version-[^"]+)" value="([^"]*)"', page)
    )
    response = client.post("/editor/apply", data={"character": "yui"} | versions)
    monkeypatch.undo()

    assert response.status_code == 503
    assert "書き込めませんでした" in response.text
    after = {"content": _snapshot(content), "drafts": _snapshot(tmp_path / "drafts")}
    assert after == before
    assert client.get("/editor/characters/yui").status_code == 200
    assert _client(tmp_path, content).get("/editor/dialogue").status_code == 200


def test_下書きを書き始めた後に人物ファイルが変わると反映せず変わった定義を上書きしない(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    client.post(
        AKARI,
        data=_form(client.get(AKARI).text, FORM) | {"name": "あかり", "op": "save"},
    )
    path = content / "characters" / "akari.json"
    path.write_text(
        json.dumps(_character_file(content) | {"affection": 99}, ensure_ascii=False),
        encoding="utf-8",
    )
    before = _snapshot(content)

    response = _apply(client, characters=["akari"])

    assert response.status_code == 409
    assert "キャラクター：アカリ：元の定義が変わっています" in response.text
    assert _snapshot(content) == before


def test_反映画面を開いた後に別端末で人物の下書きが保存されると反映しない(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    before = _snapshot(content)
    client = _client(tmp_path, content)
    form = _form(client.get(AKARI).text, FORM)
    client.post(AKARI, data=form | {"name": "一度目", "op": "save"})
    page = client.get("/editor/apply").text
    client.post(AKARI, data=form | {"version": "1", "name": "二度目", "op": "save"})

    versions = dict(
        re.findall(r'name="((?:character-)?version-[^"]+)" value="([^"]*)"', page)
    )
    response = client.post("/editor/apply", data={"character": "akari"} | versions)

    assert response.status_code == 409
    assert "開いた後に下書きが保存されています" in response.text
    assert _snapshot(content) == before
    assert _form(client.get(AKARI).text, FORM)["name"] == "二度目"
