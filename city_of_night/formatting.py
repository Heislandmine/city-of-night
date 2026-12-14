from collections.abc import Iterator, Mapping
from decimal import ROUND_HALF_UP, Decimal

from . import Character, TurnDetails, kiss_condition


def number(value: float, places: int = 2) -> str:
    rounded = Decimal(str(value)).quantize(
        Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP
    )
    return format(rounded, "f").rstrip("0").rstrip(".") if rounded else "0"


def signed(value: float, places: int = 2) -> str:
    return ("+" if value > 0 else "") + number(value, places)


def by_part(values: Mapping[str, float], prefix: str = "", places: int = 2) -> str:
    return "  ".join(
        f"{part} {prefix}{number(value, places)}" for part, value in values.items()
    )


def detail_lines(details: TurnDetails) -> list[str]:
    lines = ["【判定と効果】"]
    if details.power is None:
        lines.append("成功条件 常に成功  コマンド実行力・実行難度 なし")
    elif details.kiss_condition is None:
        lines.append("成功条件 好感度30未満のため必ず失敗")
        lines.append(f"コマンド実行力 {number(details.power)}  実行難度 なし")
    else:
        condition = details.kiss_condition
        lines.append(
            f"成功条件 ムード{condition.difficulty}以上かつ好感度{condition.minimum_affection}以上"
        )
        lines.append(
            f"コマンド実行力 {number(details.power)}  実行難度 {condition.difficulty}"
        )
    rejection = "発生なし" if details.rejection is None else number(details.rejection)
    lines.append(f"拒絶感 {rejection}")
    lines.append(f"基本効果量  B 0  C 0  V 0  A 0  M {number(details.base_m, 4)}")
    if details.rejection is None:
        lines.append("快感・経験補正 適用なし")
    else:
        lines.append(
            f"快感補正  ムード・拒絶感 {number(details.mood_multiplier, 4)}"
            f"  潤滑 1  Mアビリティ {number(details.ability_multiplier)}  素質 1"
        )
        lines.append("経験補正  アビリティ 1  素質 1")
    lines.append(
        f"ムード 直接 {number(details.direct_mood)}  間接 {number(details.indirect_mood)}"
    )
    lines.append(f"好感度 直接 {number(details.affection)}  間接 0")
    return lines


def _change(label: str, old: float, new: float, prefix: str = "") -> Iterator[str]:
    if new == old:
        return
    sign = "+" if new > old else ""
    yield (
        f"{label}  {prefix}{number(old)}  {sign}{number(new - old)}  {prefix}{number(new)}"
    )


def result_lines(before: Character, after: Character) -> Iterator[str]:
    yield ("【終了結果】")
    yield ("変更なし" if before == after else "項目  開始時  増減  確定後")
    yield from _change("好感度", before.affection, after.affection)
    for part, value in before.experience.items():
        yield from _change(f"{part}経験", value, after.experience[part])
    yield from _change(
        "Mアビリティ", before.ability_levels["M"], after.ability_levels["M"], "Lv."
    )
    old_condition = kiss_condition(before.affection)
    new_condition = kiss_condition(after.affection)
    if old_condition is not None and new_condition is not None:
        yield from _change(
            "キスの必要ムード", old_condition.difficulty, new_condition.difficulty
        )
