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
