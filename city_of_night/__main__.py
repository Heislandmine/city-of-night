from collections.abc import Mapping

from . import start_session


def _by_part(values: Mapping[str, float], prefix: str = "") -> str:
    return "  ".join(f"{part} {prefix}{value:g}" for part, value in values.items())


def main() -> None:
    session = start_session()
    character = session.character
    print(f"{character.name}  {len(session.history) + 1}ターン目")
    print("\n【永続状態】")
    print(f"好感度 {character.affection:g}")
    print("経験 ", _by_part(character.experience))
    print("アビリティ ", _by_part(character.ability_levels, "Lv."))
    print("\n【セッション状態】")
    print(f"ムード {session.mood:g}  潤滑 {session.lubrication:g}")
    print("累積快感 ", _by_part(session.pleasure))
    print("行動履歴", session.history or "なし")
    print("\n【セッション成果】")
    print(f"好感度増減量 {session.results.affection_change:g}")
    print("獲得経験 ", _by_part(session.results.gained_experience))
    print("\n【コマンド】")
    print("  ".join(session.commands))


if __name__ == "__main__":
    main()
