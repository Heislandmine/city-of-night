from dataclasses import replace
from types import MappingProxyType

import pytest

from city_of_night import game

from .content import SAMPLE, sample


def grow(g: game.Game, key: str, affection: float, level: int) -> None:
    person = g.people[key]
    levels = MappingProxyType({**person.character.ability_levels, "M": level})
    g.update_person(
        replace(person.character, affection=affection, ability_levels=levels),
        person.stamina,
    )


def offer_ids(g: game.Game) -> list[str]:
    return [offer.id for offer in g.available_requests()]


def test_全達成で任意精算すると報酬とボーナスを受け取り後続依頼が現れる():
    g = game.new_game(sample())
    g.accept_request("akari1")
    grow(g, "akari", 40, 1)

    result = g.settle()

    assert (result.offer.id, result.achieved) == ("akari1", (True, True))
    assert result.payment == 300
    assert g.money == 300
    assert g.current_contract() is None
    assert offer_ids(g) == ["akari2", "rei1", "mio1"]
    assert g.day == 1


@pytest.mark.parametrize(
    ("affection", "level", "achieved", "payment"),
    [
        (40, 0, (True, False), 100),
        (39, 1, (False, True), 150),
        (39, 0, (False, False), 0),
    ],
)
def test_未達成の目標があれば達成分だけ受け取り後続依頼は現れない(
    affection, level, achieved, payment
):
    g = game.new_game(sample())
    g.accept_request("akari1")
    grow(g, "akari", affection, level)

    result = g.settle()

    assert (result.achieved, result.payment) == (achieved, payment)
    assert g.money == payment
    assert g.current_contract() is None
    assert offer_ids(g) == ["rei1", "mio1"]


def test_契約がなければ精算できない():
    g = game.new_game(sample())
    with pytest.raises(ValueError, match="契約"):
        g.settle()
    assert (g.money, g.finished) == (0, {})


def test_セッション進行中は精算できず終了後の確定した成長で判定する():
    g = game.new_game(sample())
    g.accept_request("akari1")
    session = g.start_session()
    for command in ("会話", "会話", "キス"):
        session.play_turn(command)

    with pytest.raises(ValueError, match="進行中"):
        g.settle()
    assert g.money == 0
    contract = g.current_contract()
    assert contract and contract.offer.id == "akari1"

    g.finish_session()
    assert g.settle().achieved == (True, False)
    assert g.money == 100


@pytest.mark.parametrize(
    ("affection", "level", "achieved", "payment", "offers"),
    [
        (40, 1, (True, True), 300, ["akari2", "rei1", "mio1"]),
        (40, 0, (True, False), 100, ["rei1", "mio1"]),
        (39, 0, (False, False), 0, ["rei1", "mio1"]),
    ],
)
def test_最終日を終えると任意精算と同じ判定で自動精算する(
    affection, level, achieved, payment, offers
):
    g = game.new_game(sample())
    g.next_day()
    g.next_day()
    g.accept_request("akari1")
    grow(g, "akari", affection, level)
    assert g.next_day() is None
    assert g.next_day() is None
    contract = g.current_contract()
    assert contract and contract.remaining_days == 1
    assert g.money == 0

    result = g.next_day()

    assert result
    assert (result.offer.id, result.achieved) == ("akari1", achieved)
    assert result.payment == g.money == payment
    assert (g.day, g.current_contract()) == (6, None)
    assert offer_ids(g) == offers
    assert g.next_day() is None
    assert g.money == payment


def one_day_definitions() -> game.Definitions:
    data = game.load_definitions(SAMPLE)
    return replace(
        data,
        requests=MappingProxyType(
            {key: replace(r, days=1) for key, r in data.requests.items()}
        ),
    )


def test_1日契約は受注日の終了時に満了する():
    g = game.new_game(one_day_definitions())
    g.accept_request("akari1")
    contract = g.current_contract()
    assert contract and contract.remaining_days == 1
    g.start_session()
    g.finish_session()

    result = g.next_day()

    assert result and result.offer.id == "akari1"
    assert (g.day, g.current_contract()) == (2, None)
    g.accept_request("rei1")
    g.start_session()


def test_同日に別件を受注しても当日のセッションは実施済みのまま():
    g = game.new_game(one_day_definitions())
    g.accept_request("akari1")
    g.start_session()
    g.finish_session()
    g.settle()
    g.accept_request("rei1")

    assert g.session_done
    with pytest.raises(ValueError, match="本日"):
        g.start_session()

    result = g.next_day()
    assert result and result.offer.id == "rei1"


def test_別の人物を育成した後の後続依頼に成長と回復を引き継ぐ():
    g = game.new_game(sample())
    g.accept_request("akari1")
    grow(g, "akari", 40, 1)
    session = g.start_session()
    session.play_turn("会話")
    session.play_turn("会話")
    session.play_turn("キス")
    akari = g.finish_session()
    assert g.people["akari"].stamina == 80
    assert g.settle().payment == 300
    g.update_person(akari, 10)

    g.accept_request("rei1")
    assert g.next_day() is None
    g.start_session()
    g.finish_session()
    assert g.next_day() is None
    g.settle()
    g.accept_request("akari2")

    # 10 → 当日に育成したので +20 → 休養したので +50
    contract = g.current_contract()
    assert contract and (contract.stamina, contract.remaining_days) == (80, 4)
    session = g.start_session()
    assert session.character == akari
    assert session.stamina == 80


def test_全員の依頼を全達成すると9件で試作終了となる():
    g = game.new_game(sample())
    for key in ("akari", "rei", "mio"):
        grow(g, key, 100, 3)
        for number in (1, 2, 3):
            assert not g.prototype_finished
            g.accept_request(f"{key}{number}")
            assert not g.prototype_finished
            g.settle()
    assert g.prototype_finished
    assert len(g.finished) == 9
    # 1人あたり 300 + 600 + 900
    assert g.money == 5400


def test_後続が未解放でも候補が尽きれば試作終了となる():
    g = game.new_game(sample())
    for request_id in ("akari1", "rei1"):
        g.accept_request(request_id)
        g.settle()
    g.accept_request("mio1")
    for _ in range(3):
        assert not g.prototype_finished
        g.next_day()
    assert g.prototype_finished
    assert (g.money, offer_ids(g)) == (0, [])
