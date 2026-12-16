"""制作者がWeb版から台詞を探し、下書きを書くための処理。"""

import json
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path
from threading import Lock

from . import write_json
from .dialogue import ITEMS, Condition, LineTable
from .game import Definitions

COMMANDS = {"talk": "会話", "kiss": "キス"}
OUTCOMES = {"success": "成功", "failure": "失敗"}
# 規則の位置で、どの規則にも一致しないときの通常の台詞を表す値
DEFAULT_RULE = "default"


def _item_name(item: str) -> str:
    if item == "affection":
        return "開始時の好感度"
    return f"{item.removeprefix('ability.')}アビリティ Lv."


# 数値で絞り込む判定項目。URLのクエリでの名前 → 判定項目
VALUE_FILTERS = {item.replace(".", "_"): item for item in ITEMS}
VALUE_LABELS = {
    param: "好感度"
    if item == "affection"
    else f"{item.removeprefix('ability.')}アビリティ"
    for param, item in VALUE_FILTERS.items()
}
SELECT_FILTERS = ("character", "command", "outcome")


@dataclass(frozen=True)
class LineKey:
    """台詞ファイル内の1件の位置。人物・コマンド・成否・規則の順位（または通常の台詞）・候補の順位。"""

    character: str
    command: str
    outcome: str
    rule: str
    candidate: str

    @property
    def path(self) -> str:
        """URLと下書きの記録に使う「人物/コマンド/成否/規則/候補」の表記。"""
        return (
            f"{self.character}/{self.command}/{self.outcome}"
            f"/{self.rule}/{self.candidate}"
        )


@dataclass(frozen=True)
class Line:
    key: LineKey
    label: str
    text: str
    conditions: tuple[Condition, ...]
    # 一覧に入力した値で、ゲームがこの台詞の規則を選ぶか
    chosen: bool = False


def _number(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


def condition_text(condition: Condition) -> str:
    """「開始時の好感度80以上」「Mアビリティ Lv.1〜2」のように条件を日本語にする。"""
    name = _item_name(condition.item)
    low, high = condition.min, condition.max
    if low is not None and high is not None:
        return f"{name}{_number(low)}〜{_number(high)}"
    if low is not None:
        return f"{name}{_number(low)}以上"
    assert high is not None
    return f"{name}{_number(high)}以下"


def filter_choices(definitions: Definitions) -> dict[str, dict[str, str]]:
    """選択欄で絞り込む項目ごとに、選べる値と日本語の表示を返す。"""
    return {
        "character": {
            key: definition.profile.name
            for key, definition in definitions.characters.items()
        },
        "command": COMMANDS,
        "outcome": OUTCOMES,
    }


def _table_lines(
    character: str, name: str, command: str, outcome: str, table: LineTable
) -> Iterator[Line]:
    prefix = "・".join(
        (name, COMMANDS.get(command, command), OUTCOMES.get(outcome, outcome))
    )
    groups = [
        (str(n), rule.conditions, rule.lines)
        for n, rule in enumerate(table.rules, start=1)
    ]
    groups.append((DEFAULT_RULE, (), table.default))
    for rule, conditions, lines in groups:
        if rule == DEFAULT_RULE:
            condition = "通常の台詞"
        elif conditions:
            condition = "、".join(condition_text(c) for c in conditions)
        else:
            condition = "条件なし"
        for m, text in enumerate(lines, start=1):
            yield Line(
                LineKey(character, command, outcome, rule, str(m)),
                f"{prefix}・{condition}・候補{m}",
                text,
                conditions,
            )


def dialogue_lines(definitions: Definitions) -> Iterator[Line]:
    """全員分の台詞を、規則の優先順と候補の順に、条件を日本語にした表示とともに返す。"""
    for character, dialogue in definitions.dialogues.items():
        name = definitions.characters[character].profile.name
        for command, outcomes in dialogue.items():
            for outcome, table in outcomes.items():
                yield from _table_lines(character, name, command, outcome, table)


def _holds(condition: Condition, value: float) -> bool:
    return (condition.min is None or value >= condition.min) and (
        condition.max is None or value <= condition.max
    )


def _parse_values(query: Mapping[str, str]) -> dict[str, float]:
    """入力された判定項目の値を返す。未入力や数値でない項目は含めない。"""
    values: dict[str, float] = {}
    for param, item in VALUE_FILTERS.items():
        try:
            values[item] = float(query.get(param, ""))
        except ValueError:
            continue
    return values


def _chosen_rule(lines: list[Line], values: dict[str, float]) -> str | None:
    """入力した値でゲームが選ぶ規則を返す。未入力の項目で決まらなければ None。"""
    seen: set[str] = set()
    for line in lines:
        if line.key.rule in seen:
            continue
        seen.add(line.key.rule)
        if line.key.rule == DEFAULT_RULE:
            return DEFAULT_RULE
        if any(c.item not in values for c in line.conditions):
            return None
        if all(_holds(c, values[c.item]) for c in line.conditions):
            return line.key.rule
    return None


def find_lines(definitions: Definitions, query: Mapping[str, str]) -> list[Line]:
    """選択欄と数値の条件に一致する台詞を返す。未入力の項目では絞り込まない。

    数値を入力した判定項目は、その値で条件を満たす規則の台詞だけを残す。ゲームが
    その値で選ぶ規則（最初に一致した規則、なければ通常の台詞）の台詞に chosen を付ける。
    """
    values = _parse_values(query)
    tables: dict[tuple[str, str, str], list[Line]] = {}
    for line in dialogue_lines(definitions):
        key = line.key
        if any(
            query.get(name) and getattr(key, name) != query[name]
            for name in SELECT_FILTERS
        ):
            continue
        tables.setdefault((key.character, key.command, key.outcome), []).append(line)
    result: list[Line] = []
    for lines in tables.values():
        chosen = _chosen_rule(lines, values) if values else None
        result.extend(
            replace(line, chosen=line.key.rule == chosen)
            for line in lines
            if all(
                _holds(c, values[c.item]) for c in line.conditions if c.item in values
            )
        )
    return result


def find_line(definitions: Definitions, key: LineKey) -> Line | None:
    """台詞ファイルにある位置なら、その台詞を返す。"""
    for line in dialogue_lines(definitions):
        if line.key == key:
            return line
    return None


@dataclass(frozen=True)
class Draft:
    """書きかけの台詞。version は保存のたびに1ずつ増え、original は作成時の元の台詞。"""

    text: str
    version: int
    original: str


class StaleDraft(Exception):
    """開いた後に別の端末で下書きが保存されていた。latest は最新の下書き。"""

    def __init__(self, latest: Draft | None) -> None:
        super().__init__("別の端末で先に保存されています")
        self.latest = latest


class DraftStore:
    """コンテンツディレクトリごとに分けて、台詞の下書きを draft_dir に保存する。

    ゲームの定義、進行、保存枠とは別の場所に置き、読み込み対象にしない。
    """

    def __init__(self, draft_dir: Path, content_dir: Path) -> None:
        resolved = content_dir.resolve()
        digest = sha256(str(resolved).encode("utf-8")).hexdigest()[:8]
        self.directory = draft_dir / f"{resolved.name}-{digest}" / "dialogue"
        # 版の照合から置き換えまでを、同時に届いた保存と混ぜない
        self._lock = Lock()

    def _path(self, character: str) -> Path:
        return self.directory / f"{character}.json"

    def _read(self, character: str) -> dict[str, dict[str, object]]:
        path = self._path(character)
        if not path.is_file():
            return {}
        return json.loads(path.read_text(encoding="utf-8"))

    def get(self, key: LineKey) -> Draft | None:
        row = self._read(key.character).get(key.path)
        return _draft(row) if row is not None else None

    def keys(self, characters: Iterable[str]) -> set[LineKey]:
        """下書きのある台詞の位置を返す。"""
        return {
            LineKey(*path.split("/"))
            for character in characters
            for path in self._read(character)
        }

    def save(self, key: LineKey, text: str, version: int, original: str) -> Draft:
        """開いた時点の版 version が最新なら保存する。古ければ StaleDraft を送出する。

        書き込みに失敗した場合は OSError を送出し、元の下書きを残す。
        """
        with self._lock:
            rows = self._read(key.character)
            row = rows.get(key.path)
            current = _draft(row) if row is not None else None
            if version != (current.version if current else 0):
                raise StaleDraft(current)
            draft = Draft(text, version + 1, current.original if current else original)
            rows[key.path] = {
                "text": draft.text,
                "version": draft.version,
                "original": draft.original,
            }
            self.directory.mkdir(parents=True, exist_ok=True)
            write_json(self._path(key.character), rows)
            return draft


def _draft(row: dict[str, object]) -> Draft:
    text, version, original = row["text"], row["version"], row["original"]
    assert isinstance(text, str) and isinstance(version, int)
    assert isinstance(original, str)
    return Draft(text, version, original)
