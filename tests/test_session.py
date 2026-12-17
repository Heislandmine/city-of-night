import json
import shutil
from dataclasses import replace
from types import MappingProxyType

import pytest

from city_of_night import start_session

from .content import SAMPLE

ZERO_VALUES = {"B": 0, "C": 0, "V": 0, "A": 0, "M": 0}


def test_初回はアカリの永続状態から始まる():
    character = start_session(SAMPLE).character
    assert character.name == "アカリ"
    assert character.affection == 30
    assert character.experience == ZERO_VALUES
    assert character.ability_levels == ZERO_VALUES
    assert not character.traits
    assert not character.marks


def test_セッション開始時はムード20で行動履歴が空():
    session = start_session(SAMPLE)
    assert session.mood == 20
    assert session.lubrication == 0
    assert session.pleasure == ZERO_VALUES
    assert not session.history


def test_セッション成果は永続状態と区別してゼロから始まる():
    results = start_session(SAMPLE).results
    assert results.affection_change == 0
    assert results.gained_experience == ZERO_VALUES


def test_初回のムードでも会話とキスを選択できる():
    assert start_session(SAMPLE).commands == ("会話", "キス")


def test_初回のキスは失敗し口上と履歴だけが残る():
    session = start_session(SAMPLE)
    response = session.play_turn("キス")
    assert response.line == "「……まだ、そういう気分じゃないの」"
    assert session.history == (response.action,)
    assert response.action.name == "キス"
    assert response.action.command_id == "kiss"
    assert not response.action.success
    assert session.mood == 20
    assert session.lubrication == 0
    assert session.pleasure == ZERO_VALUES
    assert session.results == start_session(SAMPLE).results


def test_会話は失敗の次でも成功し好感度は成果だけに加算する():
    session = start_session(SAMPLE)
    first = session.play_turn("キス")
    talk = session.play_turn("会話")
    assert talk.action.success
    assert talk.action.command_id == "talk"
    assert talk.line == "「ふふっ、そうなんだ」"
    assert session.history == (first.action, talk.action)
    assert session.mood == 60
    assert session.results.affection_change == 5
    assert session.character.affection == 30
    assert session.results.gained_experience == ZERO_VALUES


def test_同じ表示名でもキャラクターIDごとに別ファイルの口上を使う(
    tmp_path,
):
    content = tmp_path / "content"
    shutil.copytree(SAMPLE, content)
    shutil.copy(
        content / "characters" / "akari.json", content / "characters" / "other.json"
    )
    dialogue_dir = content / "dialogue"
    for character_id, line in (
        ("akari", "「アカリの口上」"),
        ("other", "「別の口上」"),
    ):
        (dialogue_dir / f"{character_id}.json").write_text(
            json.dumps({"talk": {"success": {"below_50": {"0": line}}}}),
            encoding="utf-8",
        )
    save_path = tmp_path / "save.json"
    save_path.write_text(
        json.dumps(
            {
                "character_id": "other",
                "name": "アカリ",
                "affection": 30,
                "experience": ZERO_VALUES,
                "ability_levels": ZERO_VALUES,
                "traits": [],
                "marks": [],
            }
        ),
        encoding="utf-8",
    )

    assert start_session(content).play_turn("会話").line == "「アカリの口上」"
    session = start_session(content, save_path)
    assert session.play_turn("会話").line == "「別の口上」"
    session.finish()
    assert start_session(content, save_path).play_turn("会話").line == "「別の口上」"


def test_会話の口上はセッション開始時の好感度50で変わる():
    below = start_session(SAMPLE)
    below.character = replace(below.character, affection=49)
    at_boundary = start_session(SAMPLE)
    at_boundary.character = replace(at_boundary.character, affection=50)

    assert below.play_turn("会話").line == "「ふふっ、そうなんだ」"
    assert below.play_turn("会話").line == "「ふふっ、そうなんだ」"
    assert (
        at_boundary.play_turn("会話").line
        == "「あなたと話すと、つい時間を忘れちゃうね」"
    )


@pytest.mark.parametrize(
    ("affection", "line"),
    [
        (49, "「ふふっ、もう少し話していたいな」"),
        (50, "「気づいたら、あなたに何でも話してるね」"),
    ],
)
def test_会話の口上は開始時の好感度が同じでもMアビリティがLv1になると変わる(
    affection, line
):
    session = start_session(SAMPLE)
    session.character = replace(session.character, affection=affection)
    before = session.play_turn("会話").line

    for level in (1, 3):
        grown = start_session(SAMPLE)
        grown.character = replace(
            grown.character,
            affection=affection,
            ability_levels=MappingProxyType(ZERO_VALUES | {"M": level}),
        )
        assert grown.play_turn("会話").line == line
    assert before != line


def test_キス会話キスで今回の快感から経験を集計する():
    session = start_session(SAMPLE)
    first = session.play_turn("キス")
    talk = session.play_turn("会話")
    kiss = session.play_turn("キス")
    assert kiss.action.success
    assert kiss.line == "「……ちょっと照れるね」"
    assert session.history == (first.action, talk.action, kiss.action)
    assert session.mood == pytest.approx(71.1)
    assert session.lubrication == pytest.approx(0.0275)
    assert session.pleasure == pytest.approx(ZERO_VALUES | {"M": 0.055})
    assert session.results.affection_change == 15
    assert session.results.gained_experience == pytest.approx(ZERO_VALUES | {"M": 5.5})
    assert session.character == start_session(SAMPLE).character


@pytest.mark.parametrize(
    ("affection", "level", "line"),
    [
        (49, 0, "「……ちょっと照れるね」"),
        (50, 0, "「……うん、うれしい」"),
        (49, 1, "「……少し、慣れてきたかも」"),
        (50, 1, "「……もう少し、そばにいて」"),
    ],
)
def test_キスに成功したときは開始時の好感度とMアビリティで口上が決まる(
    affection, level, line
):
    session = start_session(SAMPLE)
    session.character = replace(
        session.character,
        affection=affection,
        ability_levels=MappingProxyType(ZERO_VALUES | {"M": level}),
    )
    session.play_turn("会話")

    response = session.play_turn("キス")

    assert response.action.success
    assert response.line == line


@pytest.mark.parametrize(
    ("affection", "level", "line"),
    [
        (49, 0, "「……まだ、そういう気分じゃないの」"),
        (50, 0, "「……ごめんね、今は待ってほしいな」"),
        (49, 1, "「……今は、もう少しゆっくりでいい？」"),
        (50, 1, "「……今は、話していたいな」"),
    ],
)
def test_キスに失敗したときも開始時の好感度とMアビリティで口上が決まる(
    affection, level, line
):
    session = start_session(SAMPLE)
    session.character = replace(
        session.character,
        affection=affection,
        ability_levels=MappingProxyType(ZERO_VALUES | {"M": level}),
    )

    response = session.play_turn("キス")

    assert not response.action.success
    assert response.line == line


def test_会話の成果で開始時の好感度不足は補えない():
    session = start_session(SAMPLE)
    session.character = replace(session.character, affection=29)
    session.play_turn("会話")
    assert not session.play_turn("キス").action.success
    assert session.mood == 60
    assert session.results.affection_change == 5


@pytest.mark.parametrize(
    ("mood", "success", "after", "pleasure"),
    [(49, False, 49, 0), (50, True, 50.9, 0.045), (55, True, 61, 0.05)],
)
def test_キスの成功境界と拒絶感による補正(mood, success, after, pleasure):
    session = start_session(SAMPLE)
    session.mood = mood
    assert session.play_turn("キス").action.success is success
    assert session.mood == pytest.approx(after)
    assert session.pleasure["M"] == pytest.approx(pleasure)


def test_Mのアビリティは快感だけに作用し潤滑には左右されない():
    session = start_session(SAMPLE)
    session.mood = 60
    session.lubrication = 0.5
    session.character = replace(
        session.character, ability_levels=MappingProxyType(dict.fromkeys("BCVAM", 3))
    )
    session.play_turn("キス")
    assert session.pleasure["M"] == pytest.approx(0.0715)
    assert session.results.gained_experience["M"] == pytest.approx(7.15)


@pytest.mark.parametrize(
    ("gain", "level", "pleasure", "experience"),
    [
        (9, 0, 0.055, 5.5),
        (10, 1, 0.0605, 6.05),
        (50, 2, 0.066, 6.6),
        (100, 3, 0.0715, 7.15),
    ],
)
def test_累積M経験で成長した次回のキスに補正がかかる(
    tmp_path, gain, level, pleasure, experience
):
    path = tmp_path / "save.json"
    first = start_session(SAMPLE, path)
    first.play_turn("会話")
    first.results.gained_experience["M"] = 20
    first.finish()

    second = start_session(SAMPLE, path)
    second.play_turn("会話")
    second.results.gained_experience["M"] = gain
    second.finish()

    session = start_session(SAMPLE, path)
    assert session.character.experience["M"] == 20 + gain
    assert session.character.ability_levels["M"] == level
    session.play_turn("会話")
    session.play_turn("キス")
    assert session.pleasure["M"] == pytest.approx(pleasure)
    assert session.results.gained_experience["M"] == pytest.approx(experience)


def test_連続成功でムードと潤滑は上限を守り快感の超過分だけ持ち越す():
    session = start_session(SAMPLE)
    session.mood = 100
    session.lubrication = 0.99
    session.pleasure["M"] = 0.925
    session.play_turn("キス")
    assert session.mood == 100
    assert session.lubrication == 1
    assert session.pleasure["M"] == pytest.approx(0)
    session.play_turn("キス")
    assert session.pleasure["M"] == pytest.approx(0.075)
    assert session.results.gained_experience["M"] == pytest.approx(15)


def test_未知の入力はターンを消費しない():
    session = start_session(SAMPLE)
    with pytest.raises(ValueError):
        session.play_turn("不明")
    assert session == start_session(SAMPLE)


def test_終了後は永続状態だけを引き継ぐ(tmp_path):
    path = tmp_path / "save.json"
    session = start_session(SAMPLE, path)
    for command in ("キス", "会話", "キス"):
        session.play_turn(command)
    after = session.finish()
    assert after.affection == 45
    assert after.experience == pytest.approx(ZERO_VALUES | {"M": 5.5})
    restarted = start_session(SAMPLE, path)
    assert restarted.character == after
    assert restarted.history == ()
    assert restarted.mood == 20
    assert restarted.lubrication == 0
    assert restarted.pleasure == ZERO_VALUES
    assert restarted.results.affection_change == 0
    assert restarted.results.gained_experience == ZERO_VALUES


def test_確定直前に中断しても前回の永続状態だけが残る(tmp_path, monkeypatch):
    path = tmp_path / "save.json"
    first = start_session(SAMPLE, path)
    first.play_turn("会話")
    previous = first.finish()
    session = start_session(SAMPLE, path)
    session.play_turn("会話")
    session.play_turn("キス")

    def interrupt(source, destination):
        raise PermissionError("置換失敗")

    monkeypatch.setattr("os.replace", interrupt)
    with pytest.raises(PermissionError):
        session.finish()
    assert start_session(SAMPLE, path).character == previous


@pytest.mark.parametrize(
    ("before", "change", "after"), [(99, 5, 100), (-99, -5, -100), (2, -5, -3)]
)
def test_好感度は負の値を許し上下限を守る(before, change, after):
    session = start_session(SAMPLE)
    session.character = replace(session.character, affection=before)
    session.play_turn("会話")
    session.results.affection_change = change
    assert session.finish().affection == after


def test_応答前には終了できず失敗の応答後には終了できる():
    session = start_session(SAMPLE)
    with pytest.raises(ValueError):
        session.finish()
    session.play_turn("キス")
    assert session.finish() == session.character


def test_終了済みのセッションでは続行も再確定もできない():
    session = start_session(SAMPLE)
    session.play_turn("会話")
    session.finish()
    with pytest.raises(ValueError):
        session.play_turn("会話")
    with pytest.raises(ValueError):
        session.finish()


def test_香水は装着の次ターンから発動し取り外したターンまで有効():
    session = start_session(SAMPLE)
    equip = session.play_turn("香水装着")
    assert equip.automatic == ()
    assert session.mood == 20
    remove = session.play_turn("香水解除")
    assert [auto.command_id for auto in remove.automatic] == ["perfume"]
    assert session.mood == 30
    assert session.history == (equip.action, remove.action)
    assert not session.play_turn("会話").automatic


def test_同順位では再装着を末尾にした装着順のあとに環境をID順で処理する(tmp_path):
    path = tmp_path / "save.json"
    session = start_session(SAMPLE, path)
    for command in ("照明オン", "BGMオン", "香水装着", "アクセサリー装着"):
        session.play_turn(command)
    remove = session.play_turn("香水解除")
    assert [a.command_id for a in remove.automatic] == [
        "perfume",
        "accessory",
        "bgm",
        "light",
    ]
    assert session.mood == 80
    session.play_turn("香水装着")
    assert session.equipped == ("アクセサリー", "香水")
    off = session.play_turn("照明オフ")
    assert [a.command_id for a in off.automatic] == [
        "accessory",
        "perfume",
        "bgm",
        "light",
    ]
    assert [a.command_id for a in session.play_turn("BGMオフ").automatic] == [
        "accessory",
        "perfume",
        "bgm",
    ]
    session.play_turn("照明オン")
    session.finish()
    assert not start_session(SAMPLE, path).play_turn("会話").automatic


def test_優先度は装着順や環境のID順より優先する():
    session = start_session(SAMPLE)
    for command in ("香水装着", "アクセサリー装着", "BGMオン", "照明オン"):
        session.play_turn(command)
    session.priorities.update(light=10, accessory=5, perfume=-1)
    response = session.play_turn("会話")
    assert [a.command_id for a in response.automatic] == [
        "light",
        "accessory",
        "bgm",
        "perfume",
    ]


def test_キスの成否と実行力は選択時に固定し効果だけ香水の後で算出する():
    session = start_session(SAMPLE)
    equip = session.play_turn("香水装着")
    session.mood = 40
    failed = session.play_turn("キス")
    assert not failed.action.success
    assert failed.details.power == 40
    assert session.mood == 50
    assert session.results.gained_experience == ZERO_VALUES
    passed = session.play_turn("キス")
    assert passed.action.success
    assert passed.details.power == 50
    assert passed.details.rejection == 0
    assert session.mood == pytest.approx(71.1)
    assert session.results.gained_experience["M"] == pytest.approx(5.5)
    assert session.history == (equip.action, failed.action, passed.action)


def test_各自動応答は直前のムードを引き継いで上限を適用する():
    session = start_session(SAMPLE)
    session.play_turn("香水装着")
    session.play_turn("BGMオン")
    session.mood = 88
    response = session.play_turn("会話")
    assert [(a.name, a.mood_after) for a in response.automatic] == [
        ("香水", 98),
        ("BGM", 100),
    ]


def test_会話で好感度50に達すると次回からムード35でキスできる(tmp_path):
    path = tmp_path / "save.json"
    session = start_session(SAMPLE, path)
    session.character = replace(session.character, affection=45)
    session.play_turn("会話")
    session.mood = 35
    assert not session.play_turn("キス").action.success
    session.finish()

    restarted = start_session(SAMPLE, path)
    restarted.mood = 35
    assert restarted.play_turn("キス").action.success


def test_好感度50では選択時のムード35で成功し照明適用後の40で拒絶感を算出する():
    session = start_session(SAMPLE)
    session.character = replace(session.character, affection=50)
    session.play_turn("照明オン")
    session.mood = 30
    failed = session.play_turn("キス")
    assert not failed.action.success
    assert failed.details.rejection is None
    assert session.mood == 35

    passed = session.play_turn("キス")
    assert passed.action.success
    assert passed.details.power == 35
    assert passed.details.rejection == 2
    assert passed.details.mood_multiplier == pytest.approx(0.88)


@pytest.mark.parametrize(
    "affection, mood, rejection",
    [
        (29, 100, None),
        (30, 50, 10),
        (49, 49, None),
        (49, 50, 10),
        (50, 34, None),
        (50, 35, 7),
        (79, 34, None),
        (79, 35, 7),
        (80, 19, None),
        (80, 20, 4),
        (100, 25, 0),
    ],
)
def test_開始時の好感度ごとのキスの境界(affection, mood, rejection):
    session = start_session(SAMPLE)
    session.character = replace(session.character, affection=affection)
    session.mood = mood
    response = session.play_turn("キス")
    assert response.action.success is (rejection is not None)
    assert response.details.rejection == rejection


def _with_tables(session, tables: dict) -> None:
    """セッションの人物の台詞に、成功だけの台詞表を加える。"""
    from city_of_night.dialogue import parse_dialogue

    data = {
        command: {"success": {"rules": rules, "default": default}}
        for command, (rules, default) in tables.items()
    }
    session.dialogue = MappingProxyType({**session.dialogue, **parse_dialogue(data)})


def test_切り替えの台詞表があれば規則と候補から口上を選ぶ():
    session = start_session(SAMPLE)
    rule = {"conditions": [{"item": "affection", "min": 30}], "lines": ["「似合う？」"]}
    _with_tables(session, {"equip_perfume": ([rule], ["「つけてみた」"])})
    shown = []
    session.choose_line = lambda lines: shown.append(lines) or lines[-1]
    assert session.play_turn("香水装着").line == "「似合う？」"
    assert shown == [("「似合う？」",)]


def test_自動実行の台詞表があれば装着中のターンの自動の口上をそこから選ぶ():
    session = start_session(SAMPLE)
    _with_tables(session, {"perfume": ([], ["「甘い香り」"])})
    session.play_turn("香水装着")
    session.play_turn("照明オン")
    lines = {auto.command_id: auto.line for auto in session.play_turn("会話").automatic}
    assert lines == {"perfume": "「甘い香り」", "light": "「落ち着く明るさだね」"}


def test_台詞表も固定文もない行動は口上を出さずに結果を返す():
    session = start_session(SAMPLE)
    session.dialogue = MappingProxyType({})
    session.choose_line = lambda lines: lines[0]

    kiss = session.play_turn("キス")
    talk = session.play_turn("会話")

    assert (kiss.line, kiss.action.success) == ("", False)
    assert (talk.line, talk.action.success) == ("", True)
    assert session.history == (kiss.action, talk.action)


def test_台詞表のない行動は人物によらない固定文の口上のまま():
    session = start_session(SAMPLE)
    _with_tables(session, {"equip_perfume": ([], ["「つけてみた」"])})
    session.play_turn("香水装着")
    assert session.play_turn("香水解除").line == "「香水を外したよ」"
    assert session.play_turn("照明オン").line == "「照明オンにしたよ」"
    automatic = session.play_turn("照明オフ").automatic
    assert [auto.line for auto in automatic] == ["「落ち着く明るさだね」"]
