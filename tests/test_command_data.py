import json
import re
import shutil
from dataclasses import replace
from pathlib import Path

import pytest

from city_of_night import ActionRecord, Session, game
from city_of_night.command_data import CommandFormatError, required_tables
from city_of_night.commands import command_menu
from city_of_night.formatting import detail_lines, play_logged, result_rows

from .content import SAMPLE


def _copy(tmp_path: Path) -> Path:
    directory = tmp_path / "content"
    shutil.copytree(SAMPLE, directory)
    return directory


def test_コマンドの定義がなければ置き場所を示して読み込みを止める(tmp_path: Path):
    directory = _copy(tmp_path)
    (directory / "commands.json").unlink()

    with pytest.raises(CommandFormatError) as error:
        game.load_definitions(directory)

    assert "コマンドの定義がありません" in str(error.value)
    assert str(directory / "commands.json") in str(error.value)


@pytest.mark.parametrize("mode", [["--cli"], ["--web"], []])
def test_コマンドの定義がなければどの起動方法でも案内を表示して止まる(
    tmp_path: Path, capsys, monkeypatch, mode
):
    import uvicorn

    from city_of_night.__main__ import main
    from city_of_night.tui import CityOfNight

    monkeypatch.setattr(uvicorn, "run", lambda *args, **kwargs: None)
    monkeypatch.setattr(CityOfNight, "run", lambda self: None)
    monkeypatch.chdir(tmp_path)
    directory = _copy(tmp_path)
    (directory / "commands.json").unlink()

    with pytest.raises(SystemExit) as error:
        main([*mode, "--content-dir", str(directory)])

    assert error.value.code == 2
    message = capsys.readouterr().err
    assert "コマンドの定義がありません" in message
    assert "commands.json" in message


def _with_commands(tmp_path: Path, **changes: dict | None) -> Path:
    """サンプルの一時コピーの commands.json を変える。None はそのコマンドを消す。"""
    directory = _copy(tmp_path)
    path = directory / "commands.json"
    commands = json.loads(path.read_text(encoding="utf-8"))
    for key, value in changes.items():
        if value is None:
            commands.pop(key)
        else:
            commands[key] = value
    path.write_text(json.dumps(commands, ensure_ascii=False), encoding="utf-8")
    return directory


def _session(directory: Path) -> Session:
    g = game.new_game(game.load_definitions(directory))
    g.accept_request("akari1")
    return g.start_session()


_HUG = {
    "name": "ハグ",
    "category": "basic",
    "mood": 15,
    "affection": 3,
    "stamina": -7,
    "fixed_lines": {"success": ["「あったかい」"]},
}


def test_追加した基本コマンドはキスの次の番号で選べ直接効果と体力を反映する(
    tmp_path: Path,
):
    session = _session(_with_commands(tmp_path, hug=_HUG))

    basic = command_menu(session)[0]
    assert [(item.number, item.name, item.action_id) for item in basic.items] == [
        (1, "会話", "talk"),
        (2, "キス", "kiss"),
        (3, "ハグ", "hug"),
    ]
    response = session.play_turn("ハグ")

    assert response.action == ActionRecord("ハグ", "hug", True)
    assert response.line == "「あったかい」"
    assert session.mood == 35
    assert session.results.affection_change == 3
    assert session.stamina == 93


_TOUCH = {
    "name": "なでる",
    "category": "basic",
    "tiers": [
        {"min_affection": 60, "difficulty": 10},
        {"min_affection": 30, "difficulty": 20},
    ],
    "effects": {"B": 0.1},
    "fixed_lines": {"success": ["「くすぐったい」"], "failure": ["「やめて」"]},
}


def test_段階の判定で成功するとM以外の部位にも快感と獲得経験を集計する(
    tmp_path: Path,
):
    session = _session(_with_commands(tmp_path, touch=_TOUCH))

    response = session.play_turn("なでる")

    # 好感度30の段階で難度20、拒絶感は 20×1.2−20=4、補正倍率は 1+(20−50−4)/100
    assert response.action.success
    assert response.line == "「くすぐったい」"
    assert response.details.rejection == pytest.approx(4)
    assert session.pleasure["B"] == pytest.approx(0.066)
    assert session.results.gained_experience["B"] == pytest.approx(6.6)
    assert session.results.gained_experience["M"] == 0
    assert session.lubrication == pytest.approx(0.033)
    assert session.mood == pytest.approx(20 + 0.066 * 20 - 4)


def test_どの段階にも届かなければ失敗し失敗の固定文を使う(tmp_path: Path):
    touch = _TOUCH | {"tiers": [{"min_affection": 31, "difficulty": 0}]}
    session = _session(_with_commands(tmp_path, touch=touch))

    response = session.play_turn("なでる")

    assert response.action == ActionRecord("なでる", "touch", False)
    assert response.line == "「やめて」"
    assert session.mood == 20
    assert "成功条件 好感度31未満のため必ず失敗" in detail_lines(response.details)


def test_人物に台詞表があれば追加したコマンドの口上を台詞表から選ぶ(tmp_path: Path):
    directory = _with_commands(tmp_path, touch=_TOUCH)
    path = directory / "dialogue" / "akari.json"
    dialogue = json.loads(path.read_text(encoding="utf-8"))
    dialogue["touch"] = {"failure": {"default": ["「まだだめ」"]}}
    path.write_text(json.dumps(dialogue, ensure_ascii=False), encoding="utf-8")
    session = _session(directory)
    session.character = replace(session.character, affection=0)

    assert session.play_turn("なでる").line == "「まだだめ」"


_RIBBON = {
    "name": "リボン",
    "category": "item",
    "mood": 2,
    "affection": 1,
    "effects": {"C": 0.1},
    "stamina": -2,
    "fixed_lines": {"success": ["「かわいい」"]},
}


def test_追加した装着のコマンドは切り替えと自動実行に乗り成功と同じ計算で効果を反映する(
    tmp_path: Path,
):
    session = _session(_with_commands(tmp_path, ribbon=_RIBBON))

    item = command_menu(session)[1]
    assert (item.items[2].number, item.items[2].name) == (13, "リボン装着")
    toggle = session.play_turn("リボン装着")
    assert toggle.action == ActionRecord("リボン装着", "equip_ribbon", True)
    assert toggle.line == "「リボンをつけたよ」"
    assert session.stamina == 100

    response = session.play_turn("会話")

    # 自動実行：ムード20で補正倍率 1+(20−50)/100=0.7、Cの快感0.07、間接ムード+1.4
    assert [(a.name, a.command_id, a.line) for a in response.automatic] == [
        ("リボン", "ribbon", "「かわいい」")
    ]
    assert response.automatic[0].mood_after == pytest.approx(20 + 2 + 1.4)
    assert response.automatic[0].stamina_after == 98
    assert session.results.gained_experience["C"] == pytest.approx(7)
    assert session.results.affection_change == 1 + 5


def test_人物の画面に追加したコマンドの台詞表を起こりうる成否の分だけ並べる(
    tmp_path: Path,
):
    from fastapi.testclient import TestClient

    from city_of_night.web import create_app

    directory = _with_commands(tmp_path, hug=_HUG, touch=_TOUCH, ribbon=_RIBBON)
    client = TestClient(
        create_app(tmp_path / "saves", directory, draft_dir=tmp_path / "drafts")
    )

    page = client.get("/editor/characters/akari").text

    links = re.findall(
        r'href="/editor/dialogue/akari/([^"]+)"><span>([^<]*)</span>', page
    )
    assert links[:7] == [
        ("talk/success", "アカリ・会話・成功"),
        ("kiss/success", "アカリ・キス・成功"),
        ("kiss/failure", "アカリ・キス・失敗"),
        ("hug/success", "アカリ・ハグ・成功"),
        ("touch/success", "アカリ・なでる・成功"),
        ("touch/failure", "アカリ・なでる・失敗"),
        ("equip_perfume/success", "アカリ・香水装着・成功"),
    ]
    assert ("equip_ribbon/success", "アカリ・リボン装着・成功") in links
    assert ("remove_ribbon/success", "アカリ・リボン解除・成功") in links
    assert ("ribbon/success", "アカリ・リボン・成功") in links
    assert client.get("/editor/dialogue/akari/touch/failure").status_code == 200
    assert client.get("/editor/dialogue/akari/hug/failure").status_code == 404
    assert client.get("/editor/dialogue/akari/ribbon/failure").status_code == 404


def test_必要な台詞は固定文を持たないコマンドの起こりうる成否から導く(tmp_path: Path):
    talk = json.loads((SAMPLE / "commands.json").read_text(encoding="utf-8"))["talk"]
    talk["fixed_lines"] = {"success": ["「うん」"]}
    directory = _with_commands(tmp_path, talk=talk, touch=_TOUCH | {"fixed_lines": {}})
    commands = game.load_definitions(directory).commands

    assert required_tables(commands) == (
        ("kiss", "success"),
        ("kiss", "failure"),
        ("touch", "success"),
        ("touch", "failure"),
    )


def test_無効なコマンドはメニューと切り替えから外れ後ろの番号は詰めない(
    tmp_path: Path,
):
    commands = json.loads((SAMPLE / "commands.json").read_text(encoding="utf-8"))
    directory = _with_commands(
        tmp_path,
        kiss=commands["kiss"] | {"disabled": True},
        perfume=commands["perfume"] | {"disabled": True},
        hug=_HUG,
    )
    session = _session(directory)

    menu = {
        category.title: [(item.number, item.name) for item in category.items]
        for category in command_menu(session)
    }
    assert menu["基本"] == [(1, "会話"), (3, "ハグ")]
    assert menu["装着"] == [(12, "アクセサリー装着")]
    for name in ("キス", "香水装着"):
        with pytest.raises(ValueError, match="未対応のコマンドです"):
            session.play_turn(name)


def test_終了結果に段階の判定を持つ有効なコマンドごとの必要ムードを出す(
    tmp_path: Path,
):
    commands = json.loads((SAMPLE / "commands.json").read_text(encoding="utf-8"))
    directory = _with_commands(
        tmp_path,
        touch=_TOUCH,
        pat=_TOUCH | {"name": "ぽんぽん", "disabled": True},
        kiss=commands["kiss"],
    )
    definitions = game.load_definitions(directory).commands
    before = _session(directory).character
    after = replace(before, affection=60)

    rows = [
        (row.label, row.before, row.change, row.after)
        for row in result_rows(before, after, definitions)
    ]

    assert rows == [
        ("好感度", "30", "+30", "60"),
        ("キスの必要ムード", "50", "-15", "35"),
        ("なでるの必要ムード", "20", "-10", "10"),
    ]


_BAD = [
    ("hug", _HUG | {"category": "other"}, "hug のカテゴリ"),
    ("hug", _HUG | {"name": ""}, "hug の名前"),
    ("hug", _HUG | {"mood": "high"}, "hug の mood"),
    ("hug", _HUG | {"stamina": 1.5}, "hug の stamina"),
    ("hug", _HUG | {"effects": {"X": 1}}, "hug の効果量"),
    ("hug", _HUG | {"effects": {"B": "1"}}, "hug の効果量"),
    ("hug", _HUG | {"tiers": []}, "hug の段階"),
    ("hug", _HUG | {"tiers": [{"min_affection": 30}]}, "hug の段階"),
    ("hug", _HUG | {"fixed_lines": {"failure": ["「え」"]}}, "hug の固定文"),
    ("hug", _HUG | {"fixed_lines": {"success": []}}, "hug の固定文"),
    ("hug", _HUG | {"disabled": "yes"}, "hug の disabled"),
    ("ribbon", _RIBBON | {"tiers": _TOUCH["tiers"]}, "ribbon の段階"),
    ("Hug", _HUG, "Hug のID"),
    ("equip_perfume", _HUG, "equip_perfume のID"),
    ("hug", _HUG | {"name": "会話"}, "表示名 会話"),
    ("hug", _HUG | {"name": "香水装着"}, "表示名 香水装着"),
]


@pytest.mark.parametrize(("command_id", "data", "message"), _BAD)
def test_形式の誤りはどのコマンドのどの項目かを示して読み込みを止める(
    tmp_path: Path, command_id: str, data: dict, message: str
):
    directory = _with_commands(tmp_path, **{command_id: data})

    with pytest.raises(CommandFormatError, match=message):
        game.load_definitions(directory)


def test_1つのカテゴリに11件以上あれば読み込みを止める(tmp_path: Path):
    extra = {f"hug{n}": _HUG | {"name": f"ハグ{n}"} for n in range(9)}
    directory = _with_commands(tmp_path, **extra)

    with pytest.raises(CommandFormatError, match="基本のコマンドは10件まで"):
        game.load_definitions(directory)


def test_ログとデバッグ表示にM以外の部位の快感と経験と自動実行の効果を出す(
    tmp_path: Path,
):
    session = _session(_with_commands(tmp_path, touch=_TOUCH, ribbon=_RIBBON))
    play_logged(session, "リボン装着")

    auto, action = play_logged(session, "なでる").entries

    assert [change.text for change in auto.changes] == [
        "体力 -2",
        "ムード +3.4",
        "好感度 +1",
        "潤滑 +0.035",
        "C快感 +0.07",
        "C経験 +7",
    ]
    # リボンの後のムード23.4で、拒絶感は max(0, 24−23.4)=0.6
    multiplier = 1 + (23.4 - 50 - 0.6) / 100
    texts = [change.text for change in action.changes]
    assert f"B快感 +{0.1 * multiplier:.4f}" in texts
    assert f"B経験 +{10 * multiplier:.2f}" in texts
    assert not any(text.startswith(("M快感", "C快感")) for text in texts)
    assert "基本効果量  B 0.1  C 0  V 0  A 0  M 0" in action.debug
    assert any("Bアビリティ 1" in line for line in action.debug)
