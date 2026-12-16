import json
from dataclasses import replace
from pathlib import Path
from types import MappingProxyType

import pytest

from city_of_night import game

from .content import sample


def test_受注すると自動保存され契約を復元できる(tmp_path: Path):
    g = game.new_game(sample(), tmp_path)
    g.next_day()
    g.accept_request("rei1")

    loaded = game.load_game(tmp_path, definitions=sample())

    assert (loaded.day, loaded.money, loaded.session_done) == (2, 0, False)
    contract = loaded.current_contract()
    assert contract == g.current_contract()
    assert contract and (contract.offer.id, contract.remaining_days) == ("rei1", 3)
    assert loaded.people == g.people


def test_セッション終了で自動保存され成長と体力と実施状況を復元できる(
    tmp_path: Path,
):
    g = game.new_game(sample(), tmp_path)
    g.accept_request("akari1")
    session = g.start_session()
    for command in ("会話", "会話", "キス"):
        session.play_turn(command)
    after = g.finish_session()

    loaded = game.load_game(tmp_path, definitions=sample())

    assert loaded.people["akari"] == game.Person(after, 80)
    assert loaded.session is None
    with pytest.raises(ValueError, match="本日"):
        loaded.start_session()
    # 当日に育成したアカリは80+20、休養したレイは最大体力まで回復する。
    loaded.next_day()
    assert loaded.people["akari"].stamina == 100
    loaded.start_session()


def grow(g: game.Game, key: str, affection: float, level: int) -> None:
    person = g.people[key]
    levels = MappingProxyType({**person.character.ability_levels, "M": level})
    g.update_person(
        replace(person.character, affection=affection, ability_levels=levels),
        person.stamina,
    )


def offer_ids(g: game.Game) -> list[str]:
    return [offer.id for offer in g.available_requests()]


def test_精算で自動保存され所持金と精算結果と候補を復元できる(tmp_path: Path):
    g = game.new_game(sample(), tmp_path)
    g.accept_request("akari1")
    grow(g, "akari", 40, 1)
    full = g.settle()
    g.accept_request("rei1")
    grow(g, "rei", 30, 0)
    partial = g.settle()

    loaded = game.load_game(tmp_path, definitions=sample())

    assert loaded.money == 400
    assert loaded.current_contract() is None
    assert loaded.finished == {"akari1": full, "rei1": partial}
    assert [(s.achieved, s.payment) for s in loaded.finished.values()] == [
        ((True, True), 300),
        ((True, False), 100),
    ]
    assert offer_ids(loaded) == ["akari2", "mio1"]


def test_満了日の更新後に再開しても精算と回復と後続の解放が重複しない(
    tmp_path: Path,
):
    g = game.new_game(sample(), tmp_path)
    g.accept_request("akari1")
    g.next_day()
    g.next_day()
    grow(g, "akari", 40, 1)
    g.update_person(g.people["akari"].character, 10)
    g.start_session()
    g.finish_session()
    g.update_person(g.people["rei"].character, 10)
    result = g.next_day()

    loaded = game.load_game(tmp_path, definitions=sample())

    assert result
    assert (loaded.day, loaded.money, loaded.session_done) == (4, 300, False)
    assert loaded.current_contract() is None
    assert loaded.finished == {"akari1": result}
    assert offer_ids(loaded) == ["akari2", "rei1", "mio1"]
    # 当日に育成したアカリは+20、休養したレイは+50。
    assert loaded.people["akari"].stamina == 30
    assert loaded.people["rei"].stamina == 60

    # 次の日付更新では精算も解放も起こらず、1日分だけ回復する。
    assert loaded.next_day() is None
    again = game.load_game(tmp_path, definitions=sample())
    assert (again.day, again.money) == (5, 300)
    assert offer_ids(again) == ["akari2", "rei1", "mio1"]
    assert again.people["akari"].stamina == 80
    assert again.people["rei"].stamina == 110
    again.accept_request("akari2")


def test_手動10枠と自動枠は互いに上書きしない(tmp_path: Path):
    g = game.new_game(sample(), tmp_path)
    for slot in range(1, 11):
        g.save(slot)
        g.next_day()

    days = [
        game.load_game(tmp_path, slot, definitions=sample()).day
        for slot in range(1, 11)
    ]
    assert days == list(range(1, 11))
    assert game.load_game(tmp_path, definitions=sample()).day == 11

    loaded = game.load_game(tmp_path, 3, definitions=sample())
    assert game.load_game(tmp_path, definitions=sample()).day == 11
    loaded.next_day()
    assert game.load_game(tmp_path, definitions=sample()).day == 4
    assert game.load_game(tmp_path, 3, definitions=sample()).day == 3


@pytest.mark.parametrize("slot", [0, 11])
def test_範囲外の手動枠は保存もロードもできない(tmp_path: Path, slot: int):
    g = game.new_game(sample(), tmp_path)
    with pytest.raises(ValueError, match="1〜10"):
        g.save(slot)
    with pytest.raises(ValueError, match="1〜10"):
        game.load_game(tmp_path, slot, definitions=sample())
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("slot", ["auto", 1])
def test_空の枠はロードできない(tmp_path: Path, slot):
    with pytest.raises(ValueError, match="保存データがありません"):
        game.load_game(tmp_path, slot, definitions=sample())


def test_セッション進行中は手動保存できない(tmp_path: Path):
    g = game.new_game(sample(), tmp_path)
    g.accept_request("akari1")
    g.start_session()
    with pytest.raises(ValueError, match="進行中"):
        g.save(1)
    g.finish_session()
    g.save(1)
    assert game.load_game(tmp_path, 1, definitions=sample()).session_done


def accept(g: game.Game) -> None:
    g.accept_request("akari1")


def play_then_finish(g: game.Game) -> None:
    if g.session is None:
        g.start_session().play_turn("会話")
    g.finish_session()


@pytest.mark.parametrize(
    ("prepare", "operate"),
    [
        ([], accept),
        ([accept], play_then_finish),
        ([accept], game.Game.settle),
        ([accept, game.Game.next_day, game.Game.next_day], game.Game.next_day),
    ],
    ids=["受注", "セッション終了", "精算", "満了日の更新"],
)
def test_自動保存に失敗した操作は取り消され再試行できる(
    tmp_path: Path, prepare, operate
):
    def state(g: game.Game):
        return (
            g.day,
            g.money,
            g.session_done,
            g.current_contract(),
            dict(g.people),
            dict(g.finished),
        )

    save_dir = tmp_path / "saves"
    g = game.new_game(sample(), save_dir)
    for step in prepare:
        step(g)
    grow(g, "akari", 40, 1)
    before = state(g)

    # 保存先と同名のファイルを置き、書き込みを失敗させる。
    g.save_dir = tmp_path / "blocked"
    g.save_dir.write_text("", encoding="utf8")
    with pytest.raises(OSError):
        operate(g)
    assert state(g) == before

    g.save_dir = save_dir
    operate(g)
    assert state(g) != before
    assert state(game.load_game(save_dir, definitions=sample())) == state(g)


def test_進行を保存しても同じ場所の旧ファイルは変わらない(tmp_path: Path):
    old = tmp_path / "save.json"
    old.write_bytes(b'{"name": "old"}')
    g = game.new_game(sample(), tmp_path)
    g.accept_request("akari1")
    g.save(1)
    g.start_session()
    g.finish_session()
    g.settle()
    g.next_day()
    game.load_game(tmp_path, 1, definitions=sample())
    assert old.read_bytes() == b'{"name": "old"}'


def _rewrite_auto(save_dir: Path, change) -> None:
    path = save_dir / "auto.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def _settled_akari(tmp_path: Path) -> None:
    """アカリの依頼1を精算し、レイの依頼1を受注した自動枠を作る。"""
    g = game.new_game(sample(), tmp_path)
    g.accept_request("akari1")
    g.settle()
    g.accept_request("rei1")


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (lambda d: d.update(active="gone1"), "依頼 gone1 がありません"),
        (
            lambda d: d["finished"].update(gone2={"achieved": [], "payment": 0}),
            "依頼 gone2 がありません",
        ),
        (
            lambda d: d["people"].update(nobody=d["people"]["akari"]),
            "人物 nobody がいません",
        ),
        (lambda d: d.pop("money"), "保存データの形式が正しくありません"),
        (
            lambda d: d["people"]["akari"].update(experience=3),
            "保存データの形式が正しくありません",
        ),
    ],
)
def test_今の定義と合わないか形式の違う保存データは理由とともに読み込めない(
    tmp_path: Path, change, reason
):
    _settled_akari(tmp_path)
    _rewrite_auto(tmp_path, change)

    with pytest.raises(game.SaveIncompatible) as error:
        game.load_game(tmp_path, definitions=sample())

    assert error.value.reason == reason


def test_JSONとして読めない保存データは読み込めない(tmp_path: Path):
    (tmp_path / "slot3.json").write_text("{壊れている", encoding="utf-8")

    with pytest.raises(game.SaveIncompatible) as error:
        game.load_game(tmp_path, 3, definitions=sample())

    assert error.value.reason == "保存データを読めません"
