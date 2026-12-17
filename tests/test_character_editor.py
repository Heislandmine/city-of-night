"""人物を編集・追加し、台詞表と一緒に、または単独で反映する（#80、#121）。書き込みはサンプルの一時コピーで確かめる。"""

import json
import os
import re
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from city_of_night.web import create_app

from .content import SAMPLE
from .test_editor import _form

FORM = "character-editor"
HARU = {
    "id": "haru",
    "name": "ハル",
    "age": "22",
    "job": "花屋",
    "intro": "朝の市場で花を選ぶのが日課。",
    "affection": "20",
    "exp-B": "0",
    "exp-C": "0",
    "exp-V": "0",
    "exp-A": "0",
    "exp-M": "5",
    "max_stamina": "90",
}


def _copy(tmp_path: Path) -> Path:
    return Path(shutil.copytree(SAMPLE, tmp_path / "content"))


def _client(tmp_path: Path, content: Path) -> TestClient:
    return TestClient(
        create_app(
            tmp_path / "saves",
            content,
            draft_dir=tmp_path / "drafts",
            choose_line=lambda candidates: candidates[0],
        )
    )


def _new(client: TestClient, **changes: str) -> dict[str, str]:
    """新しい人物の画面を開き、入力欄を書き換えて下書き保存する。送った値を返す。"""
    form = _form(client.get("/editor/characters/new").text, FORM) | HARU | changes
    response = client.post("/editor/characters/new", data=form | {"op": "save"})
    assert response.status_code == 200, response.text
    return form


def test_新しい人物を下書き保存すると再起動後も開き直して続きを書ける(tmp_path: Path):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)

    page = client.get("/editor/characters/new")
    assert page.status_code == 200
    assert _form(page.text, FORM)["version"] == "0"
    response = client.post(
        "/editor/characters/new",
        data=_form(page.text, FORM) | HARU | {"intro": "", "op": "save"},
    )

    assert response.status_code == 200, response.text
    assert str(response.url).endswith("/editor/characters/haru?saved=1")
    assert "下書きを保存しました" in response.text
    assert not (content / "characters" / "haru.json").exists()
    restarted = _client(tmp_path, content)
    form = _form(restarted.get("/editor/characters/haru").text, FORM)
    assert form["version"] == "1"
    assert form["name"] == "ハル"
    assert form["exp-M"] == "5"
    assert form["intro"] == ""
    assert "id" not in form
    assert "ハル" in restarted.get("/editor/characters").text


def test_登録済みや下書きのIDと形式の違うIDは入力を残して拒否し何も保存しない(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    _new(client)
    blank = _form(client.get("/editor/characters/new").text, FORM)

    for character_id, reason in (
        ("akari", "ID akari はすでに使われています"),
        ("haru", "ID haru はすでに使われています"),
        ("Haru", "IDは英小文字で始め"),
        ("../x", "IDは英小文字で始め"),
        ("", "IDは英小文字で始め"),
    ):
        response = client.post(
            "/editor/characters/new",
            data=blank | HARU | {"id": character_id, "name": "別人", "op": "save"},
        )
        assert response.status_code == 409, character_id
        assert reason in response.text
        form = _form(response.text, FORM)
        assert form["id"] == character_id
        assert form["name"] == "別人"

    assert _form(client.get("/editor/characters/haru").text, FORM)["name"] == "ハル"
    page = client.get("/editor/characters/akari").text
    assert _form(page, FORM)["name"] == "アカリ"
    assert sorted(p.name for p in (tmp_path / "drafts").rglob("*.json")) == [
        "haru.json"
    ]


def test_登録済みの人物を開くと今の値が並びIDは変えられず保存しても別の人物にならない(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)

    page = client.get("/editor/characters/akari")
    form = _form(page.text, FORM)
    assert "ID：akari" in page.text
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
    response = client.post(
        "/editor/characters/akari",
        data=form | {"id": "akari2", "job": "司書", "op": "save"},
    )

    assert response.status_code == 200
    assert str(response.url).endswith("/editor/characters/akari?saved=1")
    assert _form(response.text, FORM)["job"] == "司書"
    assert client.get("/editor/characters/akari2").status_code == 404
    assert client.get("/editor/characters/nobody").status_code == 404
    assert client.post("/editor/characters/nobody", data=form).status_code == 404
    stale = client.post("/editor/characters/akari", data=form | {"op": "save"})
    assert stale.status_code == 409
    assert "別の端末で先に保存されています" in stale.text
    assert _form(stale.text, FORM)["version"] == "1"


def _problems(html: str) -> list[str]:
    box = re.search(r'<ul class="problems">(.*?)</ul>', html, re.DOTALL)
    return re.findall(r"<li>([^<]*)</li>", box.group(1)) if box else []


def test_未完成の項目を理由とともに示し範囲内の値なら理由を出さない(tmp_path: Path):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    _new(
        client,
        name=" ",
        age="二十",
        job="",
        intro="",
        affection="101",
        **{"exp-B": "-1", "exp-C": "x", "exp-V": ""},
        max_stamina="0",
    )

    assert _problems(client.get("/editor/characters/haru").text) == [
        "名前を入力してください",
        "年齢が整数ではありません",
        "職業を入力してください",
        "紹介文を入力してください",
        "初期好感度は-100以上100以下にしてください",
        "B経験は0以上にしてください",
        "C経験が数値ではありません",
        "V経験が数値ではありません",
        "最大体力は1以上にしてください",
    ]
    form = _form(client.get("/editor/characters/haru").text, FORM)
    edges = {
        "name": "ハル",
        "age": "0",
        "job": "花屋",
        "intro": "紹介",
        "affection": "-100",
        "exp-B": "0",
        "exp-C": "2.5",
        "exp-V": "0",
        "max_stamina": "1",
    }
    response = client.post("/editor/characters/haru", data=form | edges)
    assert response.status_code == 200
    assert _problems(response.text) == []
    for affection, stamina, expected in (
        ("-100.5", "1", "初期好感度は-100以上100以下にしてください"),
        ("100", "1.5", "最大体力が整数ではありません"),
        ("inf", "1", "初期好感度が数値ではありません"),
    ):
        data = form | edges | {"affection": affection, "max_stamina": stamina}
        response = client.post("/editor/characters/haru", data=data | {"op": "x"})
        assert _problems(response.text) == [expected]


def test_プレビューは未保存の入力を依頼一覧の対象者と同じ形で示し下書きも定義も変えない(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    form = _form(client.get("/editor/characters/akari").text, FORM)

    response = client.post(
        "/editor/characters/akari", data=form | {"job": "司書", "op": "preview"}
    )

    assert response.status_code == 200
    preview = re.search(
        r'<section class="preview".*?</section>', response.text, re.DOTALL
    )
    assert preview is not None
    assert "アカリ 24歳 司書<br>休日は朗読会に通う。" in preview.group(0)
    assert _form(response.text, FORM)["job"] == "司書"
    assert _form(client.get("/editor/characters/akari").text, FORM)["job"] == "書店員"
    assert not (tmp_path / "drafts").exists()
    new = _form(client.get("/editor/characters/new").text, FORM) | HARU
    response = client.post("/editor/characters/new", data=new | {"op": "preview"})
    assert "ハル 22歳 花屋" in response.text
    assert _form(response.text, FORM)["id"] == "haru"
    assert client.get("/editor/characters/haru").status_code == 404


TALK_AND_KISS = ("haru/talk/success", "haru/kiss/success", "haru/kiss/failure")


def _write_dialogue(client: TestClient, path: str, line: str) -> None:
    """未登録の人物の台詞表をひな形から書き、下書き保存する。"""
    table = f"/editor/dialogue/{path}"
    form = _form(client.get(table).text) | {"default-line-1": line}
    response = client.post(table, data=form | {"op": "save"})
    assert response.status_code == 200, response.text


def test_未登録の人物の画面でゲームが使う台詞表のひな形を案内し台詞表の下書きを書ける(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    assert client.get("/editor/dialogue/haru/talk/success").status_code == 404
    _new(client)

    page = client.get("/editor/characters/haru").text
    links = re.findall(r'href="/editor/dialogue/([^"]+)"><span>([^<]*)</span>', page)
    assert links[:4] == [
        ("haru/talk/success", "ハル・会話・成功"),
        ("haru/kiss/success", "ハル・キス・成功"),
        ("haru/kiss/failure", "ハル・キス・失敗"),
        ("haru/equip_perfume/success", "ハル・香水装着・成功"),
    ]
    assert ("haru/bgm/success", "ハル・BGM・成功") in links
    assert len(links) == 15
    template = client.get("/editor/dialogue/haru/talk/success")
    assert template.status_code == 200
    assert "ハル・会話・成功" in template.text
    form = _form(template.text)
    assert (form["rules"], form["default-lines"], form["default-line-1"]) == (
        "0",
        "1",
        "",
    )
    assert "通常の台詞：候補1が空です" in template.text
    _write_dialogue(client, "haru/talk/success", "「いらっしゃいませ」")
    page = client.get("/editor/characters/haru").text
    assert "下書きあり" in page
    assert client.get("/editor/dialogue/haru/talk/failure").status_code == 404
    assert not (content / "dialogue" / "haru.json").exists()


def _ready_haru(client: TestClient) -> None:
    """ハルと会話・キスの台詞表をすべて完成させて下書きにする。"""
    _new(client)
    for path in TALK_AND_KISS:
        _write_dialogue(client, path, f"「{path}」")


def _apply(client: TestClient, characters=(), tables=()):
    """反映画面を開き、表示された版番号のまま人物と台詞表を選んで反映する。"""
    form = _form(client.get("/editor/apply").text, "apply-form")
    data = {k: v for k, v in form.items() if k.startswith("version-")}
    return client.post(
        "/editor/apply",
        data=data | {"character": list(characters), "table": list(tables)},
    )


def test_新しい人物を台詞表と一緒に反映すると再起動せずに定義に加わり下書きが片付く(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    _ready_haru(client)

    page = client.get("/editor/apply").text
    assert 'name="character" value="haru"' in page
    response = _apply(client, ["haru"], TALK_AND_KISS)

    assert response.status_code == 200, response.text
    assert "反映しました" in response.text
    assert json.loads((content / "characters" / "haru.json").read_text("utf-8")) == {
        "profile": {
            "name": "ハル",
            "age": 22,
            "job": "花屋",
            "intro": "朝の市場で花を選ぶのが日課。",
        },
        "affection": 20,
        "experience": {"B": 0, "C": 0, "V": 0, "A": 0, "M": 5},
        "max_stamina": 90,
    }
    dialogue = json.loads((content / "dialogue" / "haru.json").read_text("utf-8"))
    assert dialogue == {
        "talk": {"success": {"rules": [], "default": ["「haru/talk/success」"]}},
        "kiss": {
            "success": {"rules": [], "default": ["「haru/kiss/success」"]},
            "failure": {"rules": [], "default": ["「haru/kiss/failure」"]},
        },
    }
    assert "未登録" not in client.get("/editor/characters").text
    assert "「haru/kiss/failure」" not in client.get("/editor/apply").text
    listed = client.get("/editor/dialogue?character=haru").text
    assert "ハル・キス・失敗・通常の台詞・候補1" in listed
    applied = re.search(
        r'<section class="applied".*?</section>', response.text, re.DOTALL
    )
    assert applied is not None
    assert "人物：ハル" in applied.group(0)
    assert "ハル・キス・失敗" in applied.group(0)
    assert 'name="character"' not in response.text
    assert 'name="table"' not in response.text
    restarted = _client(tmp_path, content)
    assert "人物：ハル" in restarted.get("/editor/apply").text
    restarted.post("/new")
    assert restarted.get("/").status_code == 200


def test_新しい人物は台詞表を選ばずに単独で反映でき空の台詞ファイルを作る(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    _new(client)

    response = _apply(client, ["haru"])

    assert response.status_code == 200, response.text
    assert "反映しました" in response.text
    profile = json.loads((content / "characters" / "haru.json").read_text("utf-8"))
    assert profile["profile"]["name"] == "ハル"
    assert (content / "dialogue" / "haru.json").read_text("utf-8") == "{}\n"
    assert "未登録" not in client.get("/editor/characters").text
    restarted = _client(tmp_path, content)
    assert "人物：ハル" in restarted.get("/editor/apply").text
    restarted.post("/new")
    assert restarted.get("/").status_code == 200


def test_新しい人物と一緒に装着の台詞表だけを反映できる(tmp_path: Path):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    _new(client)
    _write_dialogue(client, "haru/equip_perfume/success", "「いい匂い」")

    response = _apply(client, ["haru"], ["haru/equip_perfume/success"])

    assert response.status_code == 200, response.text
    dialogue = json.loads((content / "dialogue" / "haru.json").read_text("utf-8"))
    assert dialogue == {
        "equip_perfume": {"success": {"rules": [], "default": ["「いい匂い」"]}}
    }


def _snapshot(content: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(content)): p.read_bytes()
        for p in sorted(content.rglob("*"))
        if p.is_file()
    }


def test_未完成の人物は下書きに残したまま別の完成した台詞だけを反映できる(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    _new(client, intro="")
    _write_dialogue(client, "haru/talk/success", "「いらっしゃいませ」")
    _write_dialogue(client, "akari/kiss/failure", "「また今度ね」")

    page = client.get("/editor/apply").text
    assert "人物：ハル（新しい人物）（未完成）" in page
    assert "紹介文を入力してください" in page
    assert 'name="character" value="haru"' not in page
    response = _apply(client, tables=["akari/kiss/failure"])

    assert response.status_code == 200, response.text
    dialogue = json.loads((content / "dialogue" / "akari.json").read_text("utf-8"))
    assert dialogue["kiss"]["failure"]["default"] == ["「また今度ね」"]
    assert not (content / "characters" / "haru.json").exists()
    assert not (content / "dialogue" / "haru.json").exists()
    restarted = _client(tmp_path, content)
    assert _form(restarted.get("/editor/characters/haru").text, FORM)["intro"] == ""
    form = _form(restarted.get("/editor/dialogue/haru/talk/success").text)
    assert form["default-line-1"] == "「いらっしゃいませ」"


def test_未登録の人物の台詞表を人物なしや未完成で選ぶと理由を示して何も書き込まない(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    _ready_haru(client)
    _write_dialogue(client, "akari/kiss/failure", "「また今度ね」")
    before = _snapshot(content)

    response = _apply(client, [], ["haru/talk/success", "akari/kiss/failure"])
    assert response.status_code == 409
    assert (
        "ハル・会話・成功：人物が登録されていません。人物も選んでください"
        in response.text
    )
    assert _snapshot(content) == before

    _new(client, id="natsu", name="ナツ")
    for path in ("natsu/talk/success", "natsu/kiss/success"):
        _write_dialogue(client, path, "「…」")
    page = _form(client.get("/editor/dialogue/natsu/kiss/failure").text)
    client.post("/editor/dialogue/natsu/kiss/failure", data=page | {"op": "save"})
    response = _apply(
        client,
        ["natsu"],
        ["natsu/talk/success", "natsu/kiss/success", "natsu/kiss/failure"],
    )
    assert response.status_code == 409
    assert "ナツ・キス・失敗：通常の台詞：候補1が空です" in response.text
    assert _snapshot(content) == before
    assert client.get("/editor/characters/haru").status_code == 200


def test_登録済みの人物を反映すると変えた値だけが入り無関係な項目と台詞は残る(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    path = content / "characters" / "akari.json"
    original = json.loads(path.read_text("utf-8"))
    original["extra"] = [1, 2]
    path.write_text(json.dumps(original, ensure_ascii=False), encoding="utf-8")
    dialogue = (content / "dialogue" / "akari.json").read_bytes()
    client = _client(tmp_path, content)
    form = _form(client.get("/editor/characters/akari").text, FORM)
    client.post(
        "/editor/characters/akari",
        data=form | {"job": "司書", "affection": "35.5", "op": "save"},
    )

    response = _apply(client, ["akari"])

    assert response.status_code == 200, response.text
    assert "人物：アカリ" in response.text
    profile = original["profile"] | {"job": "司書"}
    assert json.loads(path.read_text("utf-8")) == original | {
        "profile": profile,
        "affection": 35.5,
    }
    assert path.read_text("utf-8").endswith("}\n")
    assert (content / "dialogue" / "akari.json").read_bytes() == dialogue
    assert _form(client.get("/editor/characters/akari").text, FORM)["version"] == "0"
    assert "司書" in _client(tmp_path, content).get("/editor/characters/akari").text


def test_下書きを書き始めた後に人物のファイルが変わると拒否し変わった内容を上書きしない(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    form = _form(client.get("/editor/characters/akari").text, FORM)
    client.post("/editor/characters/akari", data=form | {"job": "司書"})
    path = content / "characters" / "akari.json"
    changed = path.read_text("utf-8").replace("書店員", "店長")
    path.write_text(changed, encoding="utf-8")

    response = _apply(client, ["akari"])

    assert response.status_code == 409
    assert "人物：アカリ：元の人物が変わっています" in response.text
    assert path.read_text("utf-8") == changed


def test_途中で書き込めないと新しく作ったファイルを消し再起動後も元の定義と下書きが残る(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    _ready_haru(client)
    before = _snapshot(content)
    replace = os.replace

    def fail_on_character(source: str, target: str) -> None:
        if Path(target) == content / "characters" / "haru.json":
            raise OSError("書き込めません")
        replace(source, target)

    monkeypatch.setattr(os, "replace", fail_on_character)
    response = _apply(client, ["haru"], TALK_AND_KISS)
    monkeypatch.undo()

    assert response.status_code == 503
    assert "元の内容と下書きはそのままです" in response.text
    assert _snapshot(content) == before
    assert "未登録" in client.get("/editor/characters").text
    restarted = _client(tmp_path, content)
    assert 'name="character" value="haru"' in restarted.get("/editor/apply").text
    assert _apply(restarted, ["haru"], TALK_AND_KISS).status_code == 200
    assert (content / "characters" / "haru.json").exists()


ROOT = "/city-of-night"


def test_タイトルと拠点から人物の編集に入れ公開パスの接頭辞付きで保存できる(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    app = create_app(tmp_path / "saves", content, ROOT, draft_dir=tmp_path / "drafts")
    client = TestClient(app)

    assert f'href="{ROOT}/editor/characters"' in client.get(f"{ROOT}/").text
    client.post(f"{ROOT}/new")
    assert f'href="{ROOT}/editor/characters"' in client.get(f"{ROOT}/").text
    page = client.get(f"{ROOT}/editor/characters/new").text
    assert f'action="{ROOT}/editor/characters/new"' in page
    form = _form(page, FORM) | HARU
    response = client.post(f"{ROOT}/editor/characters/new", data=form)
    assert str(response.url).endswith(f"{ROOT}/editor/characters/haru?saved=1")
    page = response.text
    assert f'action="{ROOT}/editor/characters/haru"' in page
    assert f'href="{ROOT}/editor/dialogue/haru/talk/success"' in page
    assert (
        f'href="{ROOT}/editor/characters/haru"'
        in client.get(f"{ROOT}/editor/characters").text
    )


def test_外部サイトからの人物の保存は拒否し何も書き込まない(tmp_path: Path):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    cross = {"Sec-Fetch-Site": "cross-site"}
    form = _form(client.get("/editor/characters/new").text, FORM) | HARU

    assert (
        client.post("/editor/characters/new", data=form, headers=cross).status_code
        == 403
    )
    form = _form(client.get("/editor/characters/akari").text, FORM)
    response = client.post("/editor/characters/akari", data=form, headers=cross)
    assert response.status_code == 403
    assert not (tmp_path / "drafts").exists()


def test_登録済みの人物の画面にゲームが使う台詞表を作成済み下書きあり未作成の状態付きで並べる(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    _write_dialogue(client, "akari/equip_perfume/success", "「どうかな」")

    page = client.get("/editor/characters/akari").text

    links = re.findall(
        r'href="/editor/dialogue/akari/([^"]+)"><span>([^<]*)</span>'
        r'<span class="table-state">([^<]*)</span>',
        page,
    )
    assert links[:5] == [
        ("talk/success", "アカリ・会話・成功", "作成済み"),
        ("kiss/success", "アカリ・キス・成功", "作成済み"),
        ("kiss/failure", "アカリ・キス・失敗", "作成済み"),
        ("equip_perfume/success", "アカリ・香水装着・成功", "下書きあり"),
        ("remove_perfume/success", "アカリ・香水解除・成功", "未作成"),
    ]
    assert [label for _, label, _ in links[5:]] == [
        f"アカリ・{name}・成功"
        for name in (
            "アクセサリー装着",
            "アクセサリー解除",
            "照明オン",
            "照明オフ",
            "BGMオン",
            "BGMオフ",
            "香水",
            "アクセサリー",
            "照明",
            "BGM",
        )
    ]
    assert {state for _, _, state in links[5:]} == {"未作成"}


def test_新しい人物の画面を開くとID欄に次の連番が入っている(tmp_path: Path):
    client = _client(tmp_path, _copy(tmp_path))

    form = _form(client.get("/editor/characters/new").text, FORM)

    assert form["id"] == "character_1"


def test_新しい人物のIDの連番は下書きの番号の次になる(tmp_path: Path):
    client = _client(tmp_path, _copy(tmp_path))
    _new(client, id="character_7")

    form = _form(client.get("/editor/characters/new").text, FORM)

    assert form["id"] == "character_8"


def test_新しい人物のIDの連番は無効を含む登録済みも数えゼロ埋めや形式の違うIDは数えない(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    rei = json.loads((content / "characters" / "rei.json").read_text("utf-8"))
    (content / "characters" / "character_3.json").write_text(
        json.dumps(rei | {"disabled": True}, ensure_ascii=False), "utf-8"
    )
    shutil.copy(
        content / "dialogue" / "rei.json", content / "dialogue" / "character_3.json"
    )
    client = _client(tmp_path, content)
    _new(client, id="character_09")
    _new(client, id="character_x")

    form = _form(client.get("/editor/characters/new").text, FORM)

    assert form["id"] == "character_4"


def test_あらかじめ入ったIDのまま新しい人物を保存できる(tmp_path: Path):
    client = _client(tmp_path, _copy(tmp_path))
    page = client.get("/editor/characters/new").text
    filled = {name: value for name, value in HARU.items() if name != "id"}

    response = client.post(
        "/editor/characters/new", data=_form(page, FORM) | filled | {"op": "save"}
    )

    assert response.status_code == 200, response.text
    assert str(response.url).endswith("/editor/characters/character_1?saved=1")
    assert _form(client.get("/editor/characters/new").text, FORM)["id"] == "character_2"


def test_新しい人物のプレビューの後もID欄は送信した値のまま(tmp_path: Path):
    client = _client(tmp_path, _copy(tmp_path))
    form = _form(client.get("/editor/characters/new").text, FORM) | HARU

    response = client.post("/editor/characters/new", data=form | {"op": "preview"})

    assert _form(response.text, FORM)["id"] == "haru"
