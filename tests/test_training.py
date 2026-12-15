from dataclasses import replace
from types import MappingProxyType

import pytest

from city_of_night import game

from .content import sample


def test_終了時に契約中の人物だけへ成長と体力を反映する():
    g = game.new_game(sample())
    g.accept_request("akari1")
    before = dict(g.people)
    session = g.start_session()
    assert session.character == before["akari"].character
    for command in ("会話", "会話", "キス"):
        session.play_turn(command)
    assert g.people == before

    after = g.finish_session()

    assert after.affection == 50
    assert after.experience["M"] == pytest.approx(7.5)
    assert g.people["akari"] == game.Person(after, 80)
    assert g.people["rei"] == before["rei"]
    assert g.people["mio"] == before["mio"]
    assert (g.day, g.session_done) == (1, True)


def test_失敗した行動は体力を変えない():
    g = game.new_game(sample())
    g.accept_request("akari1")
    session = g.start_session()

    assert not session.play_turn("キス").action.success
    assert session.stamina == 100
    session.play_turn("会話")
    assert session.play_turn("キス").action.success
    assert session.stamina == 85


def test_自動実行は選択した行動の成否を問わず個別に体力を消費する():
    g = game.new_game(sample())
    g.accept_request("akari1")
    session = g.start_session()
    for command in ("香水装着", "照明オン", "BGMオン"):
        session.play_turn(command)
    assert session.stamina == 98
    session.play_turn("アクセサリー装着")
    assert session.stamina == 97

    session.mood = 20
    assert not session.play_turn("キス").action.success
    assert session.stamina == 95


def test_各自動実行は実行後の体力を返す():
    g = game.new_game(sample())
    g.accept_request("akari1")
    session = g.start_session()
    session.play_turn("香水装着")
    session.play_turn("BGMオン")
    session.stamina_changes = {"perfume": -3, "bgm": -2}

    response = session.play_turn("会話")

    assert [(a.name, a.stamina_after) for a in response.automatic] == [
        ("香水", 96),
        ("BGM", 94),
    ]


def test_自動実行の消費で体力0になっても選択した行動が失敗すれば続行できる():
    g = game.new_game(sample())
    g.accept_request("akari1")
    g.update_person(g.people["akari"].character, 10)
    session = g.start_session()
    session.stamina_changes = {"perfume": -10, "kiss": -5}
    session.play_turn("香水装着")
    assert not session.play_turn("キス").action.success
    assert session.stamina == 0
    assert not session.exhausted

    session.stamina_changes = {}
    session.play_turn("会話")
    assert len(session.history) == 3


def test_途中で体力が負になってもターンを完了し成果を確定して体力1で終了する():
    g = game.new_game(sample())
    g.accept_request("akari1")
    g.update_person(g.people["akari"].character, 10)
    session = g.start_session()
    session.play_turn("BGMオン")
    session.play_turn("香水装着")
    session.stamina_changes = {"perfume": -11, "bgm": -2, "kiss": -5}
    session.mood = 60

    response = session.play_turn("キス")

    assert [a.command_id for a in response.automatic] == ["perfume", "bgm"]
    assert response.action.success
    assert session.history[-1] == response.action
    assert session.stamina == -8
    assert session.exhausted
    with pytest.raises(ValueError, match="体力"):
        session.play_turn("会話")
    assert len(session.history) == 3

    after = g.finish_session()
    assert after.affection == 40
    assert after.experience["M"] > 0
    assert g.people["akari"] == game.Person(after, 1)
    assert g.session_done


def test_行動せずに終了しても当日は再開できない():
    g = game.new_game(sample())
    g.accept_request("akari1")
    before = dict(g.people)
    g.start_session()

    assert g.finish_session() == before["akari"].character
    assert g.people == before
    with pytest.raises(ValueError, match="本日"):
        g.start_session()


def test_契約がなければセッションを開始できない():
    g = game.new_game(sample())
    with pytest.raises(ValueError, match="契約"):
        g.start_session()
    assert not g.session_done


def test_進行中のセッションがあれば別のセッションを開始できない():
    g = game.new_game(sample())
    g.accept_request("akari1")
    session = g.start_session()
    with pytest.raises(ValueError, match="進行中"):
        g.start_session()
    assert g.session is session


def test_開始していないセッションは終了できない():
    with pytest.raises(ValueError, match="セッション"):
        game.new_game(sample()).finish_session()


def set_stamina(g, **values):
    for key, stamina in values.items():
        g.update_person(g.people[key].character, stamina)


def test_翌日は全員が回復し育成しなかった人物には休養分が加わる():
    g = game.new_game(sample())
    g.accept_request("akari1")
    set_stamina(g, akari=40, rei=10, mio=0)
    g.start_session()
    g.finish_session()

    g.next_day()

    assert {key: p.stamina for key, p in g.people.items()} == {
        "akari": 60,
        "rei": 60,
        "mio": 50,
    }
    assert (g.day, g.session_done) == (2, False)
    contract = g.current_contract()
    assert contract and contract.remaining_days == 2
    g.start_session()


def test_翌日の回復は各人の最大体力を超えない():
    g = game.new_game(sample())
    g.accept_request("akari1")
    set_stamina(g, akari=81, rei=60, mio=41)
    g.start_session()
    g.finish_session()
    g.next_day()
    assert {key: p.stamina for key, p in g.people.items()} == {
        "akari": 100,
        "rei": 110,
        "mio": 90,
    }


def test_契約中でも育成を省略した人物には休養分が加わる():
    g = game.new_game(sample())
    g.accept_request("akari1")
    set_stamina(g, akari=40)
    g.next_day()
    assert g.people["akari"].stamina == 90


def test_育成後に同日中に別の人物を受注しても休養の対象は変わらない():
    g = game.new_game(sample())
    g.accept_request("akari1")
    set_stamina(g, akari=30, rei=30)
    g.start_session()
    g.finish_session()
    g.settle()
    g.accept_request("rei1")
    with pytest.raises(ValueError, match="本日"):
        g.start_session()
    g.next_day()
    assert g.people["akari"].stamina == 50
    assert g.people["rei"].stamina == 80


def test_セッション進行中は翌日に進めない():
    g = game.new_game(sample())
    g.accept_request("akari1")
    g.start_session()
    with pytest.raises(ValueError, match="進行中"):
        g.next_day()
    assert g.day == 1


def test_契約最終日までは育成でき満了後は開始できない():
    g = game.new_game(sample())
    g.next_day()
    g.next_day()
    g.accept_request("akari1")
    for _ in range(3):
        g.start_session()
        g.finish_session()
        g.next_day()
    assert g.day == 6
    with pytest.raises(ValueError, match="契約中の依頼がありません"):
        g.start_session()


def test_体力0でも開始できる():
    g = game.new_game(sample())
    g.accept_request("akari1")
    set_stamina(g, akari=0)
    session = g.start_session()
    assert session.play_turn("会話").action.success
    assert session.exhausted


def test_体力を回復するコマンドは最大体力を超えない():
    g = game.new_game(sample())
    g.accept_request("akari1")
    set_stamina(g, akari=90)
    session = g.start_session()
    session.stamina_changes = {"talk": 7}
    session.play_turn("会話")
    assert session.stamina == 97
    session.play_turn("会話")
    assert session.stamina == 100


@pytest.mark.parametrize("key", ["rei", "mio"])
@pytest.mark.parametrize("affection", [49, 50])
@pytest.mark.parametrize("level", [0, 1])
def test_レイとミオも会話とキスに専用の口上で応答する(key, affection, level):
    def lines(character_id):
        g = game.new_game(sample())
        g.accept_request(f"{character_id}1")
        character = g.people[character_id].character
        levels = MappingProxyType({**character.ability_levels, "M": level})
        g.update_person(
            replace(character, affection=affection, ability_levels=levels), 90
        )
        session = g.start_session()
        responses = [session.play_turn(c) for c in ("キス", "会話", "キス")]
        assert [r.action.success for r in responses] == [False, True, True]
        return {r.line for r in responses}

    own = lines(key)
    assert len(own) == 3
    assert own.isdisjoint(lines("akari"))
