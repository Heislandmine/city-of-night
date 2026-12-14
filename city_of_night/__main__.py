import sys
from argparse import ArgumentParser
from collections.abc import Mapping
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from . import (
    ActionRecord,
    Character,
    Session,
    TurnDetails,
    kiss_condition,
    start_session,
)

SAVE_PATH = Path("save.json")


def _action_label(action: ActionRecord) -> str:
    return f"{action.name} {'成功' if action.success else '失敗'}"


def _number(value: float, places: int = 2) -> str:
    rounded = Decimal(str(value)).quantize(
        Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP
    )
    return format(rounded, "f").rstrip("0").rstrip(".") if rounded else "0"


def _by_part(values: Mapping[str, float], prefix: str = "", places: int = 2) -> str:
    return "  ".join(
        f"{part} {prefix}{_number(value, places)}" for part, value in values.items()
    )


def _show_session(session: Session) -> None:
    character = session.character
    print(f"{character.name}  {len(session.history) + 1}ターン目")
    print("\n【永続状態】")
    print("好感度", _number(character.affection))
    print("経験 ", _by_part(character.experience))
    print("アビリティ ", _by_part(character.ability_levels, "Lv."))
    print("\n【セッション状態】")
    print(f"ムード {_number(session.mood)}  潤滑 {_number(session.lubrication, 4)}")
    print("累積快感 ", _by_part(session.pleasure, places=4))
    print("行動履歴", " → ".join(map(_action_label, session.history)) or "なし")
    print("\n【セッション成果】")
    change = session.results.affection_change
    print("好感度増減量", ("+" if change > 0 else "") + _number(change))
    print("獲得経験 ", _by_part(session.results.gained_experience))
    print("\n【装着・環境】" + "  ".join(session.switches))
    print("【コマンド】")
    print("  ".join(session.commands))
    if session.history:
        print("【操作】終了")


def _show_change(label: str, old: float, new: float, prefix: str = "") -> None:
    if new == old:
        return
    sign = "+" if new > old else ""
    print(
        f"{label}  {prefix}{_number(old)}  {sign}{_number(new - old)}  {prefix}{_number(new)}"
    )


def _show_result(before: Character, after: Character) -> None:
    print("【終了結果】")
    print("変更なし" if before == after else "項目  開始時  増減  確定後")
    _show_change("好感度", before.affection, after.affection)
    for part, value in before.experience.items():
        _show_change(f"{part}経験", value, after.experience[part])
    _show_change(
        "Mアビリティ", before.ability_levels["M"], after.ability_levels["M"], "Lv."
    )
    old_condition = kiss_condition(before.affection)
    new_condition = kiss_condition(after.affection)
    if old_condition is not None and new_condition is not None:
        _show_change(
            "キスの必要ムード", old_condition.difficulty, new_condition.difficulty
        )
    print("【操作】再開始  ゲーム終了")


def _show_details(details: TurnDetails) -> None:
    print("【判定と効果】")
    if details.power is None:
        print("成功条件 常に成功  コマンド実行力・実行難度 なし")
    elif details.kiss_condition is None:
        print("成功条件 好感度30未満のため必ず失敗")
        print(f"コマンド実行力 {_number(details.power)}  実行難度 なし")
    else:
        condition = details.kiss_condition
        print(
            f"成功条件 ムード{condition.difficulty}以上かつ好感度{condition.minimum_affection}以上"
        )
        print(
            f"コマンド実行力 {_number(details.power)}  実行難度 {condition.difficulty}"
        )
    print(
        "拒絶感",
        "発生なし" if details.rejection is None else _number(details.rejection),
    )
    print("基本効果量  B 0  C 0  V 0  A 0  M", _number(details.base_m, 4))
    if details.rejection is None:
        print("快感・経験補正 適用なし")
    else:
        print(
            "快感補正  ムード・拒絶感",
            _number(details.mood_multiplier, 4),
            " 潤滑 1  Mアビリティ",
            _number(details.ability_multiplier),
            " 素質 1",
        )
        print("経験補正  アビリティ 1  素質 1")
    print(
        f"ムード 直接 {_number(details.direct_mood)}  間接 {_number(details.indirect_mood)}"
    )
    print(f"好感度 直接 {_number(details.affection)}  間接 0")


def _run_cli(initial_session: Session) -> None:
    session: Session | None = initial_session
    debug = False
    print("コマンド名を入力してください。「デバッグ」で詳細表示を切り替えます。")
    _show_session(session)
    for line in sys.stdin:
        command = line.strip()
        if session is None:
            if command == "ゲーム終了":
                return
            if command == "再開始":
                session = start_session(SAVE_PATH)
                _show_session(session)
            else:
                print("「再開始」または「ゲーム終了」を入力してください。")
            continue
        if command == "デバッグ":
            debug = not debug
            print("デバッグ表示", "オン" if debug else "オフ")
            continue
        try:
            if command == "終了":
                after = session.finish()
                _show_result(session.character, after)
                session = None
                continue
            response = session.play_turn(command)
        except ValueError as error:
            print(error, "もう一度入力してください。")
            continue
        for auto in response.automatic:
            print(f"【自動】{auto.name}")
            print(auto.line)
            if debug:
                print("ムード", _number(auto.mood_after))
        print(_action_label(response.action))
        print(response.line)
        if debug:
            _show_details(response.details)
        _show_session(session)


def main(argv: list[str] | None = None) -> None:
    parser = ArgumentParser(prog="city_of_night")
    parser.add_argument("--cli", action="store_true", help="開発用CLIで起動する")
    args = parser.parse_args(argv)
    session = start_session(SAVE_PATH)
    if args.cli:
        _run_cli(session)
        return

    from .tui import CityOfNight

    CityOfNight(session).run()


if __name__ == "__main__":
    main()
