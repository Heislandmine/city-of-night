from dataclasses import dataclass

from . import Session
from .command_data import switch_names

# カテゴリごとの番号帯の先頭。非表示の項目があっても番号を詰めない。
_BANDS = {"基本": 1, "装着": 11, "環境": 21, "その他": 31}
_TITLES = {"basic": "基本", "item": "装着", "environment": "環境"}
FINISH = "finish"


@dataclass(frozen=True)
class MenuItem:
    number: int
    name: str
    action_id: str


@dataclass(frozen=True)
class Category:
    title: str
    items: tuple[MenuItem, ...]


def command_menu(session: Session) -> tuple[Category, ...]:
    """現在実行できるコマンドを固定番号つきでカテゴリ別に返す。

    装着と解除、オンとオフは同じ番号を共有し、action_id で区別する。
    体力が尽きたセッションでは終了だけを返す。
    """
    items: dict[str, list[MenuItem]] = {title: [] for title in _BANDS}
    # (カテゴリ, 表示名, action_id, 表示するか)。無効なコマンドも番号を数える
    rows: list[tuple[str, str, str, bool]] = []
    for command in session.command_definitions.values():
        title = _TITLES[command.category]
        if command.category == "basic":
            name, action_id = command.name, command.command_id
        else:
            (on_id, on_name), (off_id, off_name) = switch_names(command).items()
            active = command.name in (
                session.equipped if command.category == "item" else session.environment
            )
            name, action_id = (off_name, off_id) if active else (on_name, on_id)
        rows.append((title, name, action_id, not command.disabled))
    rows.append(("その他", "セッション終了", FINISH, True))
    positions = dict.fromkeys(_BANDS, 0)
    for title, name, action_id, shown in rows:
        number = _BANDS[title] + positions[title]
        positions[title] += 1
        if not shown or (session.exhausted and action_id != FINISH):
            continue
        items[title].append(MenuItem(number, name, action_id))
    return tuple(Category(title, tuple(rows)) for title, rows in items.items())


def find_item(session: Session, action_id: str) -> MenuItem | None:
    return next(
        (
            item
            for category in command_menu(session)
            for item in category.items
            if item.action_id == action_id
        ),
        None,
    )
