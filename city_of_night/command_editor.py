"""制作者がWeb版からコマンドを書き、下書きにするための処理。"""

import math
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

from .command_data import PARTS, CommandDefinition

CATEGORY_LABELS = {"basic": "基本", "item": "装着", "environment": "環境"}
JUDGEMENTS = {"always": "常に成功", "tiers": "段階の判定"}
OUTCOME_LABELS = {"success": "成功", "failure": "失敗"}
# 段階と固定文の候補の数の上限。フォームの件数を読むときに使う
MAX_ROWS = 100


@dataclass(frozen=True)
class TierText:
    """入力中の段階。好感度の下限と難度を入力した文字列のまま持つ。"""

    min: str = ""
    difficulty: str = ""


@dataclass(frozen=True)
class CommandText:
    """入力中のコマンド。数値も入力した文字列のまま持つ。

    effects は部位（B・C・V・A・M）の順の効果量。fixed_success・fixed_failure は
    成否ごとの固定文の候補。段階と失敗の固定文は段階の判定のときだけ使う。
    """

    name: str = ""
    category: str = ""
    judgement: str = "always"
    tiers: tuple[TierText, ...] = ()
    effects: tuple[str, ...] = ("0",) * len(PARTS)
    mood: str = "0"
    affection: str = "0"
    stamina: str = "0"
    fixed_success: tuple[str, ...] = ("",)
    fixed_failure: tuple[str, ...] = ("",)
    disabled: bool = False

    @property
    def outcomes(self) -> tuple[str, ...]:
        """起こりうる成否。段階の判定を持つ基本のコマンドだけ失敗しうる。

        カテゴリが未選択でも、段階の判定を選んでいれば失敗も含める。
        """
        if self.category not in ("item", "environment") and self.judgement == "tiers":
            return ("success", "failure")
        return ("success",)

    def fixed(self, outcome: str) -> tuple[str, ...]:
        return self.fixed_success if outcome == "success" else self.fixed_failure


def _number(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


def command_text(command: CommandDefinition) -> CommandText:
    """読み込み済みのコマンドを入力欄の値にする。固定文のない成否は候補なし。"""
    return CommandText(
        command.name,
        command.category,
        "always" if command.tiers is None else "tiers",
        tuple(
            TierText(_number(t.minimum_affection), _number(t.difficulty))
            for t in command.tiers or ()
        ),
        tuple(_number(command.effects[part]) for part in PARTS),
        _number(command.mood),
        _number(command.affection),
        str(command.stamina),
        command.fixed_lines.get("success", ()),
        command.fixed_lines.get("failure", ()),
        command.disabled,
    )


def _count(form: Mapping[str, str], name: str) -> int:
    count = int(form.get(name, ""))
    if not 0 <= count <= MAX_ROWS:
        raise ValueError(count)
    return count


def parse_command_form(form: Mapping[str, str]) -> CommandText:
    """編集画面の入力欄の値をコマンドにする。件数が読めない・上限を超えると ValueError。"""
    tiers = _count(form, "tiers")
    return CommandText(
        form.get("name", ""),
        form.get("category", ""),
        form.get("judgement", "always"),
        tuple(
            TierText(
                form.get(f"tier-{n}-min", "").strip(),
                form.get(f"tier-{n}-difficulty", "").strip(),
            )
            for n in range(1, tiers + 1)
        ),
        tuple(form.get(f"effect-{part}", "").strip() for part in PARTS),
        form.get("mood", "").strip(),
        form.get("affection", "").strip(),
        form.get("stamina", "").strip(),
        _lines(form, "success"),
        _lines(form, "failure"),
        "disabled" in form,
    )


def _lines(form: Mapping[str, str], outcome: str) -> tuple[str, ...]:
    count = _count(form, f"fixed-{outcome}")
    return tuple(form.get(f"fixed-{outcome}-{n}", "") for n in range(1, count + 1))


def apply_command_op(text: CommandText, op: str) -> CommandText:
    """段階の追加（add-tier）・削除（remove-tier:N）・並べ替え（tier-up:N、tier-down:N）と、
    固定文の候補の追加（add-line:success）・削除（remove-line:success:N）。

    位置は1から数える。範囲外や知らない操作なら変えない。
    """
    name, _, arg = op.partition(":")
    if name == "add-tier":
        if len(text.tiers) >= MAX_ROWS:
            return text
        return replace(text, tiers=(*text.tiers, TierText()))
    if name in ("add-line", "remove-line"):
        outcome, _, position = arg.partition(":")
        if outcome not in OUTCOME_LABELS:
            return text
        lines = list(text.fixed(outcome))
        if name == "add-line":
            if len(lines) < MAX_ROWS:
                lines.append("")
        else:
            index = _index(position, len(lines))
            if index is None:
                return text
            del lines[index]
        return replace(text, **{f"fixed_{outcome}": tuple(lines)})
    index = _index(arg, len(text.tiers))
    if index is None:
        return text
    tiers = list(text.tiers)
    if name == "remove-tier":
        del tiers[index]
    elif name == "tier-up" and index > 0:
        tiers[index - 1], tiers[index] = tiers[index], tiers[index - 1]
    elif name == "tier-down" and index < len(tiers) - 1:
        tiers[index + 1], tiers[index] = tiers[index], tiers[index + 1]
    return replace(text, tiers=tuple(tiers))


def _index(text: str, length: int) -> int | None:
    try:
        index = int(text) - 1
    except ValueError:
        return None
    return index if 0 <= index < length else None


def command_json(text: CommandText) -> dict[str, Any]:
    """下書きの記録に使う形。"""
    return {
        "name": text.name,
        "category": text.category,
        "judgement": text.judgement,
        "tiers": [{"min": t.min, "difficulty": t.difficulty} for t in text.tiers],
        "effects": dict(zip(PARTS, text.effects, strict=True)),
        "mood": text.mood,
        "affection": text.affection,
        "stamina": text.stamina,
        "fixed_success": list(text.fixed_success),
        "fixed_failure": list(text.fixed_failure),
        "disabled": text.disabled,
    }


def command_from_json(data: Mapping[str, Any]) -> CommandText:
    return CommandText(
        data["name"],
        data["category"],
        data["judgement"],
        tuple(TierText(**t) for t in data["tiers"]),
        tuple(data["effects"][part] for part in PARTS),
        data["mood"],
        data["affection"],
        data["stamina"],
        tuple(data["fixed_success"]),
        tuple(data["fixed_failure"]),
        data["disabled"],
    )


def _finite(text: str) -> float | None:
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def _integer(text: str) -> int | None:
    try:
        return int(text)
    except ValueError:
        return None


def shown_names(text: CommandText) -> tuple[str, ...]:
    """メニューに出る表示名。装着・環境は切り替えの「〇〇装着」なども含める。"""
    name = text.name.strip()
    if text.category == "item":
        return (name, name + "装着", name + "解除")
    if text.category == "environment":
        return (name, name + "オン", name + "オフ")
    return (name,)


def _fixed_problems(
    text: CommandText, outcome: str, original: CommandText | None
) -> list[str]:
    label = OUTCOME_LABELS[outcome]
    lines = text.fixed(outcome)
    if not lines:
        # 登録済みで元から固定文のない成否は、必要な台詞のまま空でよい
        if (
            original is not None
            and outcome in original.outcomes
            and not original.fixed(outcome)
        ):
            return []
        return [f"{label}の固定文を1件以上入力してください"]
    return [
        f"{label}の固定文 候補{n}が空です"
        for n, line in enumerate(lines, start=1)
        if not line.strip()
    ]


def command_problems(
    text: CommandText, original: CommandText | None, others: set[str]
) -> list[tuple[str, str]]:
    """ゲームに反映できない理由を、入力欄の名前（tier-2 など）との組で入力欄の順に返す。

    original はコンテンツにある元のコマンド（新しいコマンドは None）、others はほかの
    コマンドの表示名（切り替えの名前を含む）。
    """
    problems: list[tuple[str, str]] = []
    if not text.name.strip():
        problems.append(("name", "名前を入力してください"))
    else:
        taken = next((name for name in shown_names(text) if name in others), None)
        if taken is not None:
            problems.append(
                ("name", f"表示名 {taken} がほかのコマンドと重なっています")
            )
    if text.category not in CATEGORY_LABELS:
        problems.append(("category", "カテゴリを選んでください"))
    if "failure" in text.outcomes:
        if not text.tiers:
            problems.append(("tiers", "段階を1つ以上追加してください"))
        for n, tier in enumerate(text.tiers, start=1):
            if _finite(tier.min) is None:
                problems.append((f"tier-{n}", "好感度の下限が数値ではありません"))
            if _finite(tier.difficulty) is None:
                problems.append((f"tier-{n}", "実行難度が数値ではありません"))
    for part, effect in zip(PARTS, text.effects, strict=True):
        value = _finite(effect)
        if value is None:
            problems.append((f"effect-{part}", "効果量が数値ではありません"))
        elif value < 0:
            problems.append((f"effect-{part}", "効果量は0以上にしてください"))
    if _finite(text.mood) is None:
        problems.append(("mood", "ムードの直接効果が数値ではありません"))
    if _finite(text.affection) is None:
        problems.append(("affection", "好感度の直接効果が数値ではありません"))
    if _integer(text.stamina) is None:
        problems.append(("stamina", "体力の増減が整数ではありません"))
    for outcome in text.outcomes:
        problems.extend(
            (f"fixed-{outcome}", reason)
            for reason in _fixed_problems(text, outcome, original)
        )
    return problems


_CONTENT_KEYS = (
    "name",
    "category",
    "tiers",
    "effects",
    "mood",
    "affection",
    "stamina",
    "fixed_lines",
    "disabled",
)


def _content_number(text: str) -> int | float:
    value = float(text)
    return int(value) if value.is_integer() else value


def content_command(
    text: CommandText, current: Mapping[str, Any] | None
) -> dict[str, Any]:
    """完成したコマンドを commands.json の1件にする。今の項目の無関係なキーは残す。

    省略できる項目（0の効果量・直接効果・体力、固定文のない成否、常に成功の段階）は
    書かない。無効なコマンドには "disabled": true を書き、有効に戻すときはキーごと消す。
    """
    result = {k: v for k, v in (current or {}).items() if k not in _CONTENT_KEYS}
    result |= {"name": text.name, "category": text.category}
    if "failure" in text.outcomes:
        result["tiers"] = [
            {
                "min_affection": _content_number(t.min),
                "difficulty": _content_number(t.difficulty),
            }
            for t in text.tiers
        ]
    effects = {
        part: _content_number(value)
        for part, value in zip(PARTS, text.effects, strict=True)
        if float(value)
    }
    if effects:
        result["effects"] = effects
    for key in ("mood", "affection"):
        if float(getattr(text, key)):
            result[key] = _content_number(getattr(text, key))
    if int(text.stamina):
        result["stamina"] = int(text.stamina)
    fixed = {
        outcome: list(text.fixed(outcome))
        for outcome in text.outcomes
        if text.fixed(outcome)
    }
    if fixed:
        result["fixed_lines"] = fixed
    if text.disabled:
        result["disabled"] = True
    return result
