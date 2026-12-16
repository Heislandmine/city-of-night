"""旧セーブを読み込めない場合もWeb版を起動し、新規開始できるようにする（#83）。"""

import json
import re
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from city_of_night import game
from city_of_night.web import create_app

from .content import SAMPLE, sample
from .test_editor import _form


def _old_auto(save_dir: Path) -> None:
    """今の定義にない依頼を受注中の自動枠を作る。"""
    game.new_game(sample(), save_dir).accept_request("akari1")
    path = save_dir / "auto.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["active"] = "gone1"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def test_自動枠を今の定義で復元できなくても起動しタイトルで理由を示し新規開始できる(
    tmp_path: Path,
):
    saves = tmp_path / "saves"
    _old_auto(saves)
    before = (saves / "auto.json").read_bytes()

    client = TestClient(create_app(saves, SAMPLE, draft_dir=tmp_path / "drafts"))
    page = client.get("/")

    assert page.status_code == 200
    assert "<h1>City of Night</h1>" in page.text
    assert "自動枠を読み込めませんでした：依頼 gone1 がありません" in page.text
    assert "拠点に戻る" not in page.text
    assert (saves / "auto.json").read_bytes() == before
    client.post("/new")
    home = client.get("/")
    assert "1日目" in home.text
    assert "自動枠を読み込めませんでした" not in home.text
    assert "自動枠を読み込めませんでした" not in client.get("/title").text
    assert (
        json.loads((saves / "auto.json").read_text(encoding="utf-8"))["active"] is None
    )


def test_定義そのものが不正なら旧セーブがあっても起動を止める(tmp_path: Path):
    saves = tmp_path / "saves"
    _old_auto(saves)
    content = Path(shutil.copytree(SAMPLE, tmp_path / "content"))
    (content / "dialogue" / "akari.json").write_text("{壊れている", encoding="utf-8")

    with pytest.raises(json.JSONDecodeError):
        create_app(saves, content, draft_dir=tmp_path / "drafts")


def _old_slot(save_dir: Path, slot: int) -> None:
    """今の定義にない依頼を精算済みの手動枠を作る。"""
    path = save_dir / f"slot{slot}.json"
    old = game.new_game(sample(), save_dir)
    old.save(slot)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["finished"] = {"gone2": {"achieved": [True], "payment": 100}}
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def test_手動枠を読み込めなくても進行中のゲームを保ち理由を示して操作を続けられる(
    tmp_path: Path,
):
    saves = tmp_path / "saves"
    client = TestClient(create_app(saves, SAMPLE, draft_dir=tmp_path / "drafts"))
    client.post("/new")
    client.post("/accept/akari1")
    _old_slot(saves, 3)
    auto = (saves / "auto.json").read_bytes()

    response = client.post("/load/3")

    assert response.status_code == 409
    assert "枠3をロードできません：依頼 gone2 がありません" in response.text
    assert (saves / "auto.json").read_bytes() == auto
    assert "初めての朗読" in client.get("/").text
    assert client.post("/session/start").status_code == 200


def test_ゲームがないときに手動枠を読み込めなくてもタイトルから新規開始できる(
    tmp_path: Path,
):
    saves = tmp_path / "saves"
    _old_slot(saves, 2)
    client = TestClient(create_app(saves, SAMPLE, draft_dir=tmp_path / "drafts"))

    response = client.post("/load/2")

    assert response.status_code == 409
    assert "<h1>City of Night</h1>" in response.text
    assert "枠2をロードできません：依頼 gone2 がありません" in response.text
    client.post("/new")
    assert "1日目" in client.get("/").text


def _slot_item(html: str, label: str) -> str:
    match = re.search(rf"<li>\s*<span>{label} .*?</li>", html, re.DOTALL)
    assert match, f"{label} の行がない"
    return match.group(0)


def test_壊れた保存データがあってもタイトルと拠点を開け読めない枠はロードさせず上書き保存できる(
    tmp_path: Path,
):
    saves = tmp_path / "saves"
    saves.mkdir()
    (saves / "slot4.json").write_text("{壊れている", encoding="utf-8")
    (saves / "auto.json").write_text('{"day": 1}', encoding="utf-8")
    client = TestClient(create_app(saves, SAMPLE, draft_dir=tmp_path / "drafts"))

    title = client.get("/")

    assert title.status_code == 200
    assert (
        "自動枠を読み込めませんでした：保存データの形式が正しくありません" in title.text
    )
    for label in ("自動", "枠4"):
        item = _slot_item(title.text, label)
        assert "読み込めません" in item
        assert "ロード" not in item
    client.post("/new")
    home = client.get("/")
    assert home.status_code == 200
    assert "読み込めません" in _slot_item(home.text, "枠4")
    saved = client.post("/save/4")
    assert "枠4に保存しました" in saved.text
    assert "1日目" in _slot_item(saved.text, "枠4")


def _client(tmp_path: Path, content: Path) -> TestClient:
    return TestClient(
        create_app(
            tmp_path / "saves",
            content,
            draft_dir=tmp_path / "drafts",
            choose_line=lambda candidates: candidates[0],
        )
    )


def _apply_talk(client: TestClient, line: str) -> None:
    """アカリの会話の成功の通常の台詞を書き換えて反映する。"""
    table = "/editor/dialogue/akari/talk/success"
    form = _form(client.get(table).text) | {"default-line-1": line}
    assert client.post(table, data=form | {"op": "save"}).status_code == 200
    page = client.get("/editor/apply").text
    versions = dict(re.findall(r'name="(version-[^"]+)" value="([^"]*)"', page))
    response = client.post(
        "/editor/apply", data={"table": "akari/talk/success"} | versions
    )
    assert response.status_code == 200, response.text
    assert "反映しました" in response.text


def test_進行中のゲームが新しい定義と合わなくても反映しゲームを外して新規開始させる(
    tmp_path: Path,
):
    content = Path(shutil.copytree(SAMPLE, tmp_path / "content"))
    client = _client(tmp_path, content)
    client.post("/new")
    client.post("/accept/akari1")
    # git pull などで、受注中の依頼がコンテンツから消えた
    path = content / "requests.json"
    requests = json.loads(path.read_text(encoding="utf-8"))
    del requests["akari1"]
    requests["akari2"]["prerequisite"] = None
    path.write_text(json.dumps(requests, ensure_ascii=False), encoding="utf-8")

    _apply_talk(client, "「反映した台詞」")

    title = client.get("/")
    assert "<h1>City of Night</h1>" in title.text
    assert "依頼 akari1 がありません" in title.text
    client.post("/new")
    client.post("/accept/akari2")
    client.post("/session/start")
    assert "「反映した台詞」" in client.post("/session/action/talk").text


def test_反映後も合う進行は続き新しく保存した手動枠のロードと再起動後の再開で新しい台詞を使う(
    tmp_path: Path,
):
    content = Path(shutil.copytree(SAMPLE, tmp_path / "content"))
    client = _client(tmp_path, content)
    client.post("/new")
    client.post("/accept/akari1")
    client.post("/next-day")

    _apply_talk(client, "「反映した台詞」")

    home = client.get("/").text
    assert "2日目" in home
    assert "初めての朗読" in home
    assert "枠5に保存しました" in client.post("/save/5").text
    client.post("/next-day")
    assert client.post("/load/5").status_code == 200
    assert "2日目" in client.get("/").text
    restarted = _client(tmp_path, content)
    assert "2日目" in restarted.get("/").text
    restarted.post("/session/start")
    assert "「反映した台詞」" in restarted.post("/session/action/talk").text
