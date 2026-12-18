import sys
from argparse import ArgumentParser
from pathlib import Path

from . import (
    ActionRecord,
    Character,
    Session,
    start_session,
)
from .command_data import CommandFormatError
from .formatting import by_part as _by_part
from .formatting import detail_lines, result_lines
from .formatting import number as _number
from .game import TraitFormatError, load_definitions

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


def _show_result(session: Session, after: Character) -> None:
    for line in result_lines(session.character, after, session.command_definitions):
        print(line)
    print("【操作】再開始  ゲーム終了")


def _run_cli(initial_session: Session, content_dir: Path) -> None:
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
                session = start_session(content_dir, SAVE_PATH)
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
                _show_result(session, after)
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
    parser.add_argument("--web", action="store_true", help="Web版のサーバーを起動する")
    parser.add_argument("--host", default="127.0.0.1", help="Web版の待受アドレス")
    parser.add_argument("--port", type=int, default=8000, help="Web版の待受ポート")
    parser.add_argument(
        "--save-dir", type=Path, default=Path("saves"), help="Web版の保存先"
    )
    parser.add_argument(
        "--draft-dir",
        type=Path,
        default=Path("drafts"),
        help="Web版の台詞の下書きの保存先（コンテンツごとに分けて保存する）",
    )
    parser.add_argument(
        "--root-path", default="", help="Web版の公開パスの接頭辞（例：/city-of-night）"
    )
    parser.add_argument(
        "--content-dir",
        type=Path,
        default=Path("content"),
        help="キャラクター・依頼・台詞の読み込み先（既定：content）",
    )
    args = parser.parse_args(argv)
    content_dir: Path = args.content_dir
    if not content_dir.is_dir():
        parser.error(
            f"コンテンツのディレクトリがありません：{content_dir}。"
            "サンプルで起動するには --content-dir sample_content を指定してください"
        )
    try:
        load_definitions(content_dir)
    except (CommandFormatError, TraitFormatError) as error:
        parser.error(str(error))
    if args.web:
        import uvicorn

        from .web import create_app

        uvicorn.run(
            create_app(
                args.save_dir, content_dir, args.root_path, draft_dir=args.draft_dir
            ),
            host=args.host,
            port=args.port,
        )
        return
    if args.cli:
        _run_cli(start_session(content_dir, SAVE_PATH), content_dir)
        return

    from .tui import CityOfNight

    CityOfNight(SAVE_PATH, content_dir).run()


if __name__ == "__main__":
    main()
