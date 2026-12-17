"""台詞の読み込みと、条件の優先順による候補の選択。"""

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

_ABILITY_PARTS = "BCVAM"
# セッション開始時の永続状態の値の判定項目
START_ITEMS = ("affection", *(f"ability.{part}" for part in _ABILITY_PARTS))
# 口上を選ぶ直前のセッション状態の値の判定項目
SESSION_ITEMS = (
    "mood",
    "stamina",
    "lubrication",
    *(f"pleasure.{part}" for part in _ABILITY_PARTS),
)
ITEMS = START_ITEMS + SESSION_ITEMS


@dataclass(frozen=True)
class Condition:
    """判定項目の値が min 以上かつ max 以下なら一致する。省略した側は制限しない。"""

    item: str
    min: float | None = None
    max: float | None = None

    def matches(self, values: Mapping[str, float]) -> bool:
        """values は判定項目 → 値。値のない判定項目の条件は一致しない。"""
        value = values.get(self.item)
        if value is None:
            return False
        return (self.min is None or value >= self.min) and (
            self.max is None or value <= self.max
        )


@dataclass(frozen=True)
class Rule:
    conditions: tuple[Condition, ...]
    lines: tuple[str, ...]


@dataclass(frozen=True)
class LineTable:
    """上から最初に一致した規則の候補を返し、どれにも一致しなければ通常の台詞を返す。"""

    rules: tuple[Rule, ...]
    default: tuple[str, ...]

    def candidates(self, values: Mapping[str, float]) -> tuple[str, ...]:
        """values は判定項目 → 値。値のない判定項目の条件を持つ規則は飛ばす。"""
        for rule in self.rules:
            if all(c.matches(values) for c in rule.conditions):
                return rule.lines
        return self.default


# コマンドID → 成否 → 台詞表
type Dialogue = Mapping[str, Mapping[str, LineTable]]

# 従来形式の好感度帯・アビリティ段階を、同じ結果になる優先順の条件に置き換える。
_LEGACY = (
    (
        "50_or_more",
        "1_or_more",
        (Condition("affection", 50), Condition("ability.M", 1)),
    ),
    ("50_or_more", "0", (Condition("affection", 50),)),
    ("below_50", "1_or_more", (Condition("ability.M", 1),)),
)


class DialogueFormatError(ValueError):
    """台詞ファイルの形式が正しくない。どのコマンドと成否かをメッセージに含める。"""


def _lines(value: object, where: str) -> tuple[str, ...]:
    if (
        not isinstance(value, list)
        or not value
        or not all(isinstance(line, str) for line in value)
    ):
        raise DialogueFormatError(f"{where}には1件以上の台詞の一覧が必要です。")
    return tuple(value)


def _bound(data: Mapping[str, object], key: str, where: str) -> float | None:
    value = data.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise DialogueFormatError(f"{where}の{key}は数値で指定してください。")
    return value


def _condition(data: object, where: str) -> Condition:
    if not isinstance(data, dict):
        raise DialogueFormatError(f"{where}の条件の形式が正しくありません。")
    item = data.get("item")
    if item not in ITEMS:
        raise DialogueFormatError(f"{where}の判定項目 {item!r} は使えません。")
    low = _bound(data, "min", where)
    high = _bound(data, "max", where)
    if low is None and high is None:
        raise DialogueFormatError(f"{where}の条件には min か max が必要です。")
    return Condition(item, low, high)


def _rule(data: object, where: str) -> Rule:
    if not isinstance(data, dict):
        raise DialogueFormatError(f"{where}の形式が正しくありません。")
    conditions = data.get("conditions", [])
    if not isinstance(conditions, list):
        raise DialogueFormatError(f"{where}の conditions は一覧で指定してください。")
    return Rule(
        tuple(_condition(c, where) for c in conditions),
        _lines(data.get("lines"), where),
    )


def _table(data: object, where: str) -> LineTable:
    if not isinstance(data, dict):
        raise DialogueFormatError(f"{where}の形式が正しくありません。")
    if "default" in data or "rules" in data:
        rules = data.get("rules", [])
        if not isinstance(rules, list):
            raise DialogueFormatError(f"{where}の rules は一覧で指定してください。")
        return LineTable(
            tuple(
                _rule(rule, f"{where}の規則{n}")
                for n, rule in enumerate(rules, start=1)
            ),
            _lines(data.get("default"), f"{where}の default "),
        )
    # 従来形式：好感度帯 → アビリティ段階 → 1件の台詞
    rules = tuple(
        Rule(conditions, (data[band][level],))
        for band, level, conditions in _LEGACY
        if level in data.get(band, {})
    )
    default = data.get("below_50", {}).get("0")
    if not isinstance(default, str):
        raise DialogueFormatError(f"{where}には below_50 の 0 の台詞が必要です。")
    return LineTable(rules, (default,))


def parse_dialogue(data: Mapping[str, Mapping[str, object]]) -> Dialogue:
    """従来形式と、条件・優先順・複数候補を持つ形式のどちらも読み込む。"""
    return MappingProxyType(
        {
            command: MappingProxyType(
                {
                    outcome: _table(table, f"{command} の {outcome} ")
                    for outcome, table in outcomes.items()
                }
            )
            for command, outcomes in data.items()
        }
    )
