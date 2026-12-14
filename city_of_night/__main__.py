import sys
from argparse import ArgumentParser
from pathlib import Path

from . import (
    ActionRecord,
    Character,
    Session,
    kiss_condition,
    start_session,
)
from .formatting import by_part as _by_part
from .formatting import detail_lines
from .formatting import number as _number

SAVE_PATH = Path("save.json")


def _action_label(action: ActionRecord) -> str:
    return f"{action.name} {'成功' if action.success else '失敗'}"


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
            print(*detail_lines(response.details), sep="\n")
        _show_session(session)


def main(argv: list[str] | None = None) -> None:
    parser = ArgumentParser(prog="city_of_night")
    parser.add_argument("--cli", action="store_true", help="開発用CLIで起動する")
    args = parser.parse_args(argv)
    if args.cli:
        _run_cli(start_session(SAVE_PATH))
        return

    from .tui import CityOfNight

    CityOfNight(SAVE_PATH).run()


if __name__ == "__main__":
    main()
