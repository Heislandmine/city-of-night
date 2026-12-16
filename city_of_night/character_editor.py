"""制作者がWeb版からキャラクターを編集・追加するための入力欄の値と検証。"""

import math
import re
from collections.abc import Collection, Mapping
from dataclasses import asdict, dataclass
from typing import Any

from .game import CharacterDefinition

PARTS = "BCVAM"


@dataclass(frozen=True)
class CharacterText:
    """入力中のキャラクター。数値も入力した文字列のまま持つ。experience は B・C・V・A・M の順。"""

    name: str = ""
    age: str = ""
    job: str = ""
    intro: str = ""
    affection: str = ""
    experience: tuple[str, ...] = ("",) * len(PARTS)
    max_stamina: str = ""


# 新しい人物の入力欄の初期値。数値はサンプルの人物と同じ値から書き始められるようにする
NEW_CHARACTER = CharacterText(
    affection="0", experience=("0",) * len(PARTS), max_stamina="100"
)


def _number(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


def character_text(definition: CharacterDefinition) -> CharacterText:
    """読み込み済みのキャラクターを入力欄の値にする。"""
    profile = definition.profile
    return CharacterText(
        profile.name,
        str(profile.age),
        profile.job,
        profile.intro,
        _number(definition.affection),
        tuple(_number(definition.experience[part]) for part in PARTS),
        str(definition.max_stamina),
    )


def parse_character_form(form: Mapping[str, str]) -> CharacterText:
    """編集画面の入力欄の値をキャラクターにする。数値の欄は前後の空白を除く。"""
    return CharacterText(
        form.get("name", ""),
        form.get("age", "").strip(),
        form.get("job", ""),
        form.get("intro", ""),
        form.get("affection", "").strip(),
        tuple(form.get(f"exp-{part}", "").strip() for part in PARTS),
        form.get("max_stamina", "").strip(),
    )


def character_json(text: CharacterText) -> dict[str, Any]:
    """下書きに記録する形。"""
    return asdict(text) | {"experience": list(text.experience)}


def character_from_json(data: Mapping[str, Any]) -> CharacterText:
    return CharacterText(**{**data, "experience": tuple(data["experience"])})


def _value(text: str) -> float | None:
    """有限の数値として読めれば返す。"""
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def _integer(text: str, minimum: int) -> bool:
    value = _value(text)
    return value is not None and value.is_integer() and value >= minimum


def character_problems(text: CharacterText) -> list[str]:
    """ゲームに反映できない理由を、入力欄の並び順に返す。"""
    problems = []
    if not text.name.strip():
        problems.append("名前を入力してください")
    if not _integer(text.age, 0):
        problems.append("年齢は0以上の整数で入力してください")
    if not text.job.strip():
        problems.append("職業を入力してください")
    if not text.intro.strip():
        problems.append("紹介文を入力してください")
    affection = _value(text.affection)
    if affection is None or not -100 <= affection <= 100:
        problems.append("初期好感度は-100〜100の数値で入力してください")
    for part, experience in zip(PARTS, text.experience, strict=True):
        value = _value(experience)
        if value is None or value < 0:
            problems.append(f"{part}経験は0以上の数値で入力してください")
    if not _integer(text.max_stamina, 1):
        problems.append("最大体力は1以上の整数で入力してください")
    return problems


_ID = re.compile(r"[a-z][a-z0-9_]{0,31}")


def id_problems(character_id: str, taken: Collection[str]) -> list[str]:
    """新しい人物のIDとして使えない理由。taken は登録済みと下書きの人物のID。"""
    if not character_id:
        return ["IDを入力してください"]
    if not _ID.fullmatch(character_id):
        return ["IDは英小文字で始め、英小文字・数字・_の32文字以内にしてください"]
    if character_id in taken:
        return [f"ID {character_id} はすでに使われています"]
    return []


def suggest_id(taken: Collection[str]) -> str:
    """使われていない最小の番号で「chara1」のようなIDを作る。"""
    n = 1
    while f"chara{n}" in taken:
        n += 1
    return f"chara{n}"


def _content_number(text: str) -> int | float:
    value = float(text)
    return int(value) if value.is_integer() else value


def content_character(
    text: CharacterText, base: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """完成したキャラクターを人物ファイルの形式にする。base の無関係な項目は残す。"""
    base = base or {}
    profile = base.get("profile", {})
    experience = base.get("experience", {})
    return {
        **base,
        "profile": {
            **profile,
            "name": text.name,
            "age": int(float(text.age)),
            "job": text.job,
            "intro": text.intro,
        },
        "affection": _content_number(text.affection),
        "experience": {
            **experience,
            **{
                part: _content_number(value)
                for part, value in zip(PARTS, text.experience, strict=True)
            },
        },
        "max_stamina": int(float(text.max_stamina)),
    }


def file_character(data: object) -> CharacterText | None:
    """人物ファイルのJSONを入力欄の値にする。読めなければ None。"""
    if not isinstance(data, dict):
        return None
    try:
        profile = data["profile"]
        return CharacterText(
            profile["name"],
            str(profile["age"]),
            profile["job"],
            profile["intro"],
            _number(data["affection"]),
            tuple(_number(data["experience"][part]) for part in PARTS),
            str(data["max_stamina"]),
        )
    except KeyError, TypeError, ValueError:
        return None
