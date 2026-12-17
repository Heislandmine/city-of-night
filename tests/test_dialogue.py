import json
import shutil
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from city_of_night import Session, start_session
from city_of_night.game import load_definitions
from city_of_night.web import create_app

from .content import SAMPLE

LOVE = (
    "「あなたといると、時間が止まればいいのにって思う」",
    "「ねえ、もっと近くにいてもいい？」",
)


def picking(index: int, seen: list[tuple[str, ...]]):
    """候補を seen に記録し、指定した順番の候補を選ぶ抽選関数。"""

    def choose(lines: Sequence[str]) -> str:
        seen.append(tuple(lines))
        return lines[index]

    return choose


def session_at(affection: float, choose: Callable[[Sequence[str]], str]) -> Session:
    session = start_session(SAMPLE)
    session.character = replace(session.character, affection=affection)
    session.choose_line = choose
    return session


def test_サンプルの会話成功は好感度80以上で専用の候補から各候補を選べる():
    seen: list[tuple[str, ...]] = []
    for index, line in enumerate(LOVE):
        session = session_at(80, choose=picking(index, seen))
        assert session.play_turn("会話").line == line
    assert seen == [LOVE, LOVE]


def content_with(tmp_path: Path, talk_success: object) -> Path:
    """サンプルの一時コピーで、アカリの会話成功の台詞だけを差し替える。"""
    directory = tmp_path / "content"
    shutil.copytree(SAMPLE, directory)
    path = directory / "dialogue" / "akari.json"
    dialogue = json.loads(path.read_text(encoding="utf-8"))
    dialogue["talk"]["success"] = talk_success
    path.write_text(json.dumps(dialogue, ensure_ascii=False), encoding="utf-8")
    return directory


def talk_line(directory: Path, affection: float, m_level: int = 0) -> str:
    session = start_session(directory)
    levels = dict(session.character.ability_levels, M=m_level)
    session.character = replace(
        session.character, affection=affection, ability_levels=levels
    )
    return session.play_turn("会話").line


AT_80 = {"conditions": [{"item": "affection", "min": 80}], "lines": ["「80以上」"]}
AT_50 = {"conditions": [{"item": "affection", "min": 50}], "lines": ["「50以上」"]}


@pytest.mark.parametrize(
    ("affection", "line"),
    [(49, "「通常」"), (50, "「50以上」"), (79, "「50以上」"), (80, "「80以上」")],
)
def test_上にある条件を優先し該当がなければ通常の台詞を使う(
    tmp_path: Path, affection, line
):
    directory = content_with(
        tmp_path, {"rules": [AT_80, AT_50], "default": ["「通常」"]}
    )
    assert talk_line(directory, affection) == line


@pytest.mark.parametrize(
    ("affection", "line"), [(49, "「通常」"), (80, "「50以上」"), (100, "「50以上」")]
)
def test_条件の順序を逆にすると先に一致した条件が選ばれる(
    tmp_path: Path, affection, line
):
    directory = content_with(
        tmp_path, {"rules": [AT_50, AT_80], "default": ["「通常」"]}
    )
    assert talk_line(directory, affection) == line


@pytest.mark.parametrize(
    ("m_level", "line"),
    [(0, "「通常」"), (1, "「1〜2」"), (2, "「1〜2」"), (3, "「通常」")],
)
def test_アビリティの条件は下限と上限を含む(tmp_path: Path, m_level, line):
    rule = {
        "conditions": [{"item": "ability.M", "min": 1, "max": 2}],
        "lines": ["「1〜2」"],
    }
    directory = content_with(tmp_path, {"rules": [rule], "default": ["「通常」"]})
    assert talk_line(directory, 30, m_level) == line


def test_Web版は口上を1度だけ抽選し再表示やログの閲覧で抽選し直さない(
    tmp_path: Path,
):
    drawn: list[tuple[str, ...]] = []

    def choose(lines: Sequence[str]) -> str:
        drawn.append(tuple(lines))
        return f"「抽選{len(drawn)}」"

    client = TestClient(create_app(tmp_path, SAMPLE, choose_line=choose))
    client.post("/new")
    client.post("/accept/akari1")
    client.post("/session/start")
    assert "「抽選1」" in client.post("/session/action/talk").text

    for _ in range(2):
        page = client.get("/").text
        assert "「抽選1」" in page
        assert "「抽選2」" not in page
    assert drawn == [("「ふふっ、そうなんだ」",)]


@pytest.mark.parametrize(
    "talk_success",
    [
        pytest.param({"rules": [AT_80]}, id="通常の台詞がない"),
        pytest.param({"rules": [AT_80], "default": []}, id="通常の台詞が空"),
        pytest.param(
            {"rules": [{"conditions": [], "lines": []}], "default": ["「通常」"]},
            id="候補が空",
        ),
        pytest.param(
            {
                "rules": [
                    {"conditions": [{"item": "turn", "min": 1}], "lines": ["「」"]}
                ],
                "default": ["「通常」"],
            },
            id="使えない判定項目",
        ),
        pytest.param(
            {
                "rules": [{"conditions": [{"item": "affection"}], "lines": ["「」"]}],
                "default": ["「通常」"],
            },
            id="下限も上限もない",
        ),
        pytest.param(
            {
                "rules": [
                    {
                        "conditions": [{"item": "affection", "min": "80"}],
                        "lines": ["「」"],
                    }
                ],
                "default": ["「通常」"],
            },
            id="数値でない",
        ),
        pytest.param({"50_or_more": {"0": "「」"}}, id="従来形式で通常の台詞がない"),
    ],
)
def test_形式の誤った台詞は読み込み時に理由を示して失敗する(
    tmp_path: Path, talk_success
):
    directory = content_with(tmp_path, talk_success)
    with pytest.raises(ValueError, match="talk の success"):
        load_definitions(directory)


def _rule(item: str, low: float | None = None, high: float | None = None) -> dict:
    condition: dict[str, object] = {"item": item}
    if low is not None:
        condition["min"] = low
    if high is not None:
        condition["max"] = high
    return {"conditions": [condition], "lines": [f"「{item}」"]}


@pytest.mark.parametrize(("threshold", "line"), [(60, "「mood」"), (61, "「通常」")])
def test_ムードの条件は会話の効果を反映した後の値で判定する(
    tmp_path: Path, threshold, line
):
    # 開始時のムード20に会話のムード+40を反映した60で判定する
    directory = content_with(
        tmp_path, {"rules": [_rule("mood", threshold)], "default": ["「通常」"]}
    )
    assert talk_line(directory, 30) == line


def kiss_line(tmp_path: Path, kiss_success: object) -> str:
    """会話でムードを60にしてから、差し替えたキスの成功の台詞で口上を選ぶ。"""
    directory = content_with(tmp_path, {"default": ["「通常」"]})
    path = directory / "dialogue" / "akari.json"
    dialogue = json.loads(path.read_text(encoding="utf-8"))
    dialogue["kiss"]["success"] = kiss_success
    path.write_text(json.dumps(dialogue, ensure_ascii=False), encoding="utf-8")
    session = start_session(directory)
    session.play_turn("会話")
    response = session.play_turn("キス")
    assert response.action.success
    return response.line


@pytest.mark.parametrize(
    ("rule", "line"),
    [
        # キスのMの快感 0.05 × 補正倍率 (1+(60−50)/100)=1.1 → 0.055
        (_rule("pleasure.M", 0.05), "「pleasure.M」"),
        (_rule("pleasure.M", 0.06), "「通常」"),
        (_rule("pleasure.B", 0.01), "「通常」"),
        # 潤滑は快感の合計 0.055 × 0.5 → 0.0275
        (_rule("lubrication", 0.027), "「lubrication」"),
        (_rule("lubrication", None, 0.027), "「通常」"),
    ],
)
def test_潤滑と累積快感の条件はキスの効果を反映した後の値で判定する(
    tmp_path: Path, rule, line
):
    assert kiss_line(tmp_path, {"rules": [rule], "default": ["「通常」"]}) == line


def stamina_session(directory: Path) -> Session:
    from city_of_night import game

    g = game.new_game(game.load_definitions(directory))
    g.accept_request("akari1")
    return g.start_session()


@pytest.mark.parametrize(("offset", "line"), [(-5, "「stamina」"), (-6, "「通常」")])
def test_ユーザー指定のアクションでも体力の条件は増減を反映した後の値で判定する(
    tmp_path: Path, offset, line
):
    directory = content_with(tmp_path, {"default": ["「通常」"]})
    before = stamina_session(directory).stamina
    assert before is not None
    # 会話は体力 −5。増減後の値を上限とする規則だけが一致する
    directory = content_with(
        tmp_path / "rule",
        {"rules": [_rule("stamina", None, before + offset)], "default": ["「通常」"]},
    )
    session = stamina_session(directory)
    assert session.play_turn("会話").line == line
    assert session.stamina == before - 5


@pytest.mark.parametrize(
    "rule", [_rule("stamina", None, 1000), _rule("stamina", -1000)]
)
def test_体力のない単体セッションでは体力の条件を持つ規則を選ばない(
    tmp_path: Path, rule
):
    directory = content_with(tmp_path, {"rules": [rule], "default": ["「通常」"]})
    session = start_session(directory)
    assert session.stamina is None
    assert session.play_turn("会話").line == "「通常」"


@pytest.mark.parametrize(("offset", "line"), [(-1, "「stamina」"), (-2, "「通常」")])
def test_自動実行の体力の条件は増減を反映した後の値で判定する(
    tmp_path: Path, offset, line
):
    directory = content_with(tmp_path, {"default": ["「通常」"]})
    session = stamina_session(directory)
    before = session.stamina
    assert before is not None
    path = directory / "dialogue" / "akari.json"
    dialogue = json.loads(path.read_text(encoding="utf-8"))
    # 香水の自動実行は体力 −1
    dialogue["perfume"] = {
        "success": {
            "rules": [_rule("stamina", None, before + offset)],
            "default": ["「通常」"],
        }
    }
    path.write_text(json.dumps(dialogue, ensure_ascii=False), encoding="utf-8")
    session = stamina_session(directory)
    session.play_turn("香水装着")
    assert session.stamina == before
    assert session.play_turn("会話").automatic[0].line == line
