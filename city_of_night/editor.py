"""制作者がWeb版から台詞を探し、下書きを書くための処理。"""

import json
import math
import os
import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from threading import Lock
from types import MappingProxyType
from typing import Any
from uuid import uuid4

from . import write_json
from .character_editor import (
    EXPERIENCES,
    ID_PATTERN,
    CharacterText,
    character_from_json,
    character_json,
    character_problems,
    character_text,
    id_problem,
)
from .command_data import (
    CommandFormatError,
    command_names,
    game_tables,
    parse_commands,
    table_command_ids,
)
from .command_editor import (
    CommandText,
    command_from_json,
    command_json,
    command_problems,
    command_text,
    content_command,
)
from .dialogue import (
    ITEMS,
    SESSION_ITEMS,
    Condition,
    DialogueFormatError,
    LineTable,
    parse_dialogue,
)
from .game import (
    CharacterDefinition,
    Definitions,
    Goal,
    Profile,
    Request,
    load_definitions,
)
from .request_editor import (
    RequestText,
    request_from_json,
    request_json,
    request_problems,
    request_text,
)

OUTCOMES = {"success": "成功", "failure": "失敗"}
# 規則の位置で、どの規則にも一致しないときの通常の台詞を表す値
DEFAULT_RULE = "default"


# セッション中の値の判定項目 → 表示名。開始時の値と違い、時点を付けない
_SESSION_NAMES = {"mood": "ムード", "stamina": "体力", "lubrication": "潤滑"}


def _session_name(item: str) -> str | None:
    """セッション中の値の判定項目なら表示名を、そうでなければ None を返す。"""
    if item.startswith("pleasure."):
        return f"累積{item.removeprefix('pleasure.')}快感"
    return _SESSION_NAMES.get(item)


def _item_name(item: str) -> str:
    if item == "affection":
        return "開始時の好感度"
    session = _session_name(item)
    if session is not None:
        return session
    return f"{item.removeprefix('ability.')}アビリティ Lv."


def _value_label(item: str) -> str:
    if item == "affection":
        return "好感度"
    return _session_name(item) or f"{item.removeprefix('ability.')}アビリティ"


# 数値で絞り込む判定項目。URLのクエリでの名前 → 判定項目
VALUE_FILTERS = {item.replace(".", "_"): item for item in ITEMS}
VALUE_LABELS = {param: _value_label(item) for param, item in VALUE_FILTERS.items()}
# 台詞一覧で「セッション中の値」の欄にまとめる入力欄の名前
SESSION_VALUE_FILTERS = tuple(item.replace(".", "_") for item in SESSION_ITEMS)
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

    @property
    def table(self) -> TableKey:
        return TableKey(self.character, self.command, self.outcome)

    @property
    def anchor(self) -> str:
        """台詞表の編集画面でこの候補の入力欄を指す「人物/コマンド/成否#入力欄」の表記。"""
        field = "default" if self.rule == DEFAULT_RULE else f"rule-{self.rule}"
        return f"{self.table.path}#{field}-line-{self.candidate}"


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
        "command": command_names(definitions.commands),
        "outcome": OUTCOMES,
    }


def _table_lines(
    character: str,
    name: str,
    command: str,
    outcome: str,
    table: LineTable,
    commands: Mapping[str, str],
) -> Iterator[Line]:
    prefix = "・".join(
        (name, commands.get(command, command), OUTCOMES.get(outcome, outcome))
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
    commands = command_names(definitions.commands)
    for character, dialogue in definitions.dialogues.items():
        name = definitions.characters[character].profile.name
        for command, outcomes in dialogue.items():
            for outcome, table in outcomes.items():
                yield from _table_lines(
                    character, name, command, outcome, table, commands
                )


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
class TableKey:
    """台詞表の位置。人物・コマンド・成否。"""

    character: str
    command: str
    outcome: str

    @property
    def path(self) -> str:
        """URLと下書きの記録に使う「人物/コマンド/成否」の表記。"""
        return f"{self.character}/{self.command}/{self.outcome}"


@dataclass(frozen=True)
class DraftCondition:
    """入力中の条件。以上・以下は入力した文字列のまま持つ。"""

    item: str = ""
    min: str = ""
    max: str = ""


@dataclass(frozen=True)
class DraftRule:
    conditions: tuple[DraftCondition, ...] = ()
    lines: tuple[str, ...] = ()


@dataclass(frozen=True)
class TableText:
    """入力中の台詞表。規則の優先順、各規則の条件と候補、通常の台詞の候補を持つ。"""

    rules: tuple[DraftRule, ...]
    default: tuple[str, ...]


def table_text(table: LineTable) -> TableText:
    """読み込み済みの台詞表を入力欄の値にする。"""
    return TableText(
        tuple(
            DraftRule(
                tuple(
                    DraftCondition(
                        c.item,
                        "" if c.min is None else _number(c.min),
                        "" if c.max is None else _number(c.max),
                    )
                    for c in rule.conditions
                ),
                rule.lines,
            )
            for rule in table.rules
        ),
        table.default,
    )


def find_table(definitions: Definitions, key: TableKey) -> LineTable | None:
    """台詞ファイルにある台詞表なら返す。"""
    return (
        definitions.dialogues.get(key.character, {})
        .get(key.command, {})
        .get(key.outcome)
    )


def table_label(
    definitions: Definitions, key: TableKey, name: str | None = None
) -> str:
    """「アカリ・会話・成功」のような台詞表の表示。name は未登録の人物の名前。"""
    return "・".join(
        (
            name or definitions.characters[key.character].profile.name,
            command_names(definitions.commands).get(key.command, key.command),
            OUTCOMES.get(key.outcome, key.outcome),
        )
    )


# フォームで受け付ける規則・条件・候補の数の上限。値を偽った要求で処理が長引かないようにする
MAX_ITEMS = 100


class BadForm(ValueError):
    """台詞表の入力欄の値として読めない。"""


def _count(form: Mapping[str, str], name: str) -> int:
    try:
        count = int(form.get(name, "0"))
    except ValueError:
        raise BadForm(f"{name} が数ではありません") from None
    if not 0 <= count <= MAX_ITEMS:
        raise BadForm(f"{name} が範囲外です")
    return count


def _form_lines(form: Mapping[str, str], prefix: str) -> tuple[str, ...]:
    return tuple(
        form.get(f"{prefix}-line-{k}", "")
        for k in range(1, _count(form, f"{prefix}-lines") + 1)
    )


def parse_table_form(form: Mapping[str, str]) -> TableText:
    """編集画面の入力欄の値を台詞表にする。数の欄が読めなければ BadForm を送出する。"""
    rules = []
    for r in range(1, _count(form, "rules") + 1):
        prefix = f"rule-{r}"
        conditions = tuple(
            DraftCondition(
                form.get(f"{prefix}-cond-{c}-item", ""),
                form.get(f"{prefix}-cond-{c}-min", "").strip(),
                form.get(f"{prefix}-cond-{c}-max", "").strip(),
            )
            for c in range(1, _count(form, f"{prefix}-conds") + 1)
        )
        rules.append(DraftRule(conditions, _form_lines(form, prefix)))
    return TableText(tuple(rules), _form_lines(form, "default"))


def apply_op(table: TableText, op: str) -> TableText:
    """編集画面のボタンの操作を台詞表に反映する。該当する位置がなければ変えない。"""
    name, _, args = op.partition(":")
    if name == "add-rule":
        # 条件と候補を1件ずつ空欄で用意し、そのまま入力を始められるようにする
        empty = DraftRule((DraftCondition(),), ("",))
        return replace(table, rules=(*table.rules, empty))
    target, _, sub = args.partition(":")
    if target == "default":
        if name == "add-line":
            return replace(table, default=(*table.default, ""))
        k = _position(sub, len(table.default))
        if name == "remove-line" and k is not None:
            return replace(table, default=_without(table.default, k))
        return table
    rules = list(table.rules)
    r = _position(target, len(rules))
    if r is None:
        return table
    rule = rules[r]
    if name == "remove-rule":
        del rules[r]
    elif name == "remove-line":
        k = _position(sub, len(rule.lines))
        if k is not None:
            rules[r] = replace(rule, lines=_without(rule.lines, k))
    elif name == "remove-condition":
        c = _position(sub, len(rule.conditions))
        if c is not None:
            rules[r] = replace(rule, conditions=_without(rule.conditions, c))
    elif name == "add-line":
        rules[r] = replace(rule, lines=(*rule.lines, ""))
    elif name == "add-condition":
        rules[r] = replace(rule, conditions=(*rule.conditions, DraftCondition()))
    elif name == "up" and r > 0:
        rules[r - 1], rules[r] = rules[r], rules[r - 1]
    elif name == "down" and r < len(rules) - 1:
        rules[r + 1], rules[r] = rules[r], rules[r + 1]
    return replace(table, rules=tuple(rules))


def _bound_value(text: str) -> float | None:
    """以上・以下の入力欄の値。空欄なら None、有限の数値でなければ ValueError。"""
    if not text:
        return None
    value = float(text)
    if not math.isfinite(value):
        raise ValueError(text)
    return value


def _condition_problems(n: int, condition: DraftCondition) -> Iterator[str]:
    if condition.item not in ITEMS:
        yield f"条件{n}の判定項目を選んでください"
    bounds: dict[str, float | None] = {}
    for name, text in (("以上", condition.min), ("以下", condition.max)):
        try:
            bounds[name] = _bound_value(text)
        except ValueError:
            yield f"条件{n}の{name}が数値ではありません"
    if not condition.min and not condition.max:
        yield f"条件{n}に以上か以下の数値がありません"
    low, high = bounds.get("以上"), bounds.get("以下")
    if low is not None and high is not None and low > high:
        yield f"条件{n}の以上が以下より大きくなっています"


def _line_problems(lines: tuple[str, ...]) -> Iterator[str]:
    if not lines:
        yield "候補がありません"
    for k, line in enumerate(lines, start=1):
        if not line.strip():
            yield f"候補{k}が空です"


def table_problems(table: TableText) -> list[str]:
    """ゲームに反映できない理由を、規則の優先順に「規則2：候補がありません」の形で返す。"""
    problems = []
    for r, rule in enumerate(table.rules, start=1):
        reasons = [
            reason
            for c, condition in enumerate(rule.conditions, start=1)
            for reason in _condition_problems(c, condition)
        ]
        reasons.extend(_line_problems(rule.lines))
        problems.extend(f"規則{r}：{reason}" for reason in reasons)
    problems.extend(f"通常の台詞：{reason}" for reason in _line_problems(table.default))
    return problems


def _draft_condition_text(condition: DraftCondition) -> str:
    if list(_condition_problems(1, condition)):
        return "未完成の条件"
    return condition_text(
        Condition(
            condition.item,
            _bound_value(condition.min),
            _bound_value(condition.max),
        )
    )


@dataclass(frozen=True)
class Preview:
    """プレビューする候補。label は「規則1・候補2（開始時の好感度80以上）」の形。"""

    label: str
    text: str


def preview_of(table: TableText, op: str) -> Preview | None:
    """「preview:規則:候補」の操作が指す候補を返す。位置がなければ None。"""
    name, _, args = op.partition(":")
    target, _, sub = args.partition(":")
    if name != "preview":
        return None
    if target == "default":
        k = _position(sub, len(table.default))
        if k is None:
            return None
        return Preview(
            f"通常の台詞・候補{k + 1}（どの規則にも一致しないとき）", table.default[k]
        )
    r = _position(target, len(table.rules))
    if r is None:
        return None
    rule = table.rules[r]
    k = _position(sub, len(rule.lines))
    if k is None:
        return None
    conditions = "、".join(_draft_condition_text(c) for c in rule.conditions)
    return Preview(
        f"規則{r + 1}・候補{k + 1}（{conditions or '条件なし'}）", rule.lines[k]
    )


def table_summary(table: TableText) -> list[tuple[str, tuple[str, ...]]]:
    """読むための表示。「規則1（開始時の好感度80以上）」などの見出しと候補の組を優先順に返す。"""
    summary = []
    for r, rule in enumerate(table.rules, start=1):
        conditions = "、".join(_draft_condition_text(c) for c in rule.conditions)
        summary.append((f"規則{r}（{conditions or '条件なし'}）", rule.lines))
    summary.append(("通常の台詞", table.default))
    return summary


def _without[T](items: tuple[T, ...], index: int) -> tuple[T, ...]:
    return items[:index] + items[index + 1 :]


def _position(text: str, length: int) -> int | None:
    """1から数えた位置を0からの添字にする。範囲外や数でなければ None。"""
    try:
        index = int(text) - 1
    except ValueError:
        return None
    return index if 0 <= index < length else None


# 未登録の人物の台詞表を書き始めるときのひな形。通常の台詞の空の候補1件
TEMPLATE_TABLE = TableText((), ("",))


def item_choices() -> dict[str, str]:
    """条件の判定項目の選択欄に並べる値と表示。"""
    return {item: VALUE_LABELS[item.replace(".", "_")] for item in ITEMS}


@dataclass(frozen=True)
class Draft:
    """書きかけの台詞表。version は保存のたびに1ずつ増え、original は作成時の元の台詞表。

    deleted なら台詞ファイルにある台詞表を消す削除の下書きで、table は削除時の内容。
    """

    table: TableText
    version: int
    original: TableText
    deleted: bool = False


@dataclass(frozen=True)
class RequestKey:
    """反映済みの記録で依頼を人物と区別するための依頼ID。"""

    id: str


@dataclass(frozen=True)
class CommandKey:
    """反映済みの記録でコマンドを人物・依頼と区別するためのコマンドID。"""

    id: str


type AppliedKey = TableKey | str | RequestKey | CommandKey


@dataclass(frozen=True)
class Applied:
    """反映済みで未公開の台詞表、人物（ID）、依頼、またはコマンド。

    applied_at は最後に反映した日時（ISO 8601）。deleted なら最後の反映で削除しており、
    name は削除前の名前（台詞表は空）。
    """

    key: AppliedKey
    applied_at: str
    deleted: bool = False
    name: str = ""


def _record_file(record: Mapping[str, Any]) -> str:
    """反映の記録が書いたコンテンツのファイル（コンテンツディレクトリからの相対パス）。"""
    if "table" in record:
        return f"dialogue/{record['table'].split('/')[0]}.json"
    if "request" in record:
        return "requests.json"
    if "command" in record:
        return "commands.json"
    return f"characters/{record['character']}.json"


@dataclass(frozen=True)
class CharacterDraft:
    """書きかけの人物。original は作成時の元の人物で、新しい人物なら None。

    deleted なら登録済みの人物を消す削除の下書きで、character は削除時の内容。
    """

    character: CharacterText
    version: int
    original: CharacterText | None
    deleted: bool = False


@dataclass(frozen=True)
class RequestDraft:
    """書きかけの依頼。original は作成時の元の依頼で、新しい依頼なら None。

    deleted なら登録済みの依頼を消す削除の下書きで、request は削除時の内容。
    """

    request: RequestText
    version: int
    original: RequestText | None
    deleted: bool = False


@dataclass(frozen=True)
class CommandDraft:
    """書きかけのコマンド。original は作成時の元のコマンドで、新しいコマンドなら None。

    deleted なら登録済みのコマンドを消す削除の下書きで、command は削除時の内容。
    """

    command: CommandText
    version: int
    original: CommandText | None
    deleted: bool = False


@dataclass(frozen=True)
class TraitText:
    name: str = ""
    description: str = ""
    disabled: bool = False


@dataclass(frozen=True)
class TraitDraft:
    text: TraitText
    version: int
    original: TraitText | None
    deleted: bool = False


def trait_route_key(trait_id: str) -> str:
    """読み込み済みの任意のIDを、新規作成と衝突しないURLの1区間にする。"""
    if trait_id != "new" and ID_PATTERN.fullmatch(trait_id):
        return trait_id
    return "~" + sha256(trait_id.encode("utf-8")).hexdigest()


def next_id(prefix: str, ids: Iterable[str]) -> str:
    """新規作成画面のID欄にあらかじめ入れる、種類ごとの次の連番。

    ids のうち「接頭辞_番号」（ゼロ埋めなし）に合うものの最大値＋1。なければ1。
    """
    pattern = re.compile(rf"{re.escape(prefix)}_([1-9][0-9]*)")
    numbers = [int(m[1]) for m in map(pattern.fullmatch, ids) if m]
    return f"{prefix}_{max(numbers, default=0) + 1}"


class BadId(ValueError):
    """新しい人物のIDとして使えない。メッセージは画面に出す理由。"""


class StaleDraft(Exception):
    """開いた後に別の端末で下書きが保存されていた。latest は最新の下書き。"""

    def __init__(self, latest: Draft | None) -> None:
        super().__init__("別の端末で先に保存されています")
        self.latest = latest


# 反映で消したファイルを、反映で書いたファイルの記録に残すときの印
DELETED_FILE = "deleted"


class DraftStore:
    """コンテンツディレクトリごとに分けて、台詞表の下書きを draft_dir に保存する。

    ゲームの定義、進行、保存枠とは別の場所に置き、読み込み対象にしない。人物ごとのファイルに
    「人物/コマンド/成否」をキーとして台詞表を記録する。#77 の候補ごとの下書き
    （「人物/コマンド/成否/規則/候補」のキー）も読み、台詞表を保存するときに取り除く。
    """

    def __init__(self, draft_dir: Path, content_dir: Path) -> None:
        resolved = content_dir.resolve()
        digest = sha256(str(resolved).encode("utf-8")).hexdigest()[:8]
        self.root = draft_dir / f"{resolved.name}-{digest}"
        self.directory = self.root / "dialogue"
        self._characters = self.root / "characters"
        self._requests = self.root / "requests"
        self._commands = self.root / "commands"
        self._traits = self.root / "traits"
        # 版の照合から置き換えまでを、同時に届いた保存と混ぜない
        self._lock = Lock()

    def _path(self, character: str) -> Path:
        return self.directory / f"{character}.json"

    def _read(self, character: str) -> dict[str, dict[str, Any]]:
        path = self._path(character)
        if not path.is_file():
            return {}
        return json.loads(path.read_text(encoding="utf-8"))

    def get(self, key: TableKey) -> Draft | None:
        row = self._read(key.character).get(key.path)
        return _draft(row) if row is not None else None

    def legacy(self, key: TableKey, current: TableText) -> TableText | None:
        """候補ごとの旧形式の下書きを今の台詞表 current の同じ位置に入れて返す。

        旧形式の下書きがなければ None。今の台詞表にない位置の下書きは使わない。
        """
        prefix = key.path + "/"
        rows = {
            path.removeprefix(prefix): row
            for path, row in self._read(key.character).items()
            if path.startswith(prefix)
        }
        if not rows:
            return None
        table = current
        for position, row in rows.items():
            rule, _, candidate = position.partition("/")
            table = _replace_line(table, rule, candidate, row["text"])
        return table

    def keys(self, characters: Iterable[str]) -> set[TableKey]:
        """下書き（旧形式を含む）のある台詞表の位置を返す。"""
        return {
            TableKey(*path.split("/")[:3])
            for character in characters
            for path in self._read(character)
        }

    def drafts(self, characters: Iterable[str]) -> dict[TableKey, Draft]:
        """台詞表の下書きを位置ごとに返す。候補ごとの旧形式の下書きは含めない。"""
        return {
            TableKey(*path.split("/")): _draft(row)
            for character in characters
            for path, row in self._read(character).items()
            if path.count("/") == 2
        }

    @property
    def _applied_path(self) -> Path:
        return self.root / "applied.json"

    def mark_applied(
        self,
        versions: Mapping[TableKey, int],
        before: Mapping[TableKey, TableText | None],
        when: datetime,
        characters: Mapping[str, int] | None = None,
        before_characters: Mapping[str, CharacterText | None] | None = None,
        requests: Mapping[str, int] | None = None,
        before_requests: Mapping[str, RequestText | None] | None = None,
        commands: Mapping[str, int] | None = None,
        before_commands: Mapping[str, CommandText | None] | None = None,
    ) -> None:
        """反映した台詞表・人物・依頼を反映済み（未公開）として記録し、その下書きを取り除く。

        記録には反映前後の内容を残す（新しい人物・依頼とその台詞表の反映前は None）。下書きは
        反映した版のままなら取り除き、反映の後に別の端末で保存された新しい版は残す。
        """
        characters = characters or {}
        before_characters = before_characters or {}
        requests = requests or {}
        before_requests = before_requests or {}
        commands = commands or {}
        before_commands = before_commands or {}
        at = when.isoformat(timespec="seconds")
        with self._lock:
            by_character: dict[str, dict[str, int]] = {}
            for key, version in versions.items():
                by_character.setdefault(key.character, {})[key.path] = version
            rows = {character: self._read(character) for character in by_character}
            people = {c: self.get_character(c) for c in characters}
            found = {r: self.get_request(r) for r in requests}
            found_commands = {c: self.get_command(c) for c in commands}
            records = self._read_applied()
            for character in characters:
                draft = people[character]
                assert draft is not None
                old = before_characters.get(character)
                records.append(
                    {
                        "character": character,
                        "applied_at": at,
                        "before": None if old is None else character_json(old),
                        "after": None
                        if draft.deleted
                        else character_json(draft.character),
                    }
                )
            for request_id in requests:
                request_draft = found[request_id]
                assert request_draft is not None
                old_request = before_requests.get(request_id)
                records.append(
                    {
                        "request": request_id,
                        "applied_at": at,
                        "before": None
                        if old_request is None
                        else request_json(old_request),
                        "after": None
                        if request_draft.deleted
                        else request_json(request_draft.request),
                    }
                )
            for command_id in commands:
                command_draft = found_commands[command_id]
                assert command_draft is not None
                old_command = before_commands.get(command_id)
                records.append(
                    {
                        "command": command_id,
                        "applied_at": at,
                        "before": None
                        if old_command is None
                        else command_json(old_command),
                        "after": None
                        if command_draft.deleted
                        else command_json(command_draft.command),
                    }
                )
            for key in versions:
                old = before.get(key)
                records.append(
                    {
                        "table": key.path,
                        "applied_at": at,
                        "before": None if old is None else _table_json(old),
                        "after": None
                        if rows[key.character][key.path].get("deleted")
                        else rows[key.character][key.path]["table"],
                    }
                )
            self.root.mkdir(parents=True, exist_ok=True)
            write_json(self._applied_path, records)
            for character, applied in by_character.items():
                write_json(
                    self._path(character),
                    {
                        path: row
                        for path, row in rows[character].items()
                        if applied.get(path) != row.get("version")
                    },
                )
            for character, version in characters.items():
                draft = people[character]
                if draft is not None and draft.version == version:
                    (self._characters / f"{character}.json").unlink()
                if draft is not None and draft.deleted:
                    # 消した人物の台詞表の下書きは書き込み先がなくなるため捨てる
                    self._path(character).unlink(missing_ok=True)
            for request_id, version in requests.items():
                request_draft = found[request_id]
                if request_draft is not None and request_draft.version == version:
                    (self._requests / f"{request_id}.json").unlink()
            for command_id, version in commands.items():
                command_draft = found_commands[command_id]
                if command_draft is not None and command_draft.version == version:
                    (self._commands / f"{command_id}.json").unlink()
            # 消したコマンドの台詞表の下書きは書き込み先がなくなるため捨てる
            dropped = {
                table
                for command_id, draft in found_commands.items()
                if draft is not None and draft.deleted
                for table in table_command_ids(command_id, draft.command.category)
            }
            for path in sorted(self.directory.glob("*.json")) if dropped else ():
                rows = json.loads(path.read_text(encoding="utf-8"))
                kept = {k: v for k, v in rows.items() if k.split("/")[1] not in dropped}
                if kept != rows:
                    write_json(path, kept)

    @property
    def _files_path(self) -> Path:
        return self.root / "applied_files.json"

    def record_files(self, content_dir: Path, paths: Iterable[Path]) -> None:
        """反映で書いたコンテンツのファイルの今の内容の SHA-256 を、相対パスごとに記録する。

        反映で消したファイルは DELETED_FILE と記録する。

        公開前の確認で、反映以外で変わったファイルを見分けるのに使う。
        """
        with self._lock:
            files = self.applied_files()
            for path in paths:
                key = path.relative_to(content_dir).as_posix()
                files[key] = (
                    sha256(path.read_bytes()).hexdigest()
                    if path.exists()
                    else DELETED_FILE
                )
            self.root.mkdir(parents=True, exist_ok=True)
            write_json(self._files_path, files)

    def applied_files(self) -> dict[str, str]:
        """反映で最後に書いたときのファイルの SHA-256 を、コンテンツディレクトリからの相対パスごとに返す。"""
        if not self._files_path.is_file():
            return {}
        return json.loads(self._files_path.read_text(encoding="utf-8"))

    def forget_published(self, unpublished: Iterable[str]) -> None:
        """公開済みになった反映の記録を消す。unpublished はまだ未公開のファイルの相対パス。

        記録の人物は characters/、台詞表は dialogue/ の人物のファイル、依頼は requests.json に
        対応させ、そのファイルが未公開でなくなった記録だけを消す。
        """
        remaining = set(unpublished)
        with self._lock:
            records = [
                record
                for record in self._read_applied()
                if _record_file(record) in remaining
            ]
            files = {
                path: digest
                for path, digest in self.applied_files().items()
                if path in remaining
            }
            if self._applied_path.is_file():
                write_json(self._applied_path, records)
            if self._files_path.is_file():
                write_json(self._files_path, files)

    @property
    def _unsent_path(self) -> Path:
        return self.root / "unsent.json"

    def unsent(self) -> list[str]:
        """公開でコミットし、まだ送信できていないコミットのIDを古い順に返す。"""
        if not self._unsent_path.is_file():
            return []
        return json.loads(self._unsent_path.read_text(encoding="utf-8"))

    def set_unsent(self, commits: Iterable[str]) -> None:
        """未送信のコミットの記録を置き換える。空なら記録を消す。"""
        commits = list(commits)
        with self._lock:
            if not commits:
                self._unsent_path.unlink(missing_ok=True)
                return
            self.root.mkdir(parents=True, exist_ok=True)
            write_json(self._unsent_path, commits)

    def _read_applied(self) -> list[dict[str, Any]]:
        if not self._applied_path.is_file():
            return []
        return json.loads(self._applied_path.read_text(encoding="utf-8"))

    def applied(self) -> list[Applied]:
        """反映済み（未公開）の人物・台詞表・依頼・コマンドを、最後に反映した日時の新しい順に返す。"""
        latest: dict[AppliedKey, str] = {}
        removed: dict[AppliedKey, str | None] = {}
        for record in self._read_applied():
            key: AppliedKey
            if "table" in record:
                key = TableKey(*record["table"].split("/"))
            elif "request" in record:
                key = RequestKey(record["request"])
            elif "command" in record:
                key = CommandKey(record["command"])
            else:
                key = record["character"]
            latest[key] = record["applied_at"]
            before = record.get("before")
            if record.get("after") is None and before is not None:
                removed[key] = before.get("name") or before.get("title") or ""
            else:
                removed.pop(key, None)
        return sorted(
            (
                Applied(key, at, key in removed, removed.get(key) or "")
                for key, at in latest.items()
            ),
            key=lambda applied: applied.applied_at,
            reverse=True,
        )

    def get_character(self, character: str) -> CharacterDraft | None:
        if not ID_PATTERN.fullmatch(character):
            return None
        path = self._characters / f"{character}.json"
        if not path.is_file():
            return None
        return _character_draft(json.loads(path.read_text(encoding="utf-8")))

    def character_drafts(self) -> dict[str, CharacterDraft]:
        """人物の下書きをIDごとに返す。"""
        if not self._characters.is_dir():
            return {}
        return {
            path.stem: _character_draft(json.loads(path.read_text(encoding="utf-8")))
            for path in sorted(self._characters.glob("*.json"))
        }

    def save_character(
        self,
        character: str,
        text: CharacterText,
        version: int,
        original: CharacterText | None,
        *,
        taken: set[str] | None = None,
        deleted: bool = False,
    ) -> CharacterDraft:
        """開いた時点の版 version が最新なら人物の下書きを保存する。

        新しい人物では taken に登録済みのIDを渡し、IDの形式と、登録済み・下書きの
        IDとの重複を確かめる（使えなければ BadId）。古い版なら StaleDraft を送出する。
        deleted なら削除の下書きとして保存する。
        """
        with self._lock:
            if taken is not None:
                problem = id_problem(character, taken | set(self.character_drafts()))
                if problem is not None:
                    raise BadId(problem)
            current = self.get_character(character)
            if version != (current.version if current else 0):
                raise StaleDraft(None)
            draft = CharacterDraft(
                text, version + 1, current.original if current else original, deleted
            )
            self._characters.mkdir(parents=True, exist_ok=True)
            write_json(
                self._characters / f"{character}.json",
                {
                    "character": character_json(draft.character),
                    "version": draft.version,
                    "original": None
                    if draft.original is None
                    else character_json(draft.original),
                }
                | ({"deleted": True} if deleted else {}),
            )
            return draft

    def get_request(self, request_id: str) -> RequestDraft | None:
        if not ID_PATTERN.fullmatch(request_id):
            return None
        path = self._requests / f"{request_id}.json"
        if not path.is_file():
            return None
        return _request_draft(json.loads(path.read_text(encoding="utf-8")))

    def request_drafts(self) -> dict[str, RequestDraft]:
        """依頼の下書きをIDごとに返す。"""
        if not self._requests.is_dir():
            return {}
        return {
            path.stem: _request_draft(json.loads(path.read_text(encoding="utf-8")))
            for path in sorted(self._requests.glob("*.json"))
        }

    def save_request(
        self,
        request_id: str,
        text: RequestText,
        version: int,
        original: RequestText | None,
        *,
        taken: set[str] | None = None,
        deleted: bool = False,
    ) -> RequestDraft:
        """開いた時点の版 version が最新なら依頼の下書きを保存する。

        新しい依頼では taken に登録済みのIDを渡し、IDの形式と、登録済み・下書きの
        IDとの重複を確かめる（使えなければ BadId）。古い版なら StaleDraft を送出する。
        deleted なら削除の下書きとして保存する。
        """
        with self._lock:
            if taken is not None:
                problem = id_problem(request_id, taken | set(self.request_drafts()))
                if problem is not None:
                    raise BadId(problem)
            current = self.get_request(request_id)
            if version != (current.version if current else 0):
                raise StaleDraft(None)
            draft = RequestDraft(
                text, version + 1, current.original if current else original, deleted
            )
            self._requests.mkdir(parents=True, exist_ok=True)
            write_json(
                self._requests / f"{request_id}.json",
                {
                    "request": request_json(draft.request),
                    "version": draft.version,
                    "original": None
                    if draft.original is None
                    else request_json(draft.original),
                }
                | ({"deleted": True} if deleted else {}),
            )
            return draft

    def _discard(
        self,
        path: Path,
        current: RequestDraft | CharacterDraft | CommandDraft | TraitDraft | None,
        version: int,
    ) -> None:
        """開いた時点の版 version が最新なら下書きのファイルを消す。古ければ StaleDraft。

        呼び出し側でロックを取り、current にはロックの中で読んだ下書きを渡す。
        """
        if version != (current.version if current else 0):
            raise StaleDraft(None)
        path.unlink(missing_ok=True)

    def discard_character(self, character: str, version: int) -> None:
        with self._lock:
            self._discard(
                self._characters / f"{character}.json",
                self.get_character(character),
                version,
            )

    def discard_request(self, request_id: str, version: int) -> None:
        with self._lock:
            self._discard(
                self._requests / f"{request_id}.json",
                self.get_request(request_id),
                version,
            )

    def discard_trait(self, trait_id: str, version: int) -> None:
        with self._lock:
            self._discard(self._trait_path(trait_id), self.get_trait(trait_id), version)

    def _trait_path(self, trait_id: str) -> Path:
        return self._traits / f"id-{trait_route_key(trait_id)}.json"

    def get_trait(self, trait_id: str) -> TraitDraft | None:
        record = self._read_trait(self._trait_path(trait_id))
        return record[1] if record is not None else None

    @staticmethod
    def _read_trait(path: Path) -> tuple[str, TraitDraft] | None:
        try:
            row = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        original = row["original"]
        return row["id"], TraitDraft(
            TraitText(**row["text"]),
            row["version"],
            None if original is None else TraitText(**original),
            row["deleted"],
        )

    def trait_drafts(self) -> dict[str, TraitDraft]:
        return dict(
            record
            for path in sorted(self._traits.glob("id-*.json"))
            if (record := self._read_trait(path)) is not None
        )

    def save_trait(
        self,
        trait_id: str,
        text: TraitText,
        version: int,
        original: TraitText | None,
        *,
        taken: set[str] | None = None,
        deleted: bool = False,
    ) -> None:
        with self._lock:
            current = self.get_trait(trait_id)
            if taken is not None:
                problem = id_problem(
                    trait_id, taken | ({trait_id} if current else set())
                )
                if problem is not None:
                    raise BadId(problem)
            if version != (current.version if current else 0) or (
                current is None and original is None and taken is None
            ):
                raise StaleDraft(None)
            original = current.original if current else original
            self._traits.mkdir(parents=True, exist_ok=True)
            write_json(
                self._trait_path(trait_id),
                {
                    "id": trait_id,
                    "text": asdict(text),
                    # IDを破棄して再利用しても、古い編集画面と版が一致しないようにする。
                    "version": version + 1 if current else uuid4().int,
                    "original": None if original is None else asdict(original),
                    "deleted": deleted,
                },
            )

    def discard_command(self, command_id: str, version: int) -> None:
        with self._lock:
            self._discard(
                self._commands / f"{command_id}.json",
                self.get_command(command_id),
                version,
            )

    def get_command(self, command_id: str) -> CommandDraft | None:
        if not ID_PATTERN.fullmatch(command_id):
            return None
        path = self._commands / f"{command_id}.json"
        if not path.is_file():
            return None
        return _command_draft(json.loads(path.read_text(encoding="utf-8")))

    def command_drafts(self) -> dict[str, CommandDraft]:
        """コマンドの下書きをIDごとに返す。"""
        if not self._commands.is_dir():
            return {}
        return {
            path.stem: _command_draft(json.loads(path.read_text(encoding="utf-8")))
            for path in sorted(self._commands.glob("*.json"))
        }

    def save_command(
        self,
        command_id: str,
        text: CommandText,
        version: int,
        original: CommandText | None,
        *,
        taken: set[str] | None = None,
        deleted: bool = False,
    ) -> CommandDraft:
        """開いた時点の版 version が最新ならコマンドの下書きを保存する。

        新しいコマンドでは taken に登録済みのIDと切り替えのコマンドIDを渡し、IDの形式と、
        それらや下書きのIDとの重複を確かめる（使えなければ BadId）。古い版なら
        StaleDraft を送出する。deleted なら削除の下書きとして保存する。
        """
        with self._lock:
            if taken is not None:
                problem = id_problem(command_id, taken | set(self.command_drafts()))
                if problem is not None:
                    raise BadId(problem)
            current = self.get_command(command_id)
            if version != (current.version if current else 0):
                raise StaleDraft(None)
            draft = CommandDraft(
                text, version + 1, current.original if current else original, deleted
            )
            self._commands.mkdir(parents=True, exist_ok=True)
            write_json(
                self._commands / f"{command_id}.json",
                {
                    "command": command_json(draft.command),
                    "version": draft.version,
                    "original": None
                    if draft.original is None
                    else command_json(draft.original),
                }
                | ({"deleted": True} if deleted else {}),
            )
            return draft

    def discard(self, key: TableKey, version: int) -> None:
        """開いた時点の版 version が最新なら台詞表の下書きを消す。古ければ StaleDraft。

        候補ごとの旧形式の下書きも消す。人物の下書きが空になればファイルごと消す。
        """
        with self._lock:
            rows = self._read(key.character)
            row = rows.get(key.path)
            current = _draft(row) if row is not None else None
            if version != (current.version if current else 0):
                raise StaleDraft(current)
            prefix = key.path + "/"
            rest = {
                path: row
                for path, row in rows.items()
                if path != key.path and not path.startswith(prefix)
            }
            if rest:
                write_json(self._path(key.character), rest)
            else:
                self._path(key.character).unlink(missing_ok=True)

    def save(
        self,
        key: TableKey,
        table: TableText,
        version: int,
        original: TableText,
        *,
        deleted: bool = False,
    ) -> Draft:
        """開いた時点の版 version が最新なら保存する。古ければ StaleDraft を送出する。

        original は初回の保存で記録する元の台詞表。deleted なら削除の下書きとして保存する。
        書き込みに失敗した場合は OSError を送出し、元の下書きを残す。
        """
        with self._lock:
            rows = self._read(key.character)
            row = rows.get(key.path)
            current = _draft(row) if row is not None else None
            if version != (current.version if current else 0):
                raise StaleDraft(current)
            draft = Draft(
                table, version + 1, current.original if current else original, deleted
            )
            prefix = key.path + "/"
            rows = {
                path: row for path, row in rows.items() if not path.startswith(prefix)
            }
            rows[key.path] = {
                "table": _table_json(draft.table),
                "version": draft.version,
                "original": _table_json(draft.original),
            } | ({"deleted": True} if deleted else {})
            self.directory.mkdir(parents=True, exist_ok=True)
            write_json(self._path(key.character), rows)
            return draft


def _replace_line(table: TableText, rule: str, candidate: str, text: str) -> TableText:
    """規則の順位（または default）と候補の順位が指す候補を text にする。なければ変えない。"""
    if rule == DEFAULT_RULE:
        k = _position(candidate, len(table.default))
        if k is None:
            return table
        default = list(table.default)
        default[k] = text
        return replace(table, default=tuple(default))
    r = _position(rule, len(table.rules))
    if r is None:
        return table
    k = _position(candidate, len(table.rules[r].lines))
    if k is None:
        return table
    rules = list(table.rules)
    lines = list(rules[r].lines)
    lines[k] = text
    rules[r] = replace(rules[r], lines=tuple(lines))
    return replace(table, rules=tuple(rules))


def _table_json(table: TableText) -> dict[str, object]:
    return {
        "rules": [
            {
                "conditions": [
                    {"item": c.item, "min": c.min, "max": c.max}
                    for c in rule.conditions
                ],
                "lines": list(rule.lines),
            }
            for rule in table.rules
        ],
        "default": list(table.default),
    }


def _content_bound(text: str) -> int | float:
    value = float(text)
    return int(value) if value.is_integer() else value


def content_table(table: TableText) -> dict[str, object]:
    """完成した台詞表を、台詞ファイルの規則と通常の台詞の形式にする。"""
    return {
        "rules": [
            {
                "conditions": [
                    {"item": c.item}
                    | ({"min": _content_bound(c.min)} if c.min else {})
                    | ({"max": _content_bound(c.max)} if c.max else {})
                    for c in rule.conditions
                ],
                "lines": list(rule.lines),
            }
            for rule in table.rules
        ],
        "default": list(table.default),
    }


def write_content_json(path: Path, data: object) -> None:
    """コンテンツのファイルを、読みやすいようインデント2と末尾の改行で置き換える。"""
    temporary = path.with_name(f".{path.name}.tmp")
    try:
        temporary.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


class ApplyRefused(Exception):
    """ゲームに反映できない。reasons は「アカリ・会話・成功：候補1が空です」の形の理由。"""

    def __init__(self, *reasons: str) -> None:
        super().__init__("反映できません")
        self.reasons = reasons


def apply_drafts(
    content_dir: Path,
    definitions: Definitions,
    drafts: DraftStore,
    selected: Mapping[TableKey, int],
    characters: Mapping[str, int] | None = None,
    requests: Mapping[str, int] | None = None,
    commands: Mapping[str, int] | None = None,
) -> tuple[Definitions, tuple[Path, ...]]:
    """選んだ人物・台詞表・依頼の下書きをコンテンツに書き、読み直した定義と書いたファイルを返す。

    下書きは消さない。

    selected は選んだ台詞表、characters は選んだ人物、requests は選んだ依頼と、それぞれ
    反映画面を開いた時点の下書きの版（commands は選んだコマンド）。依頼は反映後の依頼全体で参照切れと前提の循環を
    確かめ、対象人物は登録済みか一緒に選んだ新しい人物に限る。
    1件でも反映できない下書きがあれば何も書かずに ApplyRefused を送出する。コンテンツの
    人物や台詞表が下書きを書き始めたときから変わっていれば反映できない。新しい人物は
    台詞表を選ばなくても反映でき（台詞ファイルは空で作る）、未登録の人物の
    台詞表は人物と一緒にしか反映できない。書き込みに失敗したらすべて元に戻す。
    """
    characters = characters or {}
    people = drafts.character_drafts()
    new = {c for c in characters if c not in definitions.characters}
    deleted = {
        c
        for c in characters
        if c in definitions.characters and c in people and people[c].deleted
    }
    command_found = drafts.command_drafts()
    # 消すコマンドの台詞表のキー（切り替えのコマンドIDを含む）
    dropped = {
        table
        for c in commands or {}
        if c in definitions.commands and c in command_found and command_found[c].deleted
        for table in table_command_ids(c, definitions.commands[c].category)
    }

    def name(character: str) -> str | None:
        draft = people.get(character)
        if character in definitions.characters or draft is None:
            return None
        return draft.character.name.strip() or character

    # 未登録の人物の台詞表は、人物と一緒に選ばれているかを後で確かめる
    unknown = [
        key
        for key in selected
        if key.character in definitions.characters
        and find_table(definitions, key) is None
        and (key.command, key.outcome) not in game_tables(definitions.commands)
    ]
    if unknown:
        raise ApplyRefused(*(f"{key.path}：台詞がありません" for key in unknown))
    found = drafts.drafts({key.character for key in selected})
    files: dict[Path, bytes | None] = {}
    data: dict[Path, Any] = {}
    reasons: list[str] = []
    for character, version in characters.items():
        path = _character_path(content_dir, character)
        label = f"人物：{name(character) or _registered_name(definitions, character)}"
        if character in new:
            current = None
            if path.exists() or _dialogue_path(content_dir, character).exists():
                reasons.append(f"{label}：ID {character} はすでに登録されています")
                continue
            # 台詞表を選ばなくても、空の台詞ファイルを人物と一緒に作る
            data[_dialogue_path(content_dir, character)] = {}
        else:
            raw = files[path] = path.read_bytes()
            current = json.loads(raw)
        reasons.extend(
            f"{label}：{reason}"
            for reason in _character_apply_problems(
                people.get(character), version, current
            )
        )
        if character in deleted:
            dialogue_path = _dialogue_path(content_dir, character)
            if dialogue_path.exists():
                files[dialogue_path] = dialogue_path.read_bytes()
            data[path] = data[dialogue_path] = None
        elif character in people:
            data[path] = content_character(people[character].character, current)
    for key, version in selected.items():
        label = table_label(definitions, key, name(key.character))
        if key.character in deleted:
            reasons.append(f"{label}：人物を削除するため反映できません")
            continue
        if key.command in dropped:
            reasons.append(f"{label}：コマンドを削除するため反映できません")
            continue
        if key.character not in definitions.characters:
            if key.character not in characters:
                reasons.append(
                    f"{label}：人物が登録されていません。人物も選んでください"
                )
                continue
            path = _dialogue_path(content_dir, key.character)
            dialogue = data.setdefault(path, {})
            current = None
        else:
            path = _dialogue_path(content_dir, key.character)
            if path not in files:
                raw = files[path] = path.read_bytes()
                data[path] = json.loads(raw)
            dialogue = data[path]
            # 登録済みの人物のまだない台詞表なら None
            current = dialogue.get(key.command, {}).get(key.outcome)
        reasons.extend(
            f"{label}：{reason}"
            for reason in _apply_problems(found.get(key), version, current)
        )
        if key in found and found[key].deleted:
            outcomes = dialogue.get(key.command, {})
            outcomes.pop(key.outcome, None)
            if not outcomes:
                dialogue.pop(key.command, None)
        elif key in found:
            dialogue.setdefault(key.command, {})[key.outcome] = content_table(
                found[key].table
            )
    reasons.extend(
        _request_reasons(
            content_dir, definitions, drafts, requests or {}, new, files, data
        )
    )
    reasons.extend(
        _command_reasons(content_dir, definitions, drafts, commands or {}, files, data)
    )
    for path in sorted((content_dir / "dialogue").glob("*.json")):
        if not dropped or (path in data and data[path] is None):
            continue
        dialogue = data[path] if path in data else json.loads(path.read_bytes())
        if dropped.isdisjoint(dialogue):
            continue
        if path not in files:
            files[path] = path.read_bytes()
        data[path] = {k: v for k, v in dialogue.items() if k not in dropped}
    if deleted:
        requests_path = content_dir / "requests.json"
        after = (
            data[requests_path]
            if requests_path in data
            else json.loads(requests_path.read_bytes())
        )
        reasons.extend(
            f"人物：{_registered_name(definitions, row['character_id'])}："
            f"依頼「{row.get('title') or request_id}」の対象人物です。"
            "その依頼も削除するか、対象人物を変えてください"
            for request_id, row in after.items()
            if row.get("character_id") in deleted
        )
    if reasons:
        raise ApplyRefused(*reasons)
    written: list[Path] = []
    try:
        # 新しい人物は台詞ファイルを先に置き、人物だけが読み込まれる状態を作らない
        for path in sorted(data, key=lambda p: p.parent.name != "dialogue"):
            written.append(path)
            if data[path] is None:
                path.unlink()
            else:
                write_content_json(path, data[path])
        return load_definitions(content_dir), tuple(written)
    except BaseException:
        # 書き込んだファイルを元に戻し（新しく作ったファイルは消し）、元の定義で遊べる状態を保つ
        for path in written:
            raw = files.get(path)
            if raw is None:
                path.unlink(missing_ok=True)
            else:
                _restore(path, raw)
        raise


def _request_reasons(
    content_dir: Path,
    definitions: Definitions,
    drafts: DraftStore,
    requests: Mapping[str, int],
    new_characters: set[str],
    files: dict[Path, bytes | None],
    data: dict[Path, Any],
) -> list[str]:
    """選んだ依頼を反映できない理由。反映できる依頼は data の requests.json に入れる。"""
    if not requests:
        return []
    path = content_dir / "requests.json"
    raw = files[path] = path.read_bytes()
    current: dict[str, Any] = json.loads(raw)
    found = drafts.request_drafts()
    people = drafts.character_drafts()
    graph: dict[str, str | None] = {
        k: row.get("prerequisite") for k, row in current.items()
    }
    for request_id in requests:
        draft = found.get(request_id)
        if draft is not None:
            graph[request_id] = draft.request.prerequisite or None
    characters = {*definitions.characters, *new_characters}
    reasons: list[str] = []
    result = dict(current)
    for request_id, version in requests.items():
        draft = found.get(request_id)
        title = draft.request.title.strip() if draft else ""
        label = f"依頼：{title or request_id}"
        if draft is None:
            reasons.append(f"{label}：下書きがありません")
            continue
        if draft.version != version:
            reasons.append(
                f"{label}：開いた後に下書きが保存されています。もう一度確認してください"
            )
            continue
        registered = request_id in definitions.requests
        if not registered and request_id in current:
            reasons.append(f"{label}：ID {request_id} はすでに登録されています")
            continue
        if draft.original != _file_request(request_id, current.get(request_id)):
            reasons.append(
                f"{label}：元の依頼が変わっています。下書きを開いて確認してください"
            )
            continue
        if draft.deleted:
            del result[request_id]
            continue
        text = draft.request
        others = {k: v for k, v in graph.items() if k != request_id}
        for field, reason in request_problems(request_id, text, characters, others):
            if field == "character" and text.character in people:
                reason = f"対象人物 {text.character} が登録されていません。人物も選んでください"
            reasons.append(f"{label}：{problem_text(field, reason)}")
        result[request_id] = content_request(text, current.get(request_id))
    reasons.extend(_deleted_request_reasons(current, result))
    data[path] = result
    return reasons


def _deleted_request_reasons(
    current: Mapping[str, Any], result: Mapping[str, Any]
) -> Iterator[str]:
    """消す依頼が、反映後に残る依頼の前提依頼になっていれば理由を返す。"""
    deleted = set(current) - set(result)
    for request_id, row in result.items():
        prerequisite = row.get("prerequisite")
        if prerequisite in deleted:
            yield (
                f"依頼：{current[prerequisite].get('title') or prerequisite}："
                f"依頼「{row.get('title') or request_id}」の前提依頼です。"
                "その依頼も削除するか、前提依頼を変えてください"
            )


def _command_reasons(
    content_dir: Path,
    definitions: Definitions,
    drafts: DraftStore,
    commands: Mapping[str, int],
    files: dict[Path, bytes | None],
    data: dict[Path, Any],
) -> list[str]:
    """選んだコマンドを反映できない理由。反映できるコマンドは data の commands.json に入れる。

    最後に、今の commands.json に選んだ下書きを当てはめた全体を読み込みと同じ検証にかける。
    """
    if not commands:
        return []
    path = content_dir / "commands.json"
    raw = files[path] = path.read_bytes()
    current: dict[str, Any] = json.loads(raw)
    found = drafts.command_drafts()
    reasons: list[str] = []
    result = dict(current)
    for command_id, version in commands.items():
        draft = found.get(command_id)
        name = draft.command.name.strip() if draft else ""
        label = f"コマンド：{name or command_id}"
        if draft is None:
            reasons.append(f"{label}：下書きがありません")
            continue
        if draft.version != version:
            reasons.append(
                f"{label}：開いた後に下書きが保存されています。もう一度確認してください"
            )
            continue
        registered = command_id in definitions.commands
        if not registered and command_id in current:
            reasons.append(f"{label}：ID {command_id} はすでに登録されています")
            continue
        original = _file_command(command_id, current.get(command_id))
        if draft.original != original:
            reasons.append(
                f"{label}：元のコマンドが変わっています。下書きを開いて確認してください"
            )
            continue
        if draft.deleted:
            del result[command_id]
            continue
        problems = command_problems(draft.command, set())
        reasons.extend(f"{label}：{reason}" for _, reason in problems)
        if not problems:
            result[command_id] = content_command(draft.command, current.get(command_id))
    if not reasons:
        try:
            parse_commands(result)
        except CommandFormatError as error:
            reasons.append(f"反映後のコマンド：{error}")
    data[path] = result
    return reasons


def _file_command(command_id: str, data: object) -> CommandText | None:
    """commands.json の1件を入力欄の値にする。なければ None、読めなければ空の値。"""
    if data is None:
        return None
    try:
        return command_text(parse_commands({command_id: data})[command_id])
    except CommandFormatError:
        return CommandText()


def problem_text(field: str, reason: str) -> str:
    """依頼の理由を、目標なら「目標2：」を付けて項目が分かる表示にする。"""
    if field.startswith("goal-"):
        return f"目標{field.removeprefix('goal-')}：{reason}"
    return reason


def content_request(
    text: RequestText, current: Mapping[str, Any] | None
) -> dict[str, Any]:
    """完成した依頼を requests.json の形式にする。今の項目の無関係なキーは残す。

    無効な依頼には "disabled": true を書き、有効に戻すときはキーごと消す。
    """
    return _with_disabled(
        dict(current or {})
        | {
            "title": text.title,
            "description": text.description,
            "character_id": text.character,
            "days": int(text.days),
            "goals": [
                {"stat": g.stat, "target": int(g.target), "reward": int(g.reward)}
                for g in text.goals
            ],
            "bonus": int(text.bonus),
            "prerequisite": text.prerequisite or None,
        },
        text.disabled,
    )


def _with_disabled(data: dict[str, Any], disabled: bool) -> dict[str, Any]:
    """無効なら "disabled": true を末尾に書き、有効ならキーごと消す。"""
    result = {k: v for k, v in data.items() if k != "disabled"}
    if disabled:
        result["disabled"] = True
    return result


def _file_request(request_id: str, data: object) -> RequestText | None:
    """requests.json の1件を入力欄の値にする。なければ None、読めなければ空の値。"""
    if data is None:
        return None
    try:
        assert isinstance(data, dict)
        row = dict(data)
        goals = tuple(Goal(**goal) for goal in row.pop("goals"))
        return request_text(Request(id=request_id, goals=goals, **row))
    except AssertionError, KeyError, TypeError:
        return RequestText()


def _registered_name(definitions: Definitions, character: str) -> str:
    definition = definitions.characters.get(character)
    return definition.profile.name if definition else character


def _character_path(content_dir: Path, character: str) -> Path:
    return content_dir / "characters" / f"{character}.json"


def content_character(
    text: CharacterText, current: Mapping[str, Any] | None
) -> dict[str, Any]:
    """完成した人物をキャラクターファイルの形式にする。今のファイルの無関係な項目は残す。

    無効な人物には "disabled": true を書き、有効に戻すときはキーごと消す。
    """
    base = dict(current or {})
    profile = dict(base.get("profile", {}))
    profile.update(name=text.name, age=int(text.age), job=text.job, intro=text.intro)
    return _with_disabled(
        base
        | {
            "profile": profile,
            "affection": _content_bound(text.affection),
            "experience": {
                e: _content_bound(value)
                for e, value in zip(EXPERIENCES, text.experience, strict=True)
            },
            "max_stamina": int(text.max_stamina),
        },
        text.disabled,
    )


def _character_apply_problems(
    draft: CharacterDraft | None, version: int, current: object
) -> list[str]:
    """人物を反映できない理由。current はキャラクターファイルの今の内容（新しい人物は None）。"""
    if draft is None:
        return ["下書きがありません"]
    if draft.version != version:
        return ["開いた後に下書きが保存されています。もう一度確認してください"]
    if draft.original != _file_character(current):
        return ["元の人物が変わっています。下書きを開いて確認してください"]
    return [] if draft.deleted else character_problems(draft.character)


def _file_character(data: object) -> CharacterText | None:
    """キャラクターファイルの内容を入力欄の値にする。なければ None、読めなければ空の値。"""
    if data is None:
        return None
    try:
        assert isinstance(data, dict)
        return character_text(
            CharacterDefinition(
                Profile(**data["profile"]),
                data["affection"],
                MappingProxyType(data["experience"]),
                data["max_stamina"],
                data.get("disabled", False),
            )
        )
    except AssertionError, KeyError, TypeError:
        return CharacterText()


def _restore(path: Path, raw: bytes) -> None:
    temporary = path.with_name(f".{path.name}.tmp")
    try:
        temporary.write_bytes(raw)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _dialogue_path(content_dir: Path, character: str) -> Path:
    return content_dir / "dialogue" / f"{character}.json"


def _apply_problems(draft: Draft | None, version: int, current: object) -> list[str]:
    """反映できない理由。current は台詞ファイルにある今の台詞表のJSON。

    台詞ファイルにまだない台詞表（current が None）は、元の台詞表と照合しない。
    """
    if draft is None:
        return ["下書きがありません"]
    if draft.version != version:
        return ["開いた後に下書きが保存されています。もう一度確認してください"]
    if current is not None and _file_table(current) != draft.original:
        return ["元の台詞が変わっています。下書きを開いて確認してください"]
    if draft.deleted:
        return [] if current is not None else ["台詞ファイルに台詞表がありません"]
    return table_problems(draft.table)


def _file_table(data: object) -> TableText | None:
    """台詞ファイルの台詞表のJSONを入力欄の値にする。読めなければ None。"""
    try:
        return table_text(parse_dialogue({"_": {"_": data}})["_"]["_"])
    except DialogueFormatError:
        return None


def _table_from_json(data: dict[str, Any]) -> TableText:
    return TableText(
        tuple(
            DraftRule(
                tuple(DraftCondition(**c) for c in rule["conditions"]),
                tuple(rule["lines"]),
            )
            for rule in data["rules"]
        ),
        tuple(data["default"]),
    )


def _draft(row: dict[str, Any]) -> Draft:
    return Draft(
        _table_from_json(row["table"]),
        row["version"],
        _table_from_json(row["original"]),
        row.get("deleted", False),
    )


def _character_draft(row: dict[str, Any]) -> CharacterDraft:
    original = row["original"]
    return CharacterDraft(
        character_from_json(row["character"]),
        row["version"],
        None if original is None else character_from_json(original),
        row.get("deleted", False),
    )


def _request_draft(row: dict[str, Any]) -> RequestDraft:
    original = row["original"]
    return RequestDraft(
        request_from_json(row["request"]),
        row["version"],
        None if original is None else request_from_json(original),
        row.get("deleted", False),
    )


def _command_draft(row: dict[str, Any]) -> CommandDraft:
    original = row["original"]
    return CommandDraft(
        command_from_json(row["command"]),
        row["version"],
        None if original is None else command_from_json(original),
        row.get("deleted", False),
    )
