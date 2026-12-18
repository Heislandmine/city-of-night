from dataclasses import fields, replace
from pathlib import Path
from types import MappingProxyType

import pytest

from city_of_night import game

from .content import SAMPLE, sample


def test_load_characters_by_filename(tmp_path: Path):
    directory = tmp_path / "characters"
    directory.mkdir()
    (tmp_path / "requests.json").write_text("{}", encoding="utf8")
    (tmp_path / "commands.json").write_text("{}", encoding="utf8")
    (tmp_path / "traits.json").write_text("[]", encoding="utf8")
    for key, name in [("sora", "ソラ"), ("umi", "ウミ")]:
        (directory / f"{key}.json").write_text(
            f'{{"profile": {{"name": "{name}", "age": 25, "job": "画家", "intro": ""}},'
            '"affection": 10, "experience": {"M": 0}, "max_stamina": 80}',
            encoding="utf8",
        )
    (tmp_path / "dialogue").mkdir()
    for key in ("sora", "umi"):
        (tmp_path / "dialogue" / f"{key}.json").write_text("{}", encoding="utf8")

    people = game.load_definitions(tmp_path).characters
    assert {key: person.profile.name for key, person in people.items()} == {
        "sora": "ソラ",
        "umi": "ウミ",
    }


def test_request_chains():
    data = game.load_definitions(SAMPLE)
    assert len(data.characters) == 3
    assert len(data.requests) == 9
    for key in data.characters:
        chain = [r for r in data.requests.values() if r.character_id == key]
        assert len(chain) == 3
        assert [r.prerequisite for r in chain] == [None, chain[0].id, chain[1].id]


def test_new_game():
    g = game.new_game(sample())
    assert (g.day, g.money, g.session_done, g.finished) == (1, 0, False, {})
    assert g.current_contract() is None
    assert g.people["akari"].character.affection == 30
    assert g.people["rei"].character.experience["M"] == 10
    assert {k: p.stamina for k, p in g.people.items()} == {
        "akari": 100,
        "rei": 110,
        "mio": 90,
    }


def test_offers_only_show_public_information():
    offers = game.new_game(sample()).available_requests()
    assert [o.id for o in offers] == ["akari1", "rei1", "mio1"]
    assert {f.name for f in fields(offers[0])} == {
        "id",
        "title",
        "description",
        "profile",
        "days",
        "goals",
        "bonus",
    }
    assert {f.name for f in fields(offers[0].profile)} == {
        "name",
        "age",
        "job",
        "intro",
    }
    assert offers[0].profile.name == "アカリ"
    assert offers[0].goals[0] == game.Goal("affection", 40, 100)


def test_accept_reveals_progress():
    g = game.new_game(sample())
    g.accept_request("rei1")
    c = g.current_contract()
    assert c and c.offer.profile.name == "レイ"
    assert (g.day, c.remaining_days, c.stamina, c.max_stamina) == (1, 3, 110, 110)
    assert (c.affection, c.ability_levels["M"], c.achieved) == (20, 0, (False, False))


def test_only_one_contract():
    g = game.new_game(sample())
    with pytest.raises(ValueError):
        g.accept_request("rei2")
    g.accept_request("mio1")
    with pytest.raises(ValueError):
        g.accept_request("rei1")
    c = g.current_contract()
    assert c and c.offer.id == "mio1"


def test_progress_stays_with_person_without_automatic_settlement():
    data = game.load_definitions(SAMPLE)
    g = game.new_game(data)
    g.accept_request("akari1")
    before = g.people["akari"].character
    updated = replace(
        before,
        affection=45,
        experience=MappingProxyType({**before.experience, "M": 32.0}),
        ability_levels=MappingProxyType({**before.ability_levels, "M": 1}),
    )
    g.update_person(updated, 75)
    c = g.current_contract()
    assert c and c.achieved == (True, True) and c.stamina == 75
    assert g.people["akari"].character.experience["M"] == 32
    fresh = game.new_game(data)
    assert fresh.people["akari"].character == before
    assert fresh.people["akari"].stamina == 100
    assert g.people["rei"] == fresh.people["rei"]


def test_only_full_completion_unlocks_next_offer():
    g = game.new_game(sample())
    g.accept_request("akari1")
    akari = g.people["akari"].character
    levels = MappingProxyType({**akari.ability_levels, "M": 1})
    g.update_person(replace(akari, affection=40, ability_levels=levels), 100)
    g.settle()
    g.accept_request("rei1")
    g.settle()
    assert [o.id for o in g.available_requests()] == ["akari2", "mio1"]


def test_無効な依頼と無効な人物の依頼は候補から外れ受注できない():
    data = sample()
    requests = dict(data.requests)
    requests["akari1"] = replace(requests["akari1"], disabled=True)
    characters = dict(data.characters)
    characters["rei"] = replace(characters["rei"], disabled=True)
    g = game.new_game(
        replace(
            data,
            requests=MappingProxyType(requests),
            characters=MappingProxyType(characters),
        )
    )

    assert [o.id for o in g.available_requests()] == ["mio1"]
    for request_id in ("akari1", "rei1"):
        with pytest.raises(ValueError, match="候補にない依頼です"):
            g.accept_request(request_id)
    g.accept_request("mio1")
    assert g.current_contract() is not None
