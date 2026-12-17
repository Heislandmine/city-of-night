"""コマンドを編集・追加・無効化し、反映と公開に乗せる（#108）。

書き込みはサンプルの一時コピーで確かめる。
"""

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

FORM = "command-editor"
HUG = {
    "id": "hug",
    "name": "ハグ",
    "category": "basic",
    "judgement": "always",
    "effect-B": "0.02",
    "mood": "15",
    "affection": "3",
    "stamina": "-7",
    "fixed-success-1": "「あったかい」",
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


def test_新しいコマンドを下書き保存すると再起動後も開き直して続きを書ける(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    before = (content / "commands.json").read_bytes()
    client = _client(tmp_path, content)

    page = client.get("/editor/commands/new")
    assert page.status_code == 200
    assert _form(page.text, FORM)["version"] == "0"
    response = client.post(
        "/editor/commands/new",
        data=_form(page.text, FORM) | HUG | {"mood": "", "op": "save"},
    )

    assert response.status_code == 200, response.text
    assert str(response.url).endswith("/editor/commands/hug?saved=1")
    assert "下書きを保存しました" in response.text
    assert (content / "commands.json").read_bytes() == before
    restarted = _client(tmp_path, content)
    form = _form(restarted.get("/editor/commands/hug").text, FORM)
    assert form["version"] == "1"
    assert form["name"] == "ハグ"
    assert form["category"] == "basic"
    assert form["mood"] == ""
    assert form["effect-B"] == "0.02"
    assert form["stamina"] == "-7"
    assert form["fixed-success-1"] == "「あったかい」"
    assert "id" not in form
    listing = restarted.get("/editor/commands").text
    assert "ハグ（hug）" in listing
    assert "未登録" in listing


def _new(client: TestClient, **changes: str) -> dict[str, str]:
    """新しいコマンドの画面を開き、入力欄を書き換えて下書き保存する。送った値を返す。"""
    form = _form(client.get("/editor/commands/new").text, FORM) | HUG | changes
    response = client.post("/editor/commands/new", data=form | {"op": "save"})
    assert response.status_code == 200, response.text
    return form


def test_形式の違うIDや登録済みと下書きと切り替えのIDは入力を残して拒否し何も保存しない(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    _new(client)
    blank = _form(client.get("/editor/commands/new").text, FORM)

    for bad in ("Hug", "1hug", "talk", "hug", "equip_perfume", "disable_light"):
        response = client.post(
            "/editor/commands/new",
            data=blank | HUG | {"id": bad, "name": "ぎゅっ", "op": "save"},
        )
        assert response.status_code == 409, bad
        form = _form(response.text, FORM)
        assert (form["id"], form["name"]) == (bad, "ぎゅっ")
    assert _form(client.get("/editor/commands/hug").text, FORM)["name"] == "ハグ"
    assert client.get("/editor/commands/equip_perfume").status_code == 404


def test_登録済みのコマンドを開くと今の値が並びIDとカテゴリは変えられない(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)

    kiss = _form(client.get("/editor/commands/kiss").text, FORM)
    assert kiss["name"] == "キス"
    assert kiss["judgement"] == "tiers"
    assert (kiss["tier-1-min"], kiss["tier-1-difficulty"]) == ("80", "20")
    assert (kiss["tier-3-min"], kiss["tier-3-difficulty"]) == ("30", "50")
    assert kiss["effect-M"] == "0.05"
    assert (kiss["mood"], kiss["affection"], kiss["stamina"]) == ("10", "10", "-10")
    assert kiss["fixed-success"] == kiss["fixed-failure"] == "0"
    assert "category" not in kiss and "id" not in kiss
    perfume = _form(client.get("/editor/commands/perfume").text, FORM)
    assert perfume["fixed-success-1"] == "「いい香りだね」"

    response = client.post(
        "/editor/commands/perfume",
        data=perfume | {"category": "basic", "id": "other", "op": "save"},
    )
    assert response.status_code == 200, response.text
    page = client.get("/editor/commands/perfume").text
    assert "カテゴリ：装着" in page
    assert client.get("/editor/commands/other").status_code == 404
    stale = client.post("/editor/commands/perfume", data=perfume | {"op": "save"})
    assert stale.status_code == 409
    assert "別の端末で先に保存されています" in stale.text
    assert client.get("/editor/commands/nothing").status_code == 404
    assert client.post("/editor/commands/nothing", data=perfume).status_code == 404
    outside = client.post(
        "/editor/commands/perfume",
        data=perfume | {"op": "save"},
        headers={"Origin": "https://example.com"},
    )
    assert outside.status_code == 403


def test_段階と固定文の候補を追加削除並べ替えし何も保存しない(tmp_path: Path):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    blank = _form(client.get("/editor/commands/new").text, FORM)

    def post(form: dict[str, str], op: str) -> dict[str, str]:
        response = client.post("/editor/commands/new", data=form | {"op": op})
        assert response.status_code == 200
        return _form(response.text, FORM)

    form = post(blank | HUG | {"judgement": "tiers"}, "add-tier")
    form = post(form | {"tier-1-min": "30", "tier-1-difficulty": "40"}, "add-tier")
    form = post(form | {"tier-2-min": "60", "tier-2-difficulty": "20"}, "tier-up:2")
    assert (form["tier-1-min"], form["tier-2-min"]) == ("60", "30")
    form = post(form, "remove-tier:1")
    assert form["tiers"] == "1"
    assert form["tier-1-difficulty"] == "40"
    form = post(form, "add-line:failure")
    assert form["fixed-failure"] == "2"
    form = post(form | {"fixed-failure-1": "「だめ」"}, "remove-line:failure:2")
    assert form["fixed-failure"] == "1"
    assert form["fixed-failure-1"] == "「だめ」"
    assert form["id"] == "hug"
    assert client.get("/editor/commands/hug").status_code == 404


def _problems(html: str, field: str) -> list[str]:
    """入力欄の直後に出す、その項目の未完成の理由。"""
    found = re.search(rf'<ul class="problems" id="problems-{field}">(.*?)</ul>', html)
    return re.findall(r"<li>(.*?)</li>", found.group(1)) if found else []


def test_未完成の項目を入力欄ごとに理由とともに示す(tmp_path: Path):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    blank = _form(client.get("/editor/commands/new").text, FORM)
    form = blank | {
        "id": "pat",
        "name": "",
        "judgement": "tiers",
        "tiers": "1",
        "tier-1-min": "abc",
        "tier-1-difficulty": "",
        "effect-B": "-0.1",
        "effect-C": "x",
        "mood": "高い",
        "affection": "",
        "stamina": "1.5",
        "fixed-success": "2",
        "fixed-success-1": "「よし」",
        "fixed-success-2": " ",
        "fixed-failure": "1",
        "fixed-failure-1": "",
    }

    page = client.post("/editor/commands/new", data=form | {"op": "save"})
    page = client.get("/editor/commands/pat").text

    assert "未完成の項目" in page
    assert _problems(page, "name") == ["名前を入力してください"]
    assert _problems(page, "category") == ["カテゴリを選んでください"]
    assert _problems(page, "tier-1") == [
        "好感度の下限が数値ではありません",
        "実行難度が数値ではありません",
    ]
    assert _problems(page, "effect-B") == ["効果量は0以上にしてください"]
    assert _problems(page, "effect-C") == ["効果量が数値ではありません"]
    assert _problems(page, "mood") == ["ムードの直接効果が数値ではありません"]
    assert _problems(page, "affection") == ["好感度の直接効果が数値ではありません"]
    assert _problems(page, "stamina") == ["体力の増減が整数ではありません"]
    assert _problems(page, "fixed-success") == ["成功の固定文 候補2が空です"]
    assert _problems(page, "fixed-failure") == ["失敗の固定文 候補1が空です"]


def test_段階が0件や固定文がなければ理由を示し揃えば理由を出さない(tmp_path: Path):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    blank = _form(client.get("/editor/commands/new").text, FORM)

    tiers = blank | HUG | {"judgement": "tiers", "fixed-failure": "0"}
    client.post("/editor/commands/new", data=tiers | {"op": "save"})
    page = client.get("/editor/commands/hug").text
    assert _problems(page, "tiers") == ["段階を1つ以上追加してください"]
    assert _problems(page, "fixed-failure") == ["失敗の固定文を1件以上入力してください"]

    complete = _form(page, FORM) | {
        "judgement": "always",
        "fixed-failure": "0",
    }
    client.post("/editor/commands/hug", data=complete | {"op": "save"})
    assert "未完成の項目" not in client.get("/editor/commands/hug").text


def test_表示名はほかのコマンドと切り替えの名前を含めて重ねられない(tmp_path: Path):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    _new(client)

    _new(client, id="cuddle", name="ハグ")
    _new(client, id="scent", name="香水", category="item")
    _new(client, id="lamp", name="照明オン", category="basic")

    assert _problems(client.get("/editor/commands/cuddle").text, "name") == [
        "表示名 ハグ がほかのコマンドと重なっています"
    ]
    assert _problems(client.get("/editor/commands/scent").text, "name") == [
        "表示名 香水 がほかのコマンドと重なっています"
    ]
    assert _problems(client.get("/editor/commands/lamp").text, "name") == [
        "表示名 照明オン がほかのコマンドと重なっています"
    ]
    assert _problems(client.get("/editor/commands/hug").text, "name") == [
        "表示名 ハグ がほかのコマンドと重なっています"
    ]


def test_登録済みで元から固定文のない成否も保存すると固定文を求める(tmp_path: Path):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    talk = _form(client.get("/editor/commands/talk").text, FORM)

    client.post("/editor/commands/talk", data=talk | {"mood": "30", "op": "save"})
    page = client.get("/editor/commands/talk").text
    assert _problems(page, "fixed-success") == ["成功の固定文を1件以上入力してください"]

    kiss = _form(client.get("/editor/commands/kiss").text, FORM)
    client.post("/editor/commands/kiss", data=kiss | {"op": "save"})
    page = client.get("/editor/commands/kiss").text
    assert _problems(page, "fixed-success") == ["成功の固定文を1件以上入力してください"]
    assert _problems(page, "fixed-failure") == ["失敗の固定文を1件以上入力してください"]


def _apply(client: TestClient, commands=(), tables=()):
    """反映画面を開き、表示された版番号のままコマンドと台詞表を選んで反映する。"""
    form = _form(client.get("/editor/apply").text, "apply-form")
    data = {k: v for k, v in form.items() if k.startswith("version-")}
    return client.post(
        "/editor/apply", data=data | {"command": list(commands), "table": list(tables)}
    )


def test_新しいコマンドを反映すると末尾に加わり再起動せずにセッションで使える(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    path = content / "commands.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["talk"]["memo"] = "手で書いた項目"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    client = _client(tmp_path, content)
    _new(client)
    assert "ハグ（新しいコマンド）" in client.get("/editor/apply").text

    response = _apply(client, commands=["hug"])

    assert response.status_code == 200, response.text
    assert "反映しました" in response.text
    written = json.loads(path.read_text(encoding="utf-8"))
    assert list(written)[-1] == "hug"
    assert written["hug"] == {
        "name": "ハグ",
        "category": "basic",
        "effects": {"B": 0.02},
        "mood": 15,
        "affection": 3,
        "stamina": -7,
        "fixed_lines": {"success": ["「あったかい」"]},
    }
    assert written["talk"]["memo"] == "手で書いた項目"
    assert path.read_text(encoding="utf-8").startswith('{\n  "talk"')
    assert client.get("/editor/commands/hug").status_code == 200
    client.post("/new")
    client.post("/accept/akari1")
    assert "ハグ" in client.post("/session/start").text
    assert "「あったかい」" in client.post("/session/action/hug").text
    links = re.findall(
        r'href="/editor/dialogue/akari/([^"]+)"',
        client.get("/editor/characters/akari").text,
    )
    assert "hug/success" in links
    assert "hug/failure" not in links


def test_反映できない下書きがあれば理由を並べて何も書かない(tmp_path: Path):
    content = _copy(tmp_path)
    path = content / "commands.json"
    client = _client(tmp_path, content)
    _new(client)
    _new(client, id="cuddle", name="ぎゅっ")
    _new(client, id="pat", name="")
    kiss = _form(client.get("/editor/commands/kiss").text, FORM)
    client.post("/editor/commands/kiss", data=kiss | {"mood": "12", "op": "save"})
    before = path.read_bytes()

    def refused(*commands: str, edit=None) -> list[str]:
        form = _form(client.get("/editor/apply").text, "apply-form")
        data = {k: v for k, v in form.items() if k.startswith("version-")}
        if edit is not None:
            edit()
        response = client.post("/editor/apply", data=data | {"command": list(commands)})
        assert response.status_code == 409, response.text
        assert path.read_bytes() == before
        return re.findall(r"<li>(.*?)</li>", response.text.split("反映できません")[1])

    assert any("名前を入力してください" in r for r in refused("pat"))
    stale = refused(
        "hug",
        edit=lambda: client.post(
            "/editor/commands/hug",
            data=_form(client.get("/editor/commands/hug").text, FORM) | {"op": "save"},
        ),
    )
    assert any("開いた後に下書きが保存されています" in r for r in stale)
    changed = json.loads(before)
    changed["kiss"]["mood"] = 11
    path.write_text(json.dumps(changed, ensure_ascii=False), encoding="utf-8")
    before = path.read_bytes()
    assert any("元のコマンドが変わっています" in r for r in refused("kiss"))
    added = json.loads(before)
    added["cuddle"] = {"name": "だっこ", "category": "basic"}
    path.write_text(json.dumps(added, ensure_ascii=False), encoding="utf-8")
    before = path.read_bytes()
    assert any("ID cuddle はすでに登録されています" in r for r in refused("cuddle"))


def test_反映後のコマンド全体が読み込みの検証に通らなければ何も書かない(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    path = content / "commands.json"
    client = _client(tmp_path, content)
    _new(client)
    _new(client, id="cuddle", name="ぎゅっ")
    client.post(
        "/editor/commands/cuddle",
        data=_form(client.get("/editor/commands/cuddle").text, FORM)
        | {"name": "ハグ", "op": "save"},
    )
    before = path.read_bytes()

    response = _apply(client, commands=["hug", "cuddle"])

    assert response.status_code == 409
    assert "反映後のコマンド：" in response.text
    assert "表示名 ハグ" in response.text
    assert path.read_bytes() == before
    for n in range(9):
        _new(client, id=f"move{n}", name=f"動き{n}")
    response = _apply(client, commands=["hug", *(f"move{n}" for n in range(9))])
    assert response.status_code == 409
    assert "基本のコマンドは10件まで" in response.text
    assert path.read_bytes() == before


def test_セッション中は反映できず書き込みに失敗すればすべて元に戻す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    content = _copy(tmp_path)
    path = content / "commands.json"
    client = _client(tmp_path, content)
    _new(client)
    before = path.read_bytes()
    client.post("/new")
    client.post("/accept/akari1")
    client.post("/session/start")

    response = _apply(client, commands=["hug"])
    assert response.status_code == 409
    assert "セッション中は反映できません" in response.text
    client.post("/session/action/talk")
    client.post("/session/finish")
    replace = os.replace

    def fail(source: str, target: str) -> None:
        if Path(target) == path:
            raise OSError("書き込めません")
        replace(source, target)

    monkeypatch.setattr(os, "replace", fail)
    failed = _apply(client, commands=["hug"])
    monkeypatch.undo()
    assert failed.status_code == 503
    assert path.read_bytes() == before
    assert client.get("/editor/commands/hug").status_code == 200
    assert "ハグ（新しいコマンド）" in client.get("/editor/apply").text


def test_登録済みのコマンドを無効にするとメニューから外れ有効に戻すとキーごと消える(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    path = content / "commands.json"
    original = json.loads(path.read_text(encoding="utf-8"))
    client = _client(tmp_path, content)
    perfume = _form(client.get("/editor/commands/perfume").text, FORM)
    client.post(
        "/editor/commands/perfume", data=perfume | {"disabled": "1", "op": "save"}
    )
    assert "コマンド：香水（無効）" in client.get("/editor/apply").text

    assert _apply(client, commands=["perfume"]).status_code == 200

    assert json.loads(path.read_text(encoding="utf-8"))["perfume"] == original[
        "perfume"
    ] | {"disabled": True}
    client.post("/new")
    client.post("/accept/akari1")
    page = client.post("/session/start").text
    assert "香水装着" not in page
    assert "アクセサリー装着" in page
    client.post("/session/action/talk")
    client.post("/session/finish")
    enabled = _form(client.get("/editor/commands/perfume").text, FORM)
    assert "disabled" in enabled
    del enabled["disabled"]
    client.post("/editor/commands/perfume", data=enabled | {"op": "save"})
    assert _apply(client, commands=["perfume"]).status_code == 200
    assert json.loads(path.read_text(encoding="utf-8")) == original


def test_会話を段階の判定に変えて固定文を足すと失敗しうるコマンドとして書く(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    path = content / "commands.json"
    client = _client(tmp_path, content)
    talk = _form(client.get("/editor/commands/talk").text, FORM) | {
        "judgement": "tiers",
        "tiers": "1",
        "tier-1-min": "0",
        "tier-1-difficulty": "10.5",
        "fixed-success": "1",
        "fixed-success-1": "「うん」",
        "fixed-failure": "1",
        "fixed-failure-1": "「今はいいや」",
    }
    client.post("/editor/commands/talk", data=talk | {"op": "save"})

    assert _apply(client, commands=["talk"]).status_code == 200

    assert json.loads(path.read_text(encoding="utf-8"))["talk"] == {
        "name": "会話",
        "category": "basic",
        "tiers": [{"min_affection": 0, "difficulty": 10.5}],
        "mood": 40,
        "affection": 5,
        "stamina": -5,
        "fixed_lines": {"success": ["「うん」"], "failure": ["「今はいいや」"]},
    }
    links = re.findall(
        r'href="/editor/dialogue/akari/([^"]+)"',
        client.get("/editor/characters/akari").text,
    )
    assert "talk/failure" in links


def test_反映したコマンドは反映済みに並び公開でcommands_jsonだけがコミットされる(
    tmp_path: Path,
):
    from .test_publish import (
        _applied_section,
        _branch,
        _changed,
        _git,
        _publish,
        _remote,
        _repo,
    )

    content = _repo(tmp_path)
    remote = _remote(tmp_path, content.parent)
    client = _client(tmp_path, content)
    _new(client)
    assert _apply(client, commands=["hug"]).status_code == 200
    applied = _applied_section(client.get("/editor/apply").text)
    assert "コマンド：ハグ" in applied
    assert "commands.json" in client.get("/editor/publish").text

    response = _publish(client)

    assert response.status_code == 200, response.text
    pushed = _git(remote, "rev-parse", _branch(content.parent)).strip()
    assert _changed(remote, pushed) == ["content/commands.json"]
    message = _git(remote, "log", "-1", "--format=%B", pushed)
    assert message.startswith("Webエディターから公開：コマンド：ハグ")
    applied = _applied_section(client.get("/editor/apply").text)
    assert "コマンド：ハグ" not in applied


def test_タイトルと拠点にコマンドの編集の入口があり一覧に無効と下書きありを付ける(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    for page in (client.get("/title").text, client.post("/new").text):
        assert '<a href="/editor/commands">コマンドの編集</a>' in page
        assert page.index("依頼の編集") < page.index("コマンドの編集")
    perfume = _form(client.get("/editor/commands/perfume").text, FORM)
    client.post(
        "/editor/commands/perfume", data=perfume | {"disabled": "1", "op": "save"}
    )
    _apply(client, commands=["perfume"])
    kiss = _form(client.get("/editor/commands/kiss").text, FORM)
    client.post("/editor/commands/kiss", data=kiss | {"op": "save"})

    items = re.findall(
        r'<a class="dialogue-item" href="/editor/commands/(\w+)">(.*?)</a>',
        client.get("/editor/commands").text,
    )
    marks = {
        key: re.findall(r'"draft-mark">([^<]*)', body)
        for key, body in items
        if key != "new"
    }
    assert list(marks)[:6] == ["talk", "kiss", "perfume", "accessory", "light", "bgm"]
    assert marks["perfume"] == ["無効"]
    assert marks["kiss"] == ["下書きあり"]
    assert marks["talk"] == []


def test_装着と環境のコマンドの画面には段階の判定と失敗の固定文を出さない(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)

    for key in ("perfume", "light"):
        page = client.get(f"/editor/commands/{key}").text
        assert "段階を追加" not in page
        assert "失敗の候補を追加" not in page
        form = _form(page, FORM)
        assert (form["tiers"], form["fixed-failure"]) == ("0", "0")
        response = client.post(f"/editor/commands/{key}", data=form | {"op": "save"})
        assert response.status_code == 200
    assert "段階を追加" in client.get("/editor/commands/kiss").text


def test_新しいコマンドの画面を開くとID欄にコマンドだけを数えた次の連番が入っている(
    tmp_path: Path,
):
    client = _client(tmp_path, _copy(tmp_path))
    assert _form(client.get("/editor/commands/new").text, FORM)["id"] == "command_1"

    _new(client, id="command_2")
    character = _form(client.get("/editor/characters/new").text, "character-editor")

    assert _form(client.get("/editor/commands/new").text, FORM)["id"] == "command_3"
    assert character["id"] == "character_1"


def test_新しいコマンドの段階の操作の後もID欄は送信した値のまま(tmp_path: Path):
    client = _client(tmp_path, _copy(tmp_path))
    form = _form(client.get("/editor/commands/new").text, FORM) | HUG

    response = client.post(
        "/editor/commands/new", data=form | {"judgement": "tiers", "op": "add-tier"}
    )

    assert _form(response.text, FORM)["id"] == "hug"
