from dataclasses import dataclass

from . import Session

# カテゴリごとの番号帯の先頭。非表示の項目があっても番号を詰めない。
_BANDS = {"基本": 1, "装着": 11, "環境": 21, "その他": 31}
_BASIC_IDS = {"会話": "talk", "キス": "kiss"}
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
    rows: list[tuple[str, str, str]] = [
        ("基本", name, _BASIC_IDS[name]) for name in session.commands
    ]
    for name, switch in session.switches.items():
        if switch.name in session.equipped:
            rows.append(("装着", name, "remove_" + switch.command_id))
        elif name.endswith("装着"):
            rows.append(("装着", name, "equip_" + switch.command_id))
        elif switch.name in session.environment:
            rows.append(("環境", name, "disable_" + switch.command_id))
        else:
            rows.append(("環境", name, "enable_" + switch.command_id))
    rows.append(("その他", "セッション終了", FINISH))
    positions = dict.fromkeys(_BANDS, 0)
    for title, name, action_id in rows:
        number = _BANDS[title] + positions[title]
        positions[title] += 1
        if session.exhausted and action_id != FINISH:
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
