import json
import shutil
from pathlib import Path

import pytest

from city_of_night import game

from .content import SAMPLE


@pytest.fixture
def directory(tmp_path: Path) -> Path:
    return Path(shutil.copytree(SAMPLE, tmp_path / "sample"))


def test_traits_file_is_required(directory: Path):
    path = directory / "traits.json"
    path.unlink(missing_ok=True)

    with pytest.raises(ValueError, match="traits.json"):
        game.load_definitions(directory)

    assert not path.exists()


def test_traits_load_in_file_order_with_defaults(directory: Path):
    _set_initial_traits(directory, "akari", [])
    _set_initial_traits(directory, "mio", [])
    (directory / "traits.json").write_text(
        json.dumps(
            [
                {"id": "z", "name": "Quiet"},
                {"id": "a", "name": "quiet", "description": "説明", "disabled": True},
            ]
        ),
        encoding="utf-8",
    )

    traits = game.load_definitions(directory).traits

    assert list(traits) == ["z", "a"]
    assert (traits["z"].name, traits["z"].description, traits["z"].disabled) == (
        "Quiet",
        "",
        False,
    )
    assert (traits["a"].name, traits["a"].description, traits["a"].disabled) == (
        "quiet",
        "説明",
        True,
    )


@pytest.mark.parametrize(
    "value",
    [
        {},
        [None],
        [{"name": "Quiet"}],
        [{"id": "quiet"}],
        [{"id": "quiet", "name": "Quiet", "description": None}],
        [{"id": "quiet", "name": "Quiet", "disabled": 1}],
    ],
)
def test_traits_reject_malformed_definitions(directory: Path, value: object):
    (directory / "traits.json").write_text(json.dumps(value), encoding="utf-8")

    with pytest.raises(ValueError, match="traits.json"):
        game.load_definitions(directory)


def test_traits_reject_duplicate_ids_including_disabled(directory: Path):
    (directory / "traits.json").write_text(
        json.dumps(
            [
                {"id": "quiet", "name": "Quiet"},
                {"id": "quiet", "name": "Shy", "disabled": True},
            ]
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="id.*quiet"):
        game.load_definitions(directory)


def test_traits_reject_duplicate_trimmed_names_including_disabled(directory: Path):
    (directory / "traits.json").write_text(
        json.dumps(
            [
                {"id": "quiet", "name": "Quiet"},
                {"id": "shy", "name": " Quiet　", "disabled": True},
            ]
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="name.*Quiet"):
        game.load_definitions(directory)


@pytest.mark.parametrize("name", ["", "　 "])
def test_traits_reject_blank_names(directory: Path, name: str):
    (directory / "traits.json").write_text(
        json.dumps([{"id": "quiet", "name": name}]), encoding="utf-8"
    )

    with pytest.raises(ValueError, match="name"):
        game.load_definitions(directory)


def _set_initial_traits(directory: Path, character: str, value: object) -> None:
    path = directory / "characters" / f"{character}.json"
    row = json.loads(path.read_text(encoding="utf-8"))
    row["initial_traits"] = value
    path.write_text(json.dumps(row), encoding="utf-8")


def test_initial_traits_reject_unknown_ids(directory: Path):
    _set_initial_traits(directory, "akari", ["missing"])

    with pytest.raises(ValueError, match="akari.*missing"):
        game.load_definitions(directory)


def test_new_game_uses_initial_traits_once_each_including_disabled(directory: Path):
    _set_initial_traits(directory, "mio", [])
    (directory / "traits.json").write_text(
        json.dumps(
            [
                {"id": "quiet", "name": "Quiet", "disabled": True},
                {"id": "shy", "name": "Shy"},
            ]
        ),
        encoding="utf-8",
    )
    _set_initial_traits(directory, "akari", ["shy", "quiet", "shy"])

    started = game.new_game(game.load_definitions(directory))

    assert tuple(started.people["akari"].character.traits) == ("shy", "quiet")
    assert not started.people["rei"].character.traits


def test_new_game_assigns_sample_traits():
    started = game.new_game(game.load_definitions(SAMPLE))

    assert {
        key: tuple(person.character.traits) for key, person in started.people.items()
    } == {"akari": ("trait_1", "trait_3"), "mio": ("trait_2",), "rei": ()}


def test_load_game_rejects_saved_trait_id_missing_from_definitions(
    directory: Path,
    tmp_path: Path,
):
    saves = tmp_path / "saves"
    game.new_game(game.load_definitions(directory), saves).save(1)

    path = directory / "traits.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    rows[0]["id"] = "replacement"
    path.write_text(json.dumps(rows), encoding="utf-8")
    _set_initial_traits(directory, "akari", ["replacement"])

    with pytest.raises(game.SaveIncompatible, match="trait_1"):
        game.load_game(saves, 1, definitions=game.load_definitions(directory))


def test_load_game_keeps_saved_traits_when_initial_traits_change(
    directory: Path,
    tmp_path: Path,
):
    saves = tmp_path / "saves"
    game.new_game(game.load_definitions(directory), saves).save(1)
    _set_initial_traits(directory, "akari", ["trait_2"])
    _set_initial_traits(directory, "rei", ["trait_1"])
    for folder in ("characters", "dialogue"):
        shutil.copyfile(
            directory / folder / "rei.json", directory / folder / "sora.json"
        )

    restored = game.load_game(saves, 1, definitions=game.load_definitions(directory))

    assert {
        key: tuple(person.character.traits) for key, person in restored.people.items()
    } == {"akari": ("trait_1", "trait_3"), "mio": ("trait_2",), "rei": (), "sora": ()}


def test_load_game_does_not_restore_duplicate_traits(tmp_path: Path):
    definitions = game.load_definitions(SAMPLE)
    game.new_game(definitions, tmp_path).save(1)
    path = tmp_path / "slot1.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["people"]["akari"]["traits"] = ["trait_1", "trait_3", "trait_1"]
    path.write_text(json.dumps(data), encoding="utf-8")

    restored = game.load_game(tmp_path, 1, definitions=definitions)

    assert tuple(restored.people["akari"].character.traits) == ("trait_1", "trait_3")
