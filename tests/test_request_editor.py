"""依頼を編集・追加し、受注から精算と後続依頼の解放まで確かめる（#81）。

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
from .test_character_editor import TALK_AND_KISS, _ready_haru
from .test_editor import _form

FORM = "request-editor"
FIRST = {
    "id": "haru1",
    "title": "花の市",
    "description": "朝の市場でハルと花を選ぶ。",
    "character": "akari",
    "days": "3",
    "goals": "1",
    "goal-1-stat": "affection",
    "goal-1-target": "20",
    "goal-1-reward": "100",
    "bonus": "50",
    "prerequisite": "",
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


def test_新しい依頼を下書き保存すると再起動後も開き直して続きを書ける(tmp_path: Path):
    content = _copy(tmp_path)
    before = (content / "requests.json").read_bytes()
    client = _client(tmp_path, content)

    page = client.get("/editor/requests/new")
    assert page.status_code == 200
    assert _form(page.text, FORM)["version"] == "0"
    response = client.post(
        "/editor/requests/new",
        data=_form(page.text, FORM) | FIRST | {"description": "", "op": "save"},
    )

    assert response.status_code == 200, response.text
    assert str(response.url).endswith("/editor/requests/haru1?saved=1")
    assert "下書きを保存しました" in response.text
    assert (content / "requests.json").read_bytes() == before
    restarted = _client(tmp_path, content)
    form = _form(restarted.get("/editor/requests/haru1").text, FORM)
    assert form["version"] == "1"
    assert form["title"] == "花の市"
    assert form["description"] == ""
    assert form["character"] == "akari"
    assert (form["goal-1-stat"], form["goal-1-target"], form["goal-1-reward"]) == (
        "affection",
        "20",
        "100",
    )
    assert "id" not in form
    assert "花の市" in restarted.get("/editor/requests").text


def test_目標を追加削除並べ替えしプレビューは依頼一覧と同じ形で示し何も保存しない(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    blank = _form(client.get("/editor/requests/new").text, FORM)

    added = client.post("/editor/requests/new", data=blank | FIRST | {"op": "add-goal"})
    assert added.status_code == 200
    form = _form(added.text, FORM)
    assert form["goals"] == "2"
    form |= {"goal-2-stat": "M", "goal-2-target": "0", "goal-2-reward": "150"}
    moved = _form(
        client.post("/editor/requests/new", data=form | {"op": "goal-up:2"}).text,
        FORM,
    )
    assert (moved["goal-1-stat"], moved["goal-2-stat"]) == ("M", "affection")
    removed = _form(
        client.post("/editor/requests/new", data=moved | {"op": "remove-goal:1"}).text,
        FORM,
    )
    assert removed["goals"] == "1"
    assert removed["goal-1-stat"] == "affection"
    assert removed["id"] == "haru1"

    preview = client.post("/editor/requests/new", data=moved | {"op": "preview"})
    assert preview.status_code == 200
    section = preview.text.split('aria-label="プレビュー"')[1].split("</section>")[0]
    for text in (
        "花の市",
        "朝の市場でハルと花を選ぶ。",
        "アカリ 24歳 書店員",
        "契約期間 3日",
        "Mアビリティ Lv0以上 150 G",
        "好感度 20以上 100 G",
        "全達成ボーナス 50 G",
    ):
        assert text in section, text
    assert "受注" not in section
    assert not (tmp_path / "drafts").exists()


def _problems(html: str, field: str) -> list[str]:
    """入力欄の直後に出す、その項目の未完成の理由。"""
    found = re.search(rf'<ul class="problems" id="problems-{field}">(.*?)</ul>', html)
    return re.findall(r"<li>(.*?)</li>", found.group(1)) if found else []


def _save_new(client: TestClient, **changes: str):
    form = _form(client.get("/editor/requests/new").text, FORM) | FIRST | changes
    return client.post("/editor/requests/new", data=form | {"op": "save"})


def test_未完成の項目は該当する入力欄に理由を示し範囲内の値なら理由を出さない(
    tmp_path: Path,
):
    client = _client(tmp_path, _copy(tmp_path))
    _save_new(
        client,
        title=" ",
        character="nobody",
        days="0",
        goals="3",
        **{
            "goal-1-target": "101",
            "goal-1-reward": "1.5",
            "goal-2-stat": "M",
            "goal-2-target": "-1",
            "goal-2-reward": "-1",
            "goal-3-stat": "",
            "goal-3-target": "x",
            "goal-3-reward": "0",
        },
        bonus="",
        prerequisite="akari9",
    )

    page = client.get("/editor/requests/haru1").text
    assert _problems(page, "title") == ["タイトルを入力してください"]
    assert _problems(page, "description") == []
    assert _problems(page, "character") == ["対象人物 nobody がいません"]
    assert _problems(page, "days") == ["契約期間は1以上にしてください"]
    assert _problems(page, "goal-1") == [
        "好感度の目標値は-100以上100以下にしてください",
        "報酬が整数ではありません",
    ]
    assert _problems(page, "goal-2") == [
        "アビリティの目標値は0以上にしてください",
        "報酬は0以上にしてください",
    ]
    assert _problems(page, "goal-3") == [
        "判定項目を選んでください",
        "目標値が整数ではありません",
    ]
    assert _problems(page, "bonus") == ["全達成ボーナスが整数ではありません"]
    assert _problems(page, "prerequisite") == ["前提依頼 akari9 がありません"]

    fixed = _save_new(
        client,
        id="haru2",
        goals="2",
        **{
            "goal-1-target": "-100",
            "goal-2-stat": "M",
            "goal-2-target": "0",
            "goal-2-reward": "0",
        },
        bonus="0",
        prerequisite="akari1",
    )
    assert "未完成の項目" not in fixed.text
    assert 'class="problems"' not in fixed.text
    removed = client.post(
        "/editor/requests/haru2",
        data=_form(fixed.text, FORM) | {"op": "remove-goal:1"},
    )
    removed = client.post(
        "/editor/requests/haru2",
        data=_form(removed.text, FORM) | {"op": "remove-goal:1"},
    )
    assert _problems(removed.text, "goals") == ["育成目標がありません"]


def test_前提依頼の循環は下書きをまたいで理由を示す(tmp_path: Path):
    client = _client(tmp_path, _copy(tmp_path))
    _save_new(client, prerequisite="akari1")
    _save_new(client, id="haru2", prerequisite="haru1")
    page = client.get("/editor/requests/haru1").text
    form = _form(page, FORM)
    assert 'value="haru2"' in page
    assert 'value="haru1"' not in page.split('id="request-prerequisite"')[1]

    response = client.post(
        "/editor/requests/haru1", data=form | {"prerequisite": "haru2", "op": "save"}
    )
    page = response.text
    assert _problems(page, "prerequisite") == [
        "前提依頼が循環しています（haru1 → haru2 → haru1）"
    ]
    selfish = client.post(
        "/editor/requests/haru1",
        data=_form(page, FORM) | {"prerequisite": "haru1", "op": "preview"},
    )
    assert _problems(selfish.text, "prerequisite") == [
        "前提依頼が循環しています（haru1 → haru1）"
    ]


def _apply(client: TestClient, characters=(), tables=(), requests=()):
    """反映画面を開き、表示された版番号のまま人物・台詞表・依頼を選んで反映する。"""
    form = _form(client.get("/editor/apply").text, "apply-form")
    data = {k: v for k, v in form.items() if k.startswith("version-")}
    return client.post(
        "/editor/apply",
        data=data
        | {
            "character": list(characters),
            "table": list(tables),
            "request": list(requests),
        },
    )


def test_新しい人物の依頼を反映し受注して全目標を達成し精算すると報酬が入り後続依頼が現れる(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    _ready_haru(client)
    page = client.get("/editor/requests/new").text
    assert '<option value="haru">ハル（未登録）</option>' in page
    _save_new(client, character="haru")
    _save_new(
        client,
        id="haru2",
        title="花束の配達",
        character="haru",
        prerequisite="haru1",
        **{"goal-1-target": "90", "goal-1-reward": "300"},
    )

    page = client.get("/editor/apply").text
    assert 'name="request" value="haru1"' in page
    assert "依頼：花の市（新しい依頼）" in page
    response = _apply(client, ["haru"], TALK_AND_KISS, ["haru1", "haru2"])

    assert response.status_code == 200, response.text
    assert "依頼：花束の配達" in response.text
    requests = json.loads((content / "requests.json").read_text("utf-8"))
    assert list(requests)[-2:] == ["haru1", "haru2"]
    assert requests["akari1"]["title"] == "初めての朗読"
    assert requests["haru1"] == {
        "title": "花の市",
        "description": "朝の市場でハルと花を選ぶ。",
        "character_id": "haru",
        "days": 3,
        "goals": [{"stat": "affection", "target": 20, "reward": 100}],
        "bonus": 50,
        "prerequisite": None,
    }
    assert requests["haru2"]["prerequisite"] == "haru1"
    assert "花の市" not in client.get("/editor/apply").text.split("反映済み")[0]

    client.post("/new")
    home = client.get("/").text
    assert "花の市" in home
    assert "花束の配達" not in home
    assert client.post("/accept/haru1").status_code == 200
    settled = client.post("/settle")
    assert settled.status_code == 200
    assert "150 G" in settled.text
    assert "花束の配達" in settled.text
    assert "花束の配達" in client.get("/").text
    restarted = _client(tmp_path, content)
    assert "花束の配達" in restarted.get("/").text


def _snapshot(content: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(content)): p.read_bytes()
        for p in sorted(content.rglob("*"))
        if p.is_file()
    }


def test_参照切れや前提の循環や不正な数値のある選び方は理由を示して何も書き込まない(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    _ready_haru(client)
    _save_new(client, character="haru")
    _save_new(client, id="haru2", title="花束の配達", prerequisite="haru1")
    _save_new(client, id="haru3", title="夜の市", days="0")
    _save_new(client, id="loop1", title="輪1", prerequisite="loop2")
    _save_new(client, id="loop2", title="輪2", prerequisite="loop1")
    before = _snapshot(content)

    for characters, tables, requests, reason in (
        (
            [],
            [],
            ["haru1"],
            "依頼：花の市：対象人物 haru が登録されていません。人物も選んでください",
        ),
        (
            ["haru"],
            TALK_AND_KISS,
            ["haru2"],
            "依頼：花束の配達：前提依頼 haru1 がありません",
        ),
        ([], [], ["haru3"], "依頼：夜の市：契約期間は1以上にしてください"),
        (
            [],
            [],
            ["loop1", "loop2"],
            "依頼：輪1：前提依頼が循環しています（loop1 → loop2 → loop1）",
        ),
    ):
        response = _apply(client, characters, tables, requests)
        assert response.status_code == 409, reason
        assert reason in response.text
        assert _snapshot(content) == before

    page = client.get("/editor/apply").text
    assert "依頼：夜の市（新しい依頼）（未完成）" in page
    assert 'name="request" value="haru3"' not in page
    assert "契約期間は1以上にしてください" in page


def test_下書きの後にIDが登録されたり元の依頼が変わったりすると拒否し上書きしない(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    _save_new(client)
    form = _form(client.get("/editor/requests/akari1").text, FORM)
    client.post("/editor/requests/akari1", data=form | {"days": "9", "op": "save"})
    path = content / "requests.json"
    requests = json.loads(path.read_text("utf-8"))
    requests["haru1"] = requests["akari1"] | {"title": "先に登録"}
    requests["akari1"]["title"] = "書き換えた朗読"
    changed = json.dumps(requests, ensure_ascii=False)
    path.write_text(changed, encoding="utf-8")

    response = _apply(client, requests=["haru1", "akari1"])

    assert response.status_code == 409
    assert "依頼：花の市：ID haru1 はすでに登録されています" in response.text
    assert "依頼：初めての朗読：元の依頼が変わっています" in response.text
    assert path.read_text("utf-8") == changed


def test_登録済みの依頼を反映すると変えた依頼だけが入り途中で失敗すればすべて元に戻る(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    page = client.get("/editor/requests/akari1").text
    form = _form(page, FORM)
    assert "ID：akari1" in page
    assert form["title"] == "初めての朗読"
    assert form["prerequisite"] == ""
    assert form["goals"] == "2"
    client.post(
        "/editor/requests/akari1",
        data=form | {"id": "other", "days": "7", "bonus": "80", "op": "save"},
    )
    assert client.get("/editor/requests/other").status_code == 404
    _ready_haru(client)
    path = content / "requests.json"
    original = json.loads(path.read_text("utf-8"))
    before = _snapshot(content)
    replace = os.replace

    def fail_on_requests(source: str, target: str) -> None:
        if Path(target) == path:
            raise OSError("書き込めません")
        replace(source, target)

    monkeypatch.setattr(os, "replace", fail_on_requests)
    failed = _apply(client, ["haru"], TALK_AND_KISS, ["akari1"])
    monkeypatch.undo()
    assert failed.status_code == 503
    assert _snapshot(content) == before

    response = _apply(client, requests=["akari1"])

    assert response.status_code == 200, response.text
    assert "依頼：初めての朗読" in response.text
    original["akari1"] |= {"days": 7, "bonus": 80}
    assert json.loads(path.read_text("utf-8")) == original
    assert path.read_text("utf-8").endswith("}\n")
    assert _form(client.get("/editor/requests/akari1").text, FORM)["days"] == "7"


def test_登録済みや下書きのIDと形式の違うIDと古い版からの保存は入力を残して拒否する(
    tmp_path: Path,
):
    client = _client(tmp_path, _copy(tmp_path))
    _save_new(client)

    for request_id, reason in (
        ("akari1", "ID akari1 はすでに使われています"),
        ("haru1", "ID haru1 はすでに使われています"),
        ("Haru1", "IDは英小文字で始め"),
        ("", "IDは英小文字で始め"),
    ):
        response = _save_new(client, id=request_id, title="別の依頼")
        assert response.status_code == 409, request_id
        assert reason in response.text
        assert _form(response.text, FORM)["title"] == "別の依頼"

    old = _form(client.get("/editor/requests/haru1").text, FORM)
    client.post("/editor/requests/haru1", data=old | {"title": "PCで直した"})
    stale = client.post(
        "/editor/requests/haru1", data=old | {"title": "スマホで直した"}
    )
    assert stale.status_code == 409
    assert "別の端末で先に保存されています" in stale.text
    form = _form(stale.text, FORM)
    assert (form["title"], form["version"]) == ("スマホで直した", "2")
    assert _form(client.get("/editor/requests/haru1").text, FORM)["title"] == (
        "PCで直した"
    )
    assert client.get("/editor/requests/nothing").status_code == 404


def test_タイトルと拠点から依頼の編集に入れ公開パスの接頭辞付きで保存でき外部サイトからは拒否する(
    tmp_path: Path,
):
    root = "/city-of-night"
    app = create_app(
        tmp_path / "saves", _copy(tmp_path), root, draft_dir=tmp_path / "drafts"
    )
    client = TestClient(app)

    assert f'href="{root}/editor/requests"' in client.get(f"{root}/").text
    client.post(f"{root}/new")
    assert f'href="{root}/editor/requests"' in client.get(f"{root}/").text
    assert f'href="{root}/editor/requests/new"' in (
        client.get(f"{root}/editor/requests").text
    )
    page = client.get(f"{root}/editor/requests/new").text
    assert f'action="{root}/editor/requests/new"' in page
    form = _form(page, FORM) | FIRST
    cross = {"Sec-Fetch-Site": "cross-site"}
    assert (
        client.post(f"{root}/editor/requests/new", data=form, headers=cross)
    ).status_code == 403
    assert not (tmp_path / "drafts").exists()
    response = client.post(f"{root}/editor/requests/new", data=form)
    assert str(response.url).endswith(f"{root}/editor/requests/haru1?saved=1")
    assert f'action="{root}/editor/requests/haru1"' in response.text
    edit = _form(response.text, FORM)
    assert (
        client.post(f"{root}/editor/requests/haru1", data=edit, headers=cross)
    ).status_code == 403


def test_進行中のゲームにも反映した新しい人物と依頼が加わり受注して精算できる(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    client.post("/new")
    _ready_haru(client)
    _save_new(client, character="haru")

    response = _apply(client, ["haru"], TALK_AND_KISS, ["haru1"])

    assert response.status_code == 200, response.text
    assert "花の市" in client.get("/").text
    assert client.post("/accept/haru1").status_code == 200
    assert "ハル" in client.get("/").text
    assert client.post("/session/start").status_code == 200
    assert client.post("/session/finish").status_code == 200
    settled = client.post("/settle")
    assert settled.status_code == 200
    assert "150 G" in settled.text


def test_新しい依頼の画面を開くとID欄に依頼だけを数えた次の連番が入っている(
    tmp_path: Path,
):
    client = _client(tmp_path, _copy(tmp_path))
    assert _form(client.get("/editor/requests/new").text, FORM)["id"] == "request_1"

    assert _save_new(client, id="request_2").status_code == 200
    character = _form(client.get("/editor/characters/new").text, "character-editor")

    assert _form(client.get("/editor/requests/new").text, FORM)["id"] == "request_3"
    assert character["id"] == "character_1"


def test_新しい依頼の目標の操作やプレビューの後もID欄は送信した値のまま(
    tmp_path: Path,
):
    client = _client(tmp_path, _copy(tmp_path))
    form = _form(client.get("/editor/requests/new").text, FORM) | FIRST

    for op in ("add-goal", "preview"):
        response = client.post("/editor/requests/new", data=form | {"op": op})
        assert _form(response.text, FORM)["id"] == "haru1"
