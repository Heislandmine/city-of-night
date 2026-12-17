"""コンテンツの commands.json に書くコマンドの定義の読み込み。"""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

PARTS = "BCVAM"
CATEGORIES = ("basic", "item", "environment")


class CommandFormatError(ValueError):
    """コマンドの定義がない、または形式が正しくない。どのコマンドの何かを含める。"""


@dataclass(frozen=True)
class Tier:
    """開始時の好感度が minimum_affection 以上なら、実行難度を difficulty にする。"""

    minimum_affection: float
    difficulty: float


@dataclass(frozen=True)
class CommandDefinition:
    command_id: str
    name: str
    category: str
    # None は常に成功。段階は上から順に判定する
    tiers: tuple[Tier, ...] | None = None
    effects: Mapping[str, float] = field(
        default_factory=lambda: MappingProxyType(dict.fromkeys(PARTS, 0.0))
    )
    mood: float = 0
    affection: float = 0
    # 正は回復、負は消費
    stamina: int = 0
    # 成否 → 台詞表がない人物で使う口上の候補
    fixed_lines: Mapping[str, tuple[str, ...]] = field(
        default_factory=lambda: MappingProxyType({})
    )
    disabled: bool = False

    @property
    def outcomes(self) -> tuple[str, ...]:
        """起こりうる成否。段階の判定を持つコマンドだけ失敗しうる。"""
        return ("success",) if self.tiers is None else ("success", "failure")

    def tier(self, affection: float) -> Tier | None:
        """開始時の好感度で決まる段階。どの段階にも届かなければ None。"""
        for tier in self.tiers or ():
            if affection >= tier.minimum_affection:
                return tier
        return None


_ID_PATTERN = re.compile(r"[a-z][a-z0-9_]{0,31}")
_CATEGORY_NAMES = {"basic": "基本", "item": "装着", "environment": "環境"}
# メニューの番号帯の幅
MAX_PER_CATEGORY = 10


def _number(data: Mapping[str, Any], key: str, where: str) -> float:
    value = data.get(key, 0)
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise CommandFormatError(f"{where}の {key} は数値で指定してください。")
    return value


def _tiers(data: Mapping[str, Any], where: str) -> tuple[Tier, ...] | None:
    if "tiers" not in data:
        return None
    tiers = data["tiers"]
    if data.get("category") != "basic":
        raise CommandFormatError(
            f"{where}の段階の判定は基本のコマンドにだけ指定できます。"
        )
    if not isinstance(tiers, list) or not tiers:
        raise CommandFormatError(f"{where}の段階は1件以上の一覧で指定してください。")
    result = []
    for tier in tiers:
        if not isinstance(tier, dict) or set(tier) != {"min_affection", "difficulty"}:
            raise CommandFormatError(
                f"{where}の段階には min_affection と difficulty を指定してください。"
            )
        result.append(
            Tier(
                _number(tier, "min_affection", f"{where}の段階"),
                _number(tier, "difficulty", f"{where}の段階"),
            )
        )
    return tuple(result)


def _effects(data: Mapping[str, Any], where: str) -> dict[str, float]:
    effects = data.get("effects", {})
    if not isinstance(effects, dict) or not set(effects) <= set(PARTS):
        raise CommandFormatError(
            f"{where}の効果量は部位（{'・'.join(PARTS)}）ごとに指定してください。"
        )
    return dict.fromkeys(PARTS, 0.0) | {
        part: _number(effects, part, f"{where}の効果量") for part in effects
    }


def _fixed_lines(
    data: Mapping[str, Any], outcomes: tuple[str, ...], where: str
) -> dict[str, tuple[str, ...]]:
    fixed = data.get("fixed_lines", {})
    if not isinstance(fixed, dict):
        raise CommandFormatError(f"{where}の固定文は成否ごとに指定してください。")
    result = {}
    for outcome, lines in fixed.items():
        if outcome not in outcomes:
            raise CommandFormatError(
                f"{where}の固定文 {outcome} は起こりえない成否です。"
            )
        if (
            not isinstance(lines, list)
            or not lines
            or not all(isinstance(line, str) and line for line in lines)
        ):
            raise CommandFormatError(
                f"{where}の固定文 {outcome} には1件以上の口上の一覧が必要です。"
            )
        result[outcome] = tuple(lines)
    return result


def _command(command_id: str, data: object) -> CommandDefinition:
    where = f"コマンド {command_id} "
    if not _ID_PATTERN.fullmatch(command_id):
        raise CommandFormatError(
            f"{where}のIDは英小文字で始まる英小文字・数字・_の32文字以内にしてください。"
        )
    if not isinstance(data, dict):
        raise CommandFormatError(f"{where}の形式が正しくありません。")
    name = data.get("name")
    if not isinstance(name, str) or not name.strip():
        raise CommandFormatError(f"{where}の名前を指定してください。")
    category = data.get("category")
    if category not in CATEGORIES:
        raise CommandFormatError(
            f"{where}のカテゴリは {'・'.join(CATEGORIES)} のどれかにしてください。"
        )
    stamina = data.get("stamina", 0)
    if isinstance(stamina, bool) or not isinstance(stamina, int):
        raise CommandFormatError(f"{where}の stamina は整数で指定してください。")
    disabled = data.get("disabled", False)
    if not isinstance(disabled, bool):
        raise CommandFormatError(f"{where}の disabled は真偽値で指定してください。")
    tiers = _tiers(data, where)
    outcomes = ("success",) if tiers is None else ("success", "failure")
    return CommandDefinition(
        command_id,
        name,
        category,
        tiers,
        MappingProxyType(_effects(data, where)),
        _number(data, "mood", where),
        _number(data, "affection", where),
        stamina,
        MappingProxyType(_fixed_lines(data, outcomes, where)),
        disabled,
    )


def parse_commands(data: object) -> Mapping[str, CommandDefinition]:
    """コマンドID → 定義。記載順を保つ。形式の誤りは CommandFormatError。"""
    if not isinstance(data, dict):
        raise CommandFormatError("commands.json はコマンドID → 定義で書いてください。")
    commands = {key: _command(key, row) for key, row in data.items()}
    switch_ids = {
        switch_id: command.command_id
        for command in commands.values()
        for switch_id in switch_names(command)
    }
    for command_id in commands:
        if command_id in switch_ids:
            raise CommandFormatError(
                f"コマンド {command_id} のIDは {switch_ids[command_id]} の"
                "切り替えのコマンドIDと重なっています。"
            )
    shown: set[str] = set()
    for command in commands.values():
        names = [command.name, *switch_names(command).values()]
        for name in names:
            if name in shown:
                raise CommandFormatError(
                    f"コマンド {command.command_id} の表示名 {name} が"
                    "ほかのコマンドと重なっています。"
                )
            shown.add(name)
    for category, title in _CATEGORY_NAMES.items():
        count = sum(command.category == category for command in commands.values())
        if count > MAX_PER_CATEGORY:
            raise CommandFormatError(
                f"{title}のコマンドは{MAX_PER_CATEGORY}件までです（{count}件）。"
            )
    return MappingProxyType(commands)


def switch_names(command: CommandDefinition) -> dict[str, str]:
    """装着・環境のコマンドの切り替えのコマンドID → セッションのボタンと同じ表示名。"""
    if command.category == "item":
        return {
            "equip_" + command.command_id: command.name + "装着",
            "remove_" + command.command_id: command.name + "解除",
        }
    if command.category == "environment":
        return {
            "enable_" + command.command_id: command.name + "オン",
            "disable_" + command.command_id: command.name + "オフ",
        }
    return {}


def command_names(commands: Mapping[str, CommandDefinition]) -> dict[str, str]:
    """台詞表に使うコマンドID → 表示名。無効なコマンドも含める。

    基本コマンド、装着の切り替え、環境の切り替え、自動実行の順に並べる。
    """
    by_category = {
        category: [c for c in commands.values() if c.category == category]
        for category in CATEGORIES
    }
    names = {c.command_id: c.name for c in by_category["basic"]}
    for command in (*by_category["item"], *by_category["environment"]):
        names |= switch_names(command)
    for command in (*by_category["item"], *by_category["environment"]):
        names[command.command_id] = command.name
    return names


def _all_tables(
    commands: Mapping[str, CommandDefinition],
) -> list[tuple[str, str]]:
    tables: list[tuple[str, str]] = []
    for command_id in command_names(commands):
        command = commands.get(command_id)
        outcomes = ("success",) if command is None else command.outcomes
        tables += [(command_id, outcome) for outcome in outcomes]
    return tables


def required_tables(
    commands: Mapping[str, CommandDefinition],
) -> tuple[tuple[str, str], ...]:
    """必要な台詞：固定文を持たないコマンドの、起こりうる成否の台詞表。"""
    return tuple(
        (command_id, outcome)
        for command_id, outcome in _all_tables(commands)
        if command_id in commands and outcome not in commands[command_id].fixed_lines
    )


def game_tables(
    commands: Mapping[str, CommandDefinition],
) -> tuple[tuple[str, str], ...]:
    """ゲームが使う台詞表。必要な台詞を先に、残りを command_names の順に並べる。"""
    required = required_tables(commands)
    return required + tuple(t for t in _all_tables(commands) if t not in required)
