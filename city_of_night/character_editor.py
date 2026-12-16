"""制作者がWeb版から人物を書き、下書きにするための処理。"""

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .game import CharacterDefinition

# 経験の種類。キャラクターファイルの experience の並び
EXPERIENCES = ("B", "C", "V", "A", "M")
# 人物IDの形式。ファイル名とURLに使うため、大文字と小文字の違いで衝突しない形に限る
ID_PATTERN = re.compile(r"[a-z][a-z0-9_]{0,31}")


@dataclass(frozen=True)
class CharacterText:
    """入力中の人物。数値の項目も入力した文字列のまま持つ。

    disabled はこの人物の依頼を新規受注の候補から外す（無効にする）かどうか。
    """

    name: str = ""
    age: str = ""
    job: str = ""
    intro: str = ""
    affection: str = ""
    experience: tuple[str, ...] = ("",) * len(EXPERIENCES)
    max_stamina: str = ""
    disabled: bool = False


def _number(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


def character_text(definition: CharacterDefinition) -> CharacterText:
    """読み込み済みの人物を入力欄の値にする。"""
    profile = definition.profile
    return CharacterText(
        profile.name,
        str(profile.age),
        profile.job,
        profile.intro,
        _number(definition.affection),
        tuple(_number(definition.experience.get(e, 0)) for e in EXPERIENCES),
        str(definition.max_stamina),
        definition.disabled,
    )


def parse_character_form(form: Mapping[str, str]) -> CharacterText:
    """編集画面の入力欄の値を人物にする。数値の項目は前後の空白を除く。"""
    return CharacterText(
        form.get("name", ""),
        form.get("age", "").strip(),
        form.get("job", ""),
        form.get("intro", ""),
        form.get("affection", "").strip(),
        tuple(form.get(f"exp-{e}", "").strip() for e in EXPERIENCES),
        form.get("max_stamina", "").strip(),
        "disabled" in form,
    )


def id_problem(character_id: str, taken: set[str]) -> str | None:
    """新しい人物のIDとして使えない理由。taken は登録済みと下書きのID。"""
    if not ID_PATTERN.fullmatch(character_id):
        return "IDは英小文字で始め、英小文字・数字・_の32文字以内にしてください"
    if character_id in taken:
        return f"ID {character_id} はすでに使われています"
    return None


def character_json(text: CharacterText) -> dict[str, Any]:
    """下書きの記録に使う形。"""
    return {
        "name": text.name,
        "age": text.age,
        "job": text.job,
        "intro": text.intro,
        "affection": text.affection,
        "experience": dict(zip(EXPERIENCES, text.experience, strict=True)),
        "max_stamina": text.max_stamina,
        "disabled": text.disabled,
    }


def character_from_json(data: Mapping[str, Any]) -> CharacterText:
    return CharacterText(
        data["name"],
        data["age"],
        data["job"],
        data["intro"],
        data["affection"],
        tuple(data["experience"][e] for e in EXPERIENCES),
        data["max_stamina"],
        # 無効化を加える前（#82）の下書きにはない
        data.get("disabled", False),
    )


def _finite(text: str) -> float | None:
    """有限の数値として読めれば返す。"""
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def _integer(text: str) -> int | None:
    try:
        return int(text)
    except ValueError:
        return None


def character_problems(text: CharacterText) -> list[str]:
    """ゲームに反映できない理由を入力欄の順に返す。"""
    problems = []
    if not text.name.strip():
        problems.append("名前を入力してください")
    if _integer(text.age) is None:
        problems.append("年齢が整数ではありません")
    if not text.job.strip():
        problems.append("職業を入力してください")
    if not text.intro.strip():
        problems.append("紹介文を入力してください")
    affection = _finite(text.affection)
    if affection is None:
        problems.append("初期好感度が数値ではありません")
    elif not -100 <= affection <= 100:
        problems.append("初期好感度は-100以上100以下にしてください")
    for name, value in zip(EXPERIENCES, text.experience, strict=True):
        experience = _finite(value)
        if experience is None:
            problems.append(f"{name}経験が数値ではありません")
        elif experience < 0:
            problems.append(f"{name}経験は0以上にしてください")
    stamina = _integer(text.max_stamina)
    if stamina is None:
        problems.append("最大体力が整数ではありません")
    elif stamina < 1:
        problems.append("最大体力は1以上にしてください")
    return problems
