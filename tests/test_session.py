from dataclasses import replace
from types import MappingProxyType

import pytest

from city_of_night import start_session

ZERO_VALUES = {"B": 0, "C": 0, "V": 0, "A": 0, "M": 0}


def test_初回はアカリの永続状態から始まる():
    character = start_session().character
    assert character.name == "アカリ"
    assert character.affection == 30
    assert character.experience == ZERO_VALUES
    assert character.ability_levels == ZERO_VALUES
    assert not character.traits
    assert not character.marks


def test_セッション開始時はムード20で行動履歴が空():
    session = start_session()
    assert session.mood == 20
    assert session.lubrication == 0
    assert session.pleasure == ZERO_VALUES
    assert not session.history


def test_セッション成果は永続状態と区別してゼロから始まる():
    results = start_session().results
    assert results.affection_change == 0
    assert results.gained_experience == ZERO_VALUES


def test_初回のムードでも会話とキスを選択できる():
    assert start_session().commands == ("会話", "キス")


def test_初回のキスは失敗し口上と履歴だけが残る():
    session = start_session()
    response = session.play_turn("キス")
    assert response.line == "「……まだ、そういう気分じゃないの」"
    assert session.history == (response.action,)
    assert response.action.name == "キス"
    assert response.action.command_id == "kiss"
    assert not response.action.success
    assert session.mood == 20
    assert session.lubrication == 0
    assert session.pleasure == ZERO_VALUES
    assert session.results == start_session().results


def test_会話は失敗の次でも成功し好感度は成果だけに加算する():
    session = start_session()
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


def test_キス会話キスで今回の快感から経験を集計する():
    session = start_session()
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
    assert session.character == start_session().character


def test_会話の成果で開始時の好感度不足は補えない():
    session = start_session()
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
    session = start_session()
    session.mood = mood
    assert session.play_turn("キス").action.success is success
    assert session.mood == pytest.approx(after)
    assert session.pleasure["M"] == pytest.approx(pleasure)


def test_Mのアビリティは快感だけに作用し潤滑には左右されない():
    session = start_session()
    session.mood = 60
    session.lubrication = 0.5
    session.character = replace(
        session.character, ability_levels=MappingProxyType(dict.fromkeys("BCVAM", 3))
    )
    session.play_turn("キス")
    assert session.pleasure["M"] == pytest.approx(0.0715)
    assert session.results.gained_experience["M"] == pytest.approx(7.15)


def test_連続成功でムードと潤滑は上限を守り快感の超過分だけ持ち越す():
    session = start_session()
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
    session = start_session()
    with pytest.raises(ValueError):
        session.play_turn("不明")
    assert session == start_session()


def test_終了後は永続状態だけを引き継ぐ(tmp_path):
    path = tmp_path / "save.json"
    session = start_session(path)
    for command in ("キス", "会話", "キス"):
        session.play_turn(command)
    after = session.finish()
    assert after.affection == 45
    assert after.experience == pytest.approx(ZERO_VALUES | {"M": 5.5})
    restarted = start_session(path)
    assert restarted.character == after
    assert restarted.history == ()
    assert restarted.mood == 20
    assert restarted.lubrication == 0
    assert restarted.pleasure == ZERO_VALUES
    assert restarted.results.affection_change == 0
    assert restarted.results.gained_experience == ZERO_VALUES


def test_確定直前に中断しても前回の永続状態だけが残る(tmp_path, monkeypatch):
    path = tmp_path / "save.json"
    first = start_session(path)
    first.play_turn("会話")
    previous = first.finish()
    session = start_session(path)
    session.play_turn("会話")
    session.play_turn("キス")

    def interrupt(source, destination):
        raise PermissionError("置換失敗")

    monkeypatch.setattr("os.replace", interrupt)
    with pytest.raises(PermissionError):
        session.finish()
    assert start_session(path).character == previous


@pytest.mark.parametrize(
    ("before", "change", "after"), [(99, 5, 100), (-99, -5, -100), (2, -5, -3)]
)
def test_好感度は負の値を許し上下限を守る(before, change, after):
    session = start_session()
    session.character = replace(session.character, affection=before)
    session.play_turn("会話")
    session.results.affection_change = change
    assert session.finish().affection == after


def test_応答前には終了できず失敗の応答後には終了できる():
    session = start_session()
    with pytest.raises(ValueError):
        session.finish()
    session.play_turn("キス")
    assert session.finish() == session.character


def test_終了済みのセッションでは続行も再確定もできない():
    session = start_session()
    session.play_turn("会話")
    session.finish()
    with pytest.raises(ValueError):
        session.play_turn("会話")
    with pytest.raises(ValueError):
        session.finish()
