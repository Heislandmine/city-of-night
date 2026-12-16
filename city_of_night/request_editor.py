"""制作者がWeb版から依頼を書き、下書きにするための処理。"""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

from .game import Request

# 育成目標の判定項目。値 → 表示
STATS = {
    "affection": "好感度",
    "B": "Bアビリティ",
    "C": "Cアビリティ",
    "V": "Vアビリティ",
    "A": "Aアビリティ",
    "M": "Mアビリティ",
}
# 1件の依頼に書ける育成目標の数の上限。フォームの件数を読むときに使う
MAX_GOALS = 100


@dataclass(frozen=True)
class GoalText:
    """入力中の育成目標。数値も入力した文字列のまま持つ。"""

    stat: str = "affection"
    target: str = ""
    reward: str = ""


@dataclass(frozen=True)
class RequestText:
    """入力中の依頼。prerequisite は前提依頼のID（なしは空欄）。

    disabled は新規受注の候補から外す（無効にする）かどうか。
    """

    title: str = ""
    description: str = ""
    character: str = ""
    days: str = ""
    goals: tuple[GoalText, ...] = (GoalText(),)
    bonus: str = "0"
    prerequisite: str = ""
    disabled: bool = False


def request_text(request: Request) -> RequestText:
    """読み込み済みの依頼を入力欄の値にする。"""
    return RequestText(
        request.title,
        request.description,
        request.character_id,
        str(request.days),
        tuple(GoalText(g.stat, str(g.target), str(g.reward)) for g in request.goals),
        str(request.bonus),
        request.prerequisite or "",
        request.disabled,
    )


def parse_request_form(form: Mapping[str, str]) -> RequestText:
    """編集画面の入力欄の値を依頼にする。件数が読めない・上限を超えると ValueError。"""
    count = int(form.get("goals", ""))
    if not 0 <= count <= MAX_GOALS:
        raise ValueError(count)
    return RequestText(
        form.get("title", ""),
        form.get("description", ""),
        form.get("character", ""),
        form.get("days", "").strip(),
        tuple(
            GoalText(
                form.get(f"goal-{n}-stat", ""),
                form.get(f"goal-{n}-target", "").strip(),
                form.get(f"goal-{n}-reward", "").strip(),
            )
            for n in range(1, count + 1)
        ),
        form.get("bonus", "").strip(),
        form.get("prerequisite", ""),
        "disabled" in form,
    )


def apply_goal_op(text: RequestText, op: str) -> RequestText:
    """目標の追加（add-goal）・削除（remove-goal:N）・並べ替え（goal-up:N、goal-down:N）。

    位置は1から数える。範囲外や知らない操作なら変えない。
    """
    name, _, arg = op.partition(":")
    goals = list(text.goals)
    if name == "add-goal":
        if len(goals) < MAX_GOALS:
            goals.append(GoalText())
        return replace(text, goals=tuple(goals))
    try:
        index = int(arg) - 1
    except ValueError:
        return text
    if not 0 <= index < len(goals):
        return text
    if name == "remove-goal":
        del goals[index]
    elif name == "goal-up" and index > 0:
        goals[index - 1], goals[index] = goals[index], goals[index - 1]
    elif name == "goal-down" and index < len(goals) - 1:
        goals[index + 1], goals[index] = goals[index], goals[index + 1]
    return replace(text, goals=tuple(goals))


def request_json(text: RequestText) -> dict[str, Any]:
    """下書きの記録に使う形。"""
    return {
        "title": text.title,
        "description": text.description,
        "character": text.character,
        "days": text.days,
        "goals": [
            {"stat": g.stat, "target": g.target, "reward": g.reward} for g in text.goals
        ],
        "bonus": text.bonus,
        "prerequisite": text.prerequisite,
        "disabled": text.disabled,
    }


def request_from_json(data: Mapping[str, Any]) -> RequestText:
    return RequestText(
        data["title"],
        data["description"],
        data["character"],
        data["days"],
        tuple(GoalText(**g) for g in data["goals"]),
        data["bonus"],
        data["prerequisite"],
        # 無効化を加える前（#82）の下書きにはない
        data.get("disabled", False),
    )


def _integer(text: str) -> int | None:
    try:
        return int(text)
    except ValueError:
        return None


def _goal_problems(goal: GoalText) -> list[str]:
    problems = []
    if goal.stat not in STATS:
        problems.append("判定項目を選んでください")
    target = _integer(goal.target)
    if target is None:
        problems.append("目標値が整数ではありません")
    elif goal.stat == "affection" and not -100 <= target <= 100:
        problems.append("好感度の目標値は-100以上100以下にしてください")
    elif goal.stat in STATS and goal.stat != "affection" and target < 0:
        problems.append("アビリティの目標値は0以上にしてください")
    reward = _integer(goal.reward)
    if reward is None:
        problems.append("報酬が整数ではありません")
    elif reward < 0:
        problems.append("報酬は0以上にしてください")
    return problems


def _cycle(request_id: str, prerequisites: Mapping[str, str | None]) -> list[str]:
    """request_id から前提依頼をたどって自分に戻る経路。戻らなければ空。"""
    path = [request_id]
    current = prerequisites.get(request_id)
    while current is not None and current not in path:
        path.append(current)
        current = prerequisites.get(current)
    return [*path, request_id] if current == request_id else []


def request_problems(
    request_id: str,
    text: RequestText,
    characters: set[str],
    prerequisites: Mapping[str, str | None],
) -> list[tuple[str, str]]:
    """ゲームに反映できない理由を、入力欄の名前（goal-2 など）との組で入力欄の順に返す。

    characters は対象にできる人物のID、prerequisites はほかの依頼のID → 前提依頼のID。
    参照切れと前提の循環は、この依頼の前提を text のものにした上で確かめる。
    """
    problems: list[tuple[str, str]] = []
    if not text.title.strip():
        problems.append(("title", "タイトルを入力してください"))
    if not text.description.strip():
        problems.append(("description", "説明を入力してください"))
    if not text.character:
        problems.append(("character", "対象人物を選んでください"))
    elif text.character not in characters:
        problems.append(("character", f"対象人物 {text.character} がいません"))
    days = _integer(text.days)
    if days is None:
        problems.append(("days", "契約期間が整数ではありません"))
    elif days < 1:
        problems.append(("days", "契約期間は1以上にしてください"))
    if not text.goals:
        problems.append(("goals", "育成目標がありません"))
    for n, goal in enumerate(text.goals, start=1):
        problems.extend((f"goal-{n}", reason) for reason in _goal_problems(goal))
    bonus = _integer(text.bonus)
    if bonus is None:
        problems.append(("bonus", "全達成ボーナスが整数ではありません"))
    elif bonus < 0:
        problems.append(("bonus", "全達成ボーナスは0以上にしてください"))
    prerequisite = text.prerequisite or None
    graph = {**prerequisites, request_id: prerequisite}
    if prerequisite is not None and prerequisite not in graph:
        problems.append(("prerequisite", f"前提依頼 {prerequisite} がありません"))
    elif cycle := _cycle(request_id, graph):
        route = " → ".join(cycle)
        problems.append(("prerequisite", f"前提依頼が循環しています（{route}）"))
    return problems
