"""制作者がWeb版から台詞を探し、下書きを書くための処理。"""

import json
import math
import os
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from threading import Lock
from typing import Any

from . import write_json
from .character_editor import (
    NEW_CHARACTER,
    CharacterText,
    character_from_json,
    character_json,
    character_problems,
    content_character,
    file_character,
    id_problems,
)
from .dialogue import (
    ITEMS,
    Condition,
    DialogueFormatError,
    LineTable,
    parse_dialogue,
)
from .game import Definitions, load_definitions

COMMANDS = {"talk": "会話", "kiss": "キス"}
OUTCOMES = {"success": "成功", "failure": "失敗"}
# 規則の位置で、どの規則にも一致しないときの通常の台詞を表す値
DEFAULT_RULE = "default"
# 人物ごとにゲームが使う台詞表（コマンド・成否）。会話は失敗しない
REQUIRED_TABLES = (("talk", "success"), ("kiss", "success"), ("kiss", "failure"))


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


# 新しい人物の台詞表のひな形。通常の台詞の空の候補1件だけを持つ
TEMPLATE_TABLE = TableText((), ("",))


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


def table_label(definitions: Definitions, key: TableKey) -> str:
    """「アカリ・会話・成功」のような台詞表の表示。"""
    return "・".join(
        (
            definitions.characters[key.character].profile.name,
            COMMANDS.get(key.command, key.command),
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


def item_choices() -> dict[str, str]:
    """条件の判定項目の選択欄に並べる値と表示。"""
    return {item: VALUE_LABELS[item.replace(".", "_")] for item in ITEMS}


@dataclass(frozen=True)
class Draft:
    """書きかけの台詞表。version は保存のたびに1ずつ増え、original は作成時の元の台詞表。"""

    table: TableText
    version: int
    original: TableText


@dataclass(frozen=True)
class Applied:
    """反映済みで未公開の台詞表。applied_at は最後に反映した日時（ISO 8601）。"""

    key: TableKey
    applied_at: str


@dataclass(frozen=True)
class CharacterDraft:
    """書きかけのキャラクター。original は作成時の元の定義で、新しい人物では None。"""

    character: CharacterText
    version: int
    original: CharacterText | None


class IdRefused(ValueError):
    """新しい人物のIDとして使えない。reasons は id_problems の理由。"""

    def __init__(self, reasons: list[str]) -> None:
        super().__init__("このIDでは作れません")
        self.reasons = reasons


class StaleDraft(Exception):
    """開いた後に別の端末で下書きが保存されていた。latest は最新の下書き。"""

    def __init__(self, latest: Draft | None) -> None:
        super().__init__("別の端末で先に保存されています")
        self.latest = latest


class StaleCharacterDraft(Exception):
    """開いた後に別の端末で人物の下書きが保存されていた。latest は最新の下書き。"""

    def __init__(self, latest: CharacterDraft | None) -> None:
        super().__init__("別の端末で先に保存されています")
        self.latest = latest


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
        return self.directory.parent / "applied.json"

    def mark_applied(
        self,
        versions: Mapping[TableKey, int],
        before: Mapping[TableKey, TableText],
        when: datetime,
        characters: Mapping[str, int] | None = None,
        characters_before: Mapping[str, CharacterText | None] | None = None,
    ) -> None:
        """反映した台詞表と人物を反映済み（未公開）として記録し、その下書きを取り除く。

        記録には反映前後の内容を残す（新しい人物の反映前は None）。下書きは反映した版の
        ままなら取り除き、反映の後に別の端末で保存された新しい版は残す。
        """
        characters = characters or {}
        characters_before = characters_before or {}
        with self._lock:
            by_character: dict[str, dict[str, int]] = {}
            for key, version in versions.items():
                by_character.setdefault(key.character, {})[key.path] = version
            rows = {character: self._read(character) for character in by_character}
            records = self._read_applied()
            for key in versions:
                records.append(
                    {
                        "table": key.path,
                        "applied_at": when.isoformat(timespec="seconds"),
                        "before": _table_json(before[key]) if key in before else None,
                        "after": rows[key.character][key.path]["table"],
                    }
                )
            character_drafts = {c: self.character(c) for c in characters}
            for character in characters:
                draft = character_drafts[character]
                assert draft is not None
                before_character = characters_before.get(character)
                records.append(
                    {
                        "character": character,
                        "applied_at": when.isoformat(timespec="seconds"),
                        "before": None
                        if before_character is None
                        else character_json(before_character),
                        "after": character_json(draft.character),
                    }
                )
            self.directory.parent.mkdir(parents=True, exist_ok=True)
            write_json(self._applied_path, records)
            for character, version in characters.items():
                draft = character_drafts[character]
                if draft is not None and draft.version == version:
                    self._character_path(character).unlink(missing_ok=True)
            for character, applied in by_character.items():
                write_json(
                    self._path(character),
                    {
                        path: row
                        for path, row in rows[character].items()
                        if applied.get(path) != row.get("version")
                    },
                )

    def _read_applied(self) -> list[dict[str, Any]]:
        if not self._applied_path.is_file():
            return []
        return json.loads(self._applied_path.read_text(encoding="utf-8"))

    def applied(self) -> list[Applied]:
        """反映済み（未公開）の台詞表を、最後に反映した日時の新しい順に返す。"""
        latest: dict[str, str] = {}
        for record in self._read_applied():
            if "table" in record:
                latest[record["table"]] = record["applied_at"]
        return sorted(
            (Applied(TableKey(*path.split("/")), at) for path, at in latest.items()),
            key=lambda applied: applied.applied_at,
            reverse=True,
        )

    def applied_characters(self) -> list[tuple[str, str]]:
        """反映済み（未公開）の人物のIDと最後に反映した日時を、新しい順に返す。"""
        latest: dict[str, str] = {}
        for record in self._read_applied():
            if "character" in record:
                latest[record["character"]] = record["applied_at"]
        return sorted(latest.items(), key=lambda item: item[1], reverse=True)

    def save(
        self, key: TableKey, table: TableText, version: int, original: TableText
    ) -> Draft:
        """開いた時点の版 version が最新なら保存する。古ければ StaleDraft を送出する。

        original は初回の保存で記録する元の台詞表。書き込みに失敗した場合は OSError を
        送出し、元の下書きを残す。
        """
        with self._lock:
            return self._save(key, table, version, original)

    def _save(
        self, key: TableKey, table: TableText, version: int, original: TableText
    ) -> Draft:
        rows = self._read(key.character)
        row = rows.get(key.path)
        current = _draft(row) if row is not None else None
        if version != (current.version if current else 0):
            raise StaleDraft(current)
        draft = Draft(table, version + 1, current.original if current else original)
        prefix = key.path + "/"
        rows = {path: row for path, row in rows.items() if not path.startswith(prefix)}
        rows[key.path] = {
            "table": _table_json(draft.table),
            "version": draft.version,
            "original": _table_json(draft.original),
        }
        self.directory.mkdir(parents=True, exist_ok=True)
        write_json(self._path(key.character), rows)
        return draft

    def _character_path(self, character: str) -> Path:
        return self.root / "characters" / f"{character}.json"

    def character(self, character: str) -> CharacterDraft | None:
        path = self._character_path(character)
        if not path.is_file():
            return None
        return _character_draft(json.loads(path.read_text(encoding="utf-8")))

    def save_character(
        self,
        character: str,
        text: CharacterText,
        version: int,
        original: CharacterText | None,
    ) -> CharacterDraft:
        """開いた時点の版 version が最新ならキャラクターの下書きを保存する。

        古ければ StaleCharacterDraft を送出する。original は初回の保存で記録する元の定義。
        """
        with self._lock:
            return self._save_character(character, text, version, original)

    def _save_character(
        self,
        character: str,
        text: CharacterText,
        version: int,
        original: CharacterText | None,
    ) -> CharacterDraft:
        current = self.character(character)
        if version != (current.version if current else 0):
            raise StaleCharacterDraft(current)
        draft = CharacterDraft(
            text, version + 1, current.original if current else original
        )
        path = self._character_path(character)
        path.parent.mkdir(parents=True, exist_ok=True)
        write_json(
            path,
            {
                "character": character_json(draft.character),
                "version": draft.version,
                "original": None
                if draft.original is None
                else character_json(draft.original),
            },
        )
        return draft

    def character_ids(self) -> list[str]:
        """下書きのある人物のIDを名前順に返す。"""
        directory = self.root / "characters"
        if not directory.is_dir():
            return []
        return sorted(path.stem for path in directory.glob("*.json"))

    def create_character(
        self, character: str, registered: Iterable[str]
    ) -> CharacterDraft:
        """新しい人物の下書き（初期値入り）と、必要な台詞表のひな形の下書きを作る。

        registered は登録済みの人物のID。下書きのある人物とも重ならないIDでなければ
        IdRefused を送出し、何も作らない。
        """
        with self._lock:
            reasons = id_problems(character, {*registered, *self.character_ids()})
            if reasons:
                raise IdRefused(reasons)
            for command, outcome in REQUIRED_TABLES:
                key = TableKey(character, command, outcome)
                self._save(key, TEMPLATE_TABLE, 0, TEMPLATE_TABLE)
            return self._save_character(character, NEW_CHARACTER, 0, None)


def _character_draft(row: dict[str, Any]) -> CharacterDraft:
    original = row["original"]
    return CharacterDraft(
        character_from_json(row["character"]),
        row["version"],
        None if original is None else character_from_json(original),
    )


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


def _character_name(
    definitions: Definitions, drafts: DraftStore, character: str
) -> str:
    definition = definitions.characters.get(character)
    if definition is not None:
        return definition.profile.name
    draft = drafts.character(character)
    return (draft.character.name.strip() if draft else "") or character


def _label(definitions: Definitions, drafts: DraftStore, key: TableKey) -> str:
    return "・".join(
        (
            _character_name(definitions, drafts, key.character),
            COMMANDS.get(key.command, key.command),
            OUTCOMES.get(key.outcome, key.outcome),
        )
    )


def apply_drafts(
    content_dir: Path,
    definitions: Definitions,
    drafts: DraftStore,
    selected: Mapping[TableKey, int],
    characters: Mapping[str, int] | None = None,
) -> Definitions:
    """選んだ下書きをコンテンツのファイルに書き、読み直した定義を返す。下書きは消さない。

    selected は選んだ台詞表、characters は選んだ人物と、それぞれ反映画面を開いた時点の
    下書きの版。新しい人物は必要な台詞表をすべて selected に含める。1件でも反映できない
    下書きがあれば何も書かずに ApplyRefused を送出する。台詞や人物のファイルの内容が
    下書きを書き始めたときから変わっていれば反映できない。
    """
    characters = characters or {}
    new = {c for c in characters if c not in definitions.characters}
    drafted = set(drafts.character_ids())
    reasons = []
    for key in selected:
        if find_table(definitions, key) is not None:
            continue
        required = (key.command, key.outcome) in REQUIRED_TABLES
        if required and key.character in new:
            continue
        if required and key.character in drafted - set(definitions.characters):
            label = _label(definitions, drafts, key)
            reasons.append(f"{label}：新しい人物と一緒に選んでください")
        else:
            reasons.append(f"{key.path}：台詞がありません")
    reasons.extend(
        f"{_label(definitions, drafts, key)}：新しい人物と一緒に選んでください"
        for character in new
        for key in (TableKey(character, c, o) for c, o in REQUIRED_TABLES)
        if key not in selected
    )
    if reasons:
        raise ApplyRefused(*reasons)
    found = drafts.drafts({key.character for key in selected})
    dialogue_files = {
        key.character: _dialogue_path(content_dir, key.character) for key in selected
    }
    character_files = {
        character: _character_path(content_dir, character) for character in characters
    }
    originals = {
        path: path.read_bytes() if path.is_file() else None
        for path in (*dialogue_files.values(), *character_files.values())
    }
    dialogue_data = {
        character: json.loads(originals[path] or b"{}")
        for character, path in dialogue_files.items()
    }
    character_data = {
        character: json.loads(raw) if (raw := originals[path]) is not None else None
        for character, path in character_files.items()
    }
    for key, version in selected.items():
        current = (
            content_table(TEMPLATE_TABLE)
            if key.character in new
            else dialogue_data[key.character][key.command][key.outcome]
        )
        reasons.extend(
            f"{_label(definitions, drafts, key)}：{reason}"
            for reason in _apply_problems(found.get(key), version, current)
        )
    character_drafts = {c: drafts.character(c) for c in characters}
    for character, version in characters.items():
        name = _character_name(definitions, drafts, character)
        reasons.extend(
            f"キャラクター：{name}：{reason}"
            for reason in _character_apply_problems(
                character_drafts[character],
                version,
                character_data[character],
                character in new,
            )
        )
    if reasons:
        raise ApplyRefused(*reasons)
    for key in selected:
        table = content_table(found[key].table)
        dialogue_data[key.character].setdefault(key.command, {})[key.outcome] = table
    contents: dict[Path, object] = {
        path: dialogue_data[character] for character, path in dialogue_files.items()
    }
    for character, path in character_files.items():
        draft = character_drafts[character]
        assert draft is not None
        contents[path] = content_character(draft.character, character_data[character])
    written: list[Path] = []
    try:
        for path, data in contents.items():
            # 人物と台詞の両方が揃ってから読み込まれるよう、新しい人物は台詞を先に書く
            write_content_json(path, data)
            written.append(path)
        return load_definitions(content_dir)
    except BaseException:
        # 書き込んだファイルを元に戻し（新しいファイルは消し）、元の定義で遊べる状態を保つ
        for path in written:
            raw = originals[path]
            if raw is None:
                path.unlink(missing_ok=True)
            else:
                _restore(path, raw)
        raise


def _character_path(content_dir: Path, character: str) -> Path:
    return content_dir / "characters" / f"{character}.json"


def _character_apply_problems(
    draft: CharacterDraft | None, version: int, current: object, new: bool
) -> list[str]:
    """人物を反映できない理由。current は人物ファイルの今の内容（なければ None）。"""
    if draft is None:
        return ["下書きがありません"]
    if draft.version != version:
        return ["開いた後に下書きが保存されています。もう一度確認してください"]
    if new:
        if current is not None:
            return ["同じIDの人物がすでにあります"]
    elif file_character(current) != draft.original:
        return ["元の定義が変わっています。下書きを開いて確認してください"]
    return character_problems(draft.character)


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
    """反映できない理由。current は台詞ファイルにある今の台詞表のJSON。"""
    if draft is None:
        return ["下書きがありません"]
    if draft.version != version:
        return ["開いた後に下書きが保存されています。もう一度確認してください"]
    if _file_table(current) != draft.original:
        return ["元の台詞が変わっています。下書きを開いて確認してください"]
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
    )
