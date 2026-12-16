import json
import os
import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from tempfile import NamedTemporaryFile
from types import MappingProxyType

from .dialogue import Dialogue

_DEFAULT_CHARACTER_ID = "akari"


@dataclass(frozen=True)
class Character:
    name: str
    affection: float
    experience: MappingProxyType[str, float]
    ability_levels: MappingProxyType[str, int]
    traits: tuple[str, ...] = ()
    marks: tuple[str, ...] = ()
    character_id: str = _DEFAULT_CHARACTER_ID


def write_json(path: Path, data: object) -> None:
    """一時ファイルに書いてから置き換え、失敗時に元のファイルを残す。"""
    temporary_path = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as temporary:
            temporary_path = Path(temporary.name)
            json.dump(data, temporary, ensure_ascii=False)
        os.replace(temporary_path, path)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def _grow(character: Character) -> Character:
    experience = character.experience["M"]
    level = sum(experience >= threshold for threshold in (30, 70, 120))
    if character.ability_levels["M"] >= level:
        return character
    levels = dict(character.ability_levels)
    levels["M"] = level
    return replace(character, ability_levels=MappingProxyType(levels))


@dataclass
class SessionResults:
    affection_change: float = 0
    gained_experience: dict[str, float] = field(
        default_factory=lambda: dict.fromkeys("BCVAM", 0.0)
    )


@dataclass(frozen=True)
class ActionRecord:
    name: str
    command_id: str
    success: bool


@dataclass(frozen=True)
class EndResults:
    affection_change: float
    gained_experience: MappingProxyType[str, float]
    marks: tuple[str, ...] = ()
    traits: tuple[str, ...] = ()


@dataclass(frozen=True)
class EndState:
    mood: float
    history: tuple[ActionRecord, ...]
    results: EndResults


type BeforeUpdate = Callable[[Character, EndState], EndState]
type AfterUpdate = Callable[[Character, EndState], Character]


@dataclass(frozen=True)
class KissCondition:
    minimum_affection: int
    difficulty: int


_KISS_CONDITIONS = (KissCondition(80, 20), KissCondition(50, 35), KissCondition(30, 50))


@dataclass(frozen=True)
class TurnDetails:
    power: float | None
    rejection: float | None
    base_m: float
    mood_multiplier: float
    ability_multiplier: float
    direct_mood: float
    indirect_mood: float
    affection: float
    kiss_condition: KissCondition | None = None
    pleasure_m: float = 0


@dataclass(frozen=True)
class AutomaticResponse:
    name: str
    command_id: str
    line: str
    mood_after: float
    # 体力を扱わない単体セッションでは None
    stamina_after: int | None = None


@dataclass(frozen=True)
class _AutomaticCommand:
    name: str
    command_id: str
    line: str
    mood: float


_ITEMS = {
    "香水": _AutomaticCommand("香水", "perfume", "「いい香りだね」", 10),
    "アクセサリー": _AutomaticCommand(
        "アクセサリー", "accessory", "「きらきらしてるね」", 5
    ),
}
# 正は回復、負は消費。未記載のコマンドでは体力は変化しない。
_STAMINA_CHANGES = {"talk": -5, "kiss": -10, "perfume": -1, "accessory": -1}
_ENVIRONMENT = (
    _AutomaticCommand("照明", "light", "「落ち着く明るさだね」", 5),
    _AutomaticCommand("BGM", "bgm", "「この曲、好きだな」", 5),
)


def voiced_commands() -> dict[str, str]:
    """装着・環境の口上の台詞表に使うコマンドIDと、セッションのボタンと同じ表示名。

    切り替え（装着・解除、オン・オフ）と自動実行の口上で、成否は常に成功。
    """
    names: dict[str, str] = {}
    for item in _ITEMS.values():
        names["equip_" + item.command_id] = item.name + "装着"
        names["remove_" + item.command_id] = item.name + "解除"
    for source in _ENVIRONMENT:
        names["enable_" + source.command_id] = source.name + "オン"
        names["disable_" + source.command_id] = source.name + "オフ"
    for automatic in (*_ITEMS.values(), *_ENVIRONMENT):
        names[automatic.command_id] = automatic.name
    return names


@dataclass(frozen=True)
class Response:
    action: ActionRecord
    line: str
    details: TurnDetails
    automatic: tuple[AutomaticResponse, ...] = ()


@dataclass(frozen=True)
class _Effect:
    mood: float = 0
    affection: float = 0
    pleasure_m: float = 0
    rejection: float | None = None


def kiss_condition(affection: float) -> KissCondition | None:
    for condition in _KISS_CONDITIONS:
        if affection >= condition.minimum_affection:
            return condition
    return None


@dataclass
class Session:
    character: Character
    commands: tuple[str, ...] = ("会話", "キス")
    mood: float = 20
    lubrication: float = 0
    pleasure: dict[str, float] = field(
        default_factory=lambda: dict.fromkeys("BCVAM", 0.0)
    )
    history: tuple[ActionRecord, ...] = ()
    results: SessionResults = field(default_factory=SessionResults)
    save_path: Path | None = None
    equipped: tuple[str, ...] = ()
    environment: set[str] = field(default_factory=set)
    priorities: dict[str, int] = field(default_factory=dict)
    # None は体力を扱わない単体セッションを表す。
    stamina: int | None = None
    max_stamina: int | None = None
    stamina_changes: dict[str, int] = field(default_factory=_STAMINA_CHANGES.copy)
    # 人物と同じコンテンツディレクトリから読み込んだ、その人物の台詞
    dialogue: Dialogue = field(kw_only=True, repr=False, compare=False)
    # 最初に一致した条件の候補から1件選ぶ。テストでは抽選結果を制御できる。
    choose_line: Callable[[Sequence[str]], str] = field(
        default=random.choice, kw_only=True, repr=False, compare=False
    )
    _finished: bool = field(default=False, init=False)

    def _ensure_active(self) -> None:
        if self._finished:
            raise ValueError("このセッションは終了しています。")

    def finish(
        self,
        *,
        before_update: tuple[BeforeUpdate, ...] = (),
        after_update: tuple[AfterUpdate, ...] = (),
    ) -> Character:
        """各イベントの戻り値を定義順に引き継ぎ、最後に一括保存する。"""
        self._ensure_active()
        if self.stamina is None and not self.history:
            raise ValueError("1ターン目の応答後から終了できます。")
        before = self.character
        state = EndState(
            self.mood,
            self.history,
            EndResults(
                self.results.affection_change,
                MappingProxyType(self.results.gained_experience.copy()),
            ),
        )
        for event in before_update:
            state = event(before, state)
        results = replace(
            state.results,
            gained_experience=MappingProxyType(dict(state.results.gained_experience)),
        )
        state = replace(state, results=results)
        experience = {
            part: value + results.gained_experience[part]
            for part, value in before.experience.items()
        }
        after = replace(
            before,
            experience=MappingProxyType(experience),
            affection=max(-100, min(100, before.affection + results.affection_change)),
        )
        after = replace(
            _grow(after),
            marks=tuple(dict.fromkeys(before.marks + results.marks)),
            traits=tuple(dict.fromkeys(before.traits + results.traits)),
        )
        for update in after_update:
            after = update(after, state)
        if after.experience["M"] != experience["M"]:
            after = _grow(after)
        if self.save_path is not None:
            data = {
                "character_id": after.character_id,
                "name": after.name,
                "experience": dict(after.experience),
                "affection": after.affection,
                "ability_levels": dict(after.ability_levels),
                "traits": after.traits,
                "marks": after.marks,
            }
            write_json(self.save_path, data)
        self._finished = True
        return after

    @property
    def switches(self) -> dict[str, _AutomaticCommand]:
        return {
            item.name + ("解除" if item.name in self.equipped else "装着"): item
            for item in _ITEMS.values()
        } | {
            source.name
            + ("オフ" if source.name in self.environment else "オン"): source
            for source in _ENVIRONMENT
        }

    @property
    def exhausted(self) -> bool:
        return self.stamina is not None and self.stamina < 0

    def play_turn(self, command: str) -> Response:
        self._ensure_active()
        if self.exhausted:
            raise ValueError("体力が尽きたため、セッションを終了してください。")
        switch = self.switches.get(command)
        power = None
        condition = None
        if switch:
            if switch in _ENVIRONMENT:
                prefix = "disable_" if switch.name in self.environment else "enable_"
            else:
                prefix = "remove_" if switch.name in self.equipped else "equip_"
            action = ActionRecord(command, prefix + switch.command_id, True)
        elif command not in self.commands:
            raise ValueError(f"未対応のコマンドです。{command}")
        elif command == "会話":
            action = ActionRecord(command, "talk", True)
        else:
            power = self.mood
            condition = kiss_condition(self.character.affection)
            action = ActionRecord(
                command, "kiss", condition is not None and power >= condition.difficulty
            )

        automatic = tuple(self._execute_auto(item) for item in self._collect_auto())
        if switch:
            response = self._switch(action, switch)
        else:
            response = self._respond(action, power, condition)
        if action.success:
            self._change_stamina(action.command_id)
        self.history += (action,)
        return replace(response, automatic=automatic)

    def _change_stamina(self, command_id: str) -> None:
        if self.stamina is not None:
            self.stamina += self.stamina_changes.get(command_id, 0)
            if self.max_stamina is not None:
                self.stamina = min(self.max_stamina, self.stamina)

    def _collect_auto(self) -> list[_AutomaticCommand]:
        automatic = tuple(_ITEMS[name] for name in self.equipped) + tuple(
            sorted(
                (source for source in _ENVIRONMENT if source.name in self.environment),
                key=lambda source: source.command_id,
            )
        )
        # 安定ソートで同順位の装着順・環境のID順を保つ。
        return sorted(automatic, key=lambda a: -self.priorities.get(a.command_id, 0))

    def _execute_auto(self, item: _AutomaticCommand) -> AutomaticResponse:
        self.mood = min(100, self.mood + item.mood)
        self._change_stamina(item.command_id)
        line = self._choose(item.command_id, "success", item.line)
        return AutomaticResponse(
            item.name, item.command_id, line, self.mood, self.stamina
        )

    def _switch(self, action: ActionRecord, switch: _AutomaticCommand) -> Response:
        if switch in _ENVIRONMENT:
            self.environment.symmetric_difference_update({switch.name})
            line = f"「{action.name}にしたよ」"
        elif switch.name in self.equipped:
            self.equipped = tuple(name for name in self.equipped if name != switch.name)
            line = f"「{switch.name}を外したよ」"
        else:
            self.equipped += (switch.name,)
            line = f"「{switch.name}をつけたよ」"
        line = self._choose(action.command_id, "success", line)
        return Response(action, line, TurnDetails(None, None, 0, 1, 1, 0, 0, 0))

    def _choose(self, command_id: str, outcome: str, fixed: str) -> str:
        """人物の台詞表から口上を選ぶ。台詞表がなければ fixed を使う。"""
        table = self.dialogue.get(command_id, {}).get(outcome)
        if table is None:
            return fixed
        return self.choose_line(
            table.candidates(self.character.affection, self.character.ability_levels)
        )

    def _respond(
        self, action: ActionRecord, power: float | None, condition: KissCondition | None
    ) -> Response:
        kiss = action.command_id == "kiss"
        base_m = 0.05 if kiss else 0
        ability = 1 + self.character.ability_levels["M"] * 0.1
        multiplier = 1.0
        if not action.success:
            effect = _Effect()
        else:
            rejection = (
                max(0, condition.difficulty * 1.2 - self.mood)
                if condition is not None
                else 0
            )
            multiplier = max(0, 1 + (self.mood - 50 - rejection) / 100)
            effect = _Effect(
                mood=10 if kiss else 40,
                affection=10 if kiss else 5,
                pleasure_m=base_m * multiplier * ability,
                rejection=rejection,
            )

        indirect = effect.pleasure_m * 20 - (effect.rejection or 0)
        self.mood = min(100, max(0, self.mood + effect.mood + indirect))
        self.lubrication = min(1, self.lubrication + effect.pleasure_m * 0.5)
        self.pleasure["M"] = (self.pleasure["M"] + effect.pleasure_m) % 1
        self.results.affection_change += effect.affection
        self.results.gained_experience["M"] += effect.pleasure_m * 100

        outcome = "success" if action.success else "failure"
        line = self.choose_line(
            self.dialogue[action.command_id][outcome].candidates(
                self.character.affection, self.character.ability_levels
            )
        )
        details = TurnDetails(
            power,
            effect.rejection,
            base_m,
            multiplier,
            ability,
            effect.mood,
            indirect,
            effect.affection,
            condition,
            effect.pleasure_m,
        )
        return Response(action, line, details)


def start_session(
    content_dir: Path, save_path: Path | None = None, *, new_game: bool = False
) -> Session:
    """キャラクターと台詞をどちらも content_dir から読み込んで単体セッションを始める。"""
    from .game import load_definitions

    definitions = load_definitions(content_dir)
    if not new_game and save_path is not None and save_path.exists():
        data = json.loads(save_path.read_text(encoding="utf-8"))
        character = Character(
            name=data["name"],
            experience=MappingProxyType(data["experience"]),
            affection=data["affection"],
            ability_levels=MappingProxyType(data["ability_levels"]),
            traits=tuple(data["traits"]),
            marks=tuple(data["marks"]),
            character_id=data.get("character_id", _DEFAULT_CHARACTER_ID),
        )
    else:
        definition = definitions.characters[_DEFAULT_CHARACTER_ID]
        character = Character(
            name=definition.profile.name,
            affection=definition.affection,
            experience=definition.experience,
            ability_levels=MappingProxyType(dict.fromkeys(definition.experience, 0)),
        )
    dialogue = definitions.dialogues.get(character.character_id)
    if dialogue is None:
        raise ValueError(f"台詞がありません。{character.character_id!r}")
    return Session(save_path=save_path, character=character, dialogue=dialogue)
