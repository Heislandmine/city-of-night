from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from . import Character, Session, TurnDetails, kiss_condition


@dataclass(frozen=True)
class Change:
    """増減1項目の表示。direction は増加が up、減少が down、状態の変化は空。"""

    text: str
    direction: str = ""


@dataclass(frozen=True)
class LogEntry:
    """行動ログの1件。口上1件に対応する。"""

    automatic: bool
    command: str
    # 判定のあるコマンドだけ「成功」か「失敗」
    outcome: str | None
    line: str
    changes: tuple[Change, ...] = ()
    # デバッグ表示でだけ見せる判定条件・補正倍率・計算過程
    debug: tuple[str, ...] = ()


@dataclass(frozen=True)
class LogTurn:
    number: int
    entries: tuple[LogEntry, ...]


def _delta(
    label: str, old: float | None, new: float | None, places: int = 2
) -> tuple[Change, ...]:
    if old is None or new is None or old == new:
        return ()
    return (
        Change(f"{label} {signed(new - old, places)}", "up" if new > old else "down"),
    )


def play_logged(session: Session, command: str) -> LogTurn:
    """1ターンを実行し、自動実行から選択行動まで発生順のログを返す。"""
    stamina, mood = session.stamina, session.mood
    lubrication = session.lubrication
    experience = session.results.gained_experience["M"]
    equipped, environment = session.equipped, session.environment.copy()
    response = session.play_turn(command)
    entries: list[LogEntry] = []
    for auto in response.automatic:
        changes = _delta("体力", stamina, auto.stamina_after) + _delta(
            "ムード", mood, auto.mood_after
        )
        debug = (f"実行後のムード {number(auto.mood_after)}",)
        entries.append(LogEntry(True, auto.name, None, auto.line, changes, debug))
        stamina, mood = auto.stamina_after, auto.mood_after
    details = response.details
    changes = (
        _delta("体力", stamina, session.stamina)
        + _delta("ムード", mood, session.mood)
        + _delta("好感度", 0, details.affection)
        + _delta("潤滑", lubrication, session.lubrication, 4)
        + _delta("M快感", 0, details.pleasure_m, 4)
        + _delta("M経験", experience, session.results.gained_experience["M"])
    )
    if equipped != session.equipped:
        changes += (Change("装着 " + ("・".join(session.equipped) or "なし")),)
    if environment != session.environment:
        changes += (
            Change("環境 " + ("・".join(sorted(session.environment)) or "なし")),
        )
    judged = details.power is not None
    outcome = ("成功" if response.action.success else "失敗") if judged else None
    entries.append(
        LogEntry(
            False,
            response.action.name,
            outcome,
            response.line,
            changes,
            tuple(detail_lines(details)),
        )
    )
    return LogTurn(len(session.history), tuple(entries))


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


@dataclass(frozen=True)
class ResultRow:
    """終了結果の1項目。direction は増加が up、減少が down。"""

    label: str
    before: str
    change: str
    after: str
    direction: str


def _change(
    label: str, old: float, new: float, prefix: str = ""
) -> Iterator[ResultRow]:
    if new == old:
        return
    yield ResultRow(
        label,
        f"{prefix}{number(old)}",
        signed(new - old),
        f"{prefix}{number(new)}",
        "up" if new > old else "down",
    )


def result_rows(before: Character, after: Character) -> Iterator[ResultRow]:
    """セッションの終了で変化した項目を、開始時・増減・確定後の値で返す。"""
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


def result_lines(before: Character, after: Character) -> Iterator[str]:
    yield ("【終了結果】")
    yield ("変更なし" if before == after else "項目  開始時  増減  確定後")
    for row in result_rows(before, after):
        yield f"{row.label}  {row.before}  {row.change}  {row.after}"
