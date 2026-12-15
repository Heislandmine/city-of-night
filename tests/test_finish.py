from dataclasses import FrozenInstanceError, replace
from types import MappingProxyType

import pytest

from city_of_night import start_session

from .content import SAMPLE


def award_at_high_mood(character, state):
    if state.mood < 80:
        return state
    return replace(
        state,
        results=replace(
            state.results,
            marks=("親愛",),
            traits=("社交的",) if "親愛" not in character.marks else (),
        ),
    )


@pytest.mark.parametrize("mood", [79, 80])
def test_更新前に開始時の刻印を参照して刻印と素質を同時に確定する(mood):
    session = start_session(SAMPLE)
    session.play_turn("会話")
    session.mood = mood
    after = session.finish(before_update=(award_at_high_mood,))
    assert after.marks == (("親愛",) if mood == 80 else ())
    assert after.traits == (("社交的",) if mood == 80 else ())


def add_m_experience(character, state):
    if character.experience["M"] < 60:
        return character
    experience = dict(character.experience)
    experience["M"] += 20
    return replace(character, experience=MappingProxyType(experience))


@pytest.mark.parametrize(("gain", "expected"), [(59, 59), (60, 80)])
def test_更新後イベントは反映済みの経験を参照して一度だけ加算する(
    tmp_path, gain, expected
):
    path = tmp_path / "save.json"
    session = start_session(SAMPLE, path)
    session.play_turn("会話")
    session.results.gained_experience["M"] = gain
    after = session.finish(after_update=(add_m_experience,))
    assert after.experience["M"] == expected
    assert start_session(SAMPLE, path).character == after


@pytest.mark.parametrize(
    ("gain", "level"),
    [(29.99, 0), (30, 1), (69.99, 1), (70, 2), (119.99, 2), (120, 3), (200, 3)],
)
def test_更新後イベントは一次アビリティの成長後の値を参照する(gain, level):
    session = start_session(SAMPLE)
    session.play_turn("会話")
    session.results.gained_experience["M"] = gain

    def observe(character, state):
        assert character.ability_levels["M"] == level
        return character

    after = session.finish(after_update=(observe,))
    assert after.ability_levels["M"] == level
    assert after.experience["M"] == gain


def test_全更新後イベントが完了してから同じ終了処理で成長する(tmp_path):
    path = tmp_path / "save.json"
    session = start_session(SAMPLE, path)
    session.play_turn("会話")
    session.results.gained_experience["M"] = 60

    def observe(character, state):
        assert character.experience["M"] == 80
        assert character.ability_levels["M"] == 1
        return character

    after = session.finish(after_update=(add_m_experience, observe))
    assert after.ability_levels["M"] == 2
    assert after.experience["M"] == 80
    assert start_session(SAMPLE, path).character == after


def test_更新前の変更を順に引き継ぎ更新後は確定済みの成果を参照する():
    session = start_session(SAMPLE)
    session.play_turn("会話")
    gains = dict(session.results.gained_experience)
    gains["M"] = 60

    def prepare(character, state):
        with pytest.raises(FrozenInstanceError):
            character.affection = 0
        with pytest.raises(TypeError):
            character.experience["M"] = 1
        results = replace(state.results, gained_experience=MappingProxyType(gains))
        return replace(state, mood=80, results=results)

    def observe(character, state):
        gains["M"] = 0
        assert state.results.gained_experience["M"] == 60
        with pytest.raises(TypeError):
            state.results.gained_experience["M"] = 1
        with pytest.raises(FrozenInstanceError):
            state.mood = 0
        assert state.mood == 80
        assert character.marks == ("親愛",)
        return character

    after = session.finish(
        before_update=(prepare, award_at_high_mood),
        after_update=(observe, add_m_experience),
    )
    assert after.experience["M"] == 80


@pytest.mark.parametrize("phase", ["更新前", "更新後"])
def test_イベント中に中断しても前回の永続状態が残る(tmp_path, phase):
    path = tmp_path / "save.json"
    first = start_session(SAMPLE, path)
    first.play_turn("会話")
    previous = first.finish()
    session = start_session(SAMPLE, path)
    session.play_turn("会話")
    session.mood = 80
    session.results.gained_experience["M"] = 60

    def interrupt(character, state):
        if phase == "更新前":
            assert state.results.marks == ("親愛",)
        else:
            assert character.experience["M"] == 80
            assert character.marks == ("親愛",)
        raise InterruptedError

    with pytest.raises(InterruptedError):
        if phase == "更新前":
            session.finish(before_update=(award_at_high_mood, interrupt))
        else:
            session.finish(
                before_update=(award_at_high_mood,),
                after_update=(add_m_experience, interrupt),
            )
    assert session.character == previous
    assert start_session(SAMPLE, path).character == previous
