import json
import os
import random
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from tempfile import NamedTemporaryFile
from types import MappingProxyType

from .command_data import PARTS, CommandDefinition, Tier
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


def _parts(value: float = 0) -> MappingProxyType[str, float]:
    return MappingProxyType(dict.fromkeys(PARTS, value))


@dataclass(frozen=True)
class TurnDetails:
    power: float | None
    rejection: float | None
    # 部位 → 基本効果量
    base: Mapping[str, float]
    mood_multiplier: float
    # 部位 → 快感のアビリティ補正
    ability_multipliers: Mapping[str, float]
    direct_mood: float
    indirect_mood: float
    affection: float
    tier: Tier | None = None
    # 部位 → 今回のアクションで生じた快感
    pleasure: Mapping[str, float] = field(default_factory=_parts)
    # 段階の判定を持つコマンドの段階。常に成功するコマンドでは空
    tiers: tuple[Tier, ...] = ()


@dataclass(frozen=True)
class AutomaticResponse:
    name: str
    command_id: str
    line: str
    mood_after: float
    # 体力を扱わない単体セッションでは None
    stamina_after: int | None = None
    lubrication_after: float = 0
    # 成功と同じ計算の過程。効果量・直接効果の表示に使う
    details: TurnDetails | None = None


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
    pleasure: Mapping[str, float] = field(default_factory=_parts)
    rejection: float | None = None


@dataclass
class Session:
    character: Character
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
    # コマンドID → 体力の増減。正は回復、負は消費。初期値はコマンドの定義から作る
    stamina_changes: dict[str, int] = field(init=False)
    # 人物と同じコンテンツディレクトリから読み込んだ、その人物の台詞
    dialogue: Dialogue = field(kw_only=True, repr=False, compare=False)
    # 最初に一致した条件の候補から1件選ぶ。テストでは抽選結果を制御できる。
    choose_line: Callable[[Sequence[str]], str] = field(
        default=random.choice, kw_only=True, repr=False, compare=False
    )
    # コマンドID → 定義。記載順がメニューの並び順
    command_definitions: Mapping[str, CommandDefinition] = field(
        kw_only=True, repr=False, compare=False
    )
    _finished: bool = field(default=False, init=False)

    def __post_init__(self) -> None:
        self.stamina_changes = {
            key: command.stamina
            for key, command in self.command_definitions.items()
            if command.stamina
        }

    @property
    def commands(self) -> tuple[str, ...]:
        """選べる基本コマンドの名前。無効なコマンドは含めない。"""
        return tuple(
            command.name
            for command in self.command_definitions.values()
            if command.category == "basic" and not command.disabled
        )

    def _basic(self, name: str) -> CommandDefinition:
        return next(
            command
            for command in self.command_definitions.values()
            if command.category == "basic"
            and not command.disabled
            and command.name == name
        )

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

    def _enabled(self, category: str) -> list[CommandDefinition]:
        return [
            command
            for command in self.command_definitions.values()
            if command.category == category and not command.disabled
        ]

    @property
    def switches(self) -> dict[str, CommandDefinition]:
        """切り替えの表示名（「香水装着」「照明オフ」など）→ 装着・環境のコマンド。"""
        return {
            item.name + ("解除" if item.name in self.equipped else "装着"): item
            for item in self._enabled("item")
        } | {
            source.name
            + ("オフ" if source.name in self.environment else "オン"): source
            for source in self._enabled("environment")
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
        tier = None
        if switch:
            definition = switch
            if switch.category == "environment":
                prefix = "disable_" if switch.name in self.environment else "enable_"
            else:
                prefix = "remove_" if switch.name in self.equipped else "equip_"
            action = ActionRecord(command, prefix + switch.command_id, True)
        elif command not in self.commands:
            raise ValueError(f"未対応のコマンドです。{command}")
        else:
            definition = self._basic(command)
            success = True
            if definition.tiers is not None:
                power = self.mood
                tier = definition.tier(self.character.affection)
                success = tier is not None and power >= tier.difficulty
            action = ActionRecord(command, definition.command_id, success)

        automatic = tuple(self._execute_auto(item) for item in self._collect_auto())
        if switch:
            response = self._switch(action, switch)
        else:
            response = self._respond(action, definition, power, tier)
        self.history += (action,)
        return replace(response, automatic=automatic)

    def _change_stamina(self, command_id: str) -> None:
        if self.stamina is not None:
            self.stamina += self.stamina_changes.get(command_id, 0)
            if self.max_stamina is not None:
                self.stamina = min(self.max_stamina, self.stamina)

    def _collect_auto(self) -> list[CommandDefinition]:
        items = {item.name: item for item in self._enabled("item")}
        automatic = tuple(items[name] for name in self.equipped if name in items) + (
            tuple(
                sorted(
                    (
                        source
                        for source in self._enabled("environment")
                        if source.name in self.environment
                    ),
                    key=lambda source: source.command_id,
                )
            )
        )
        # 安定ソートで同順位の装着順・環境のID順を保つ。
        return sorted(automatic, key=lambda a: -self.priorities.get(a.command_id, 0))

    def _execute_auto(self, item: CommandDefinition) -> AutomaticResponse:
        """自動実行は成否判定をせず、基本コマンドの成功と同じ計算で効果を反映する。"""
        details = self._apply(item, True, None)
        self._change_stamina(item.command_id)
        line = self._choose(item.command_id, "success", item.fixed_lines["success"])
        return AutomaticResponse(
            item.name,
            item.command_id,
            line,
            self.mood,
            self.stamina,
            self.lubrication,
            details,
        )

    def _switch(self, action: ActionRecord, switch: CommandDefinition) -> Response:
        if switch.category == "environment":
            self.environment.symmetric_difference_update({switch.name})
            line = f"「{action.name}にしたよ」"
        elif switch.name in self.equipped:
            self.equipped = tuple(name for name in self.equipped if name != switch.name)
            line = f"「{switch.name}を外したよ」"
        else:
            self.equipped += (switch.name,)
            line = f"「{switch.name}をつけたよ」"
        # 口上を選ぶ前に体力を増減し、体力の条件を増減後の値で判定する。
        self._change_stamina(action.command_id)
        line = self._choose(action.command_id, "success", (line,))
        return Response(
            action, line, TurnDetails(None, None, _parts(), 1, _parts(1), 0, 0, 0)
        )

    def _choose(self, command_id: str, outcome: str, fixed: Sequence[str]) -> str:
        """人物の台詞表から口上を選ぶ。台詞表がなければ固定文から選ぶ。

        どちらもなければ口上を出さない（空文字）。
        """
        table = self.dialogue.get(command_id, {}).get(outcome)
        if table is not None:
            fixed = table.candidates(self._condition_values())
        return self.choose_line(fixed) if fixed else ""

    def _condition_values(self) -> dict[str, float]:
        """台詞の規則の判定項目の値。好感度とアビリティは開始時、ほかは今の値。"""
        values: dict[str, float] = {
            "affection": self.character.affection,
            "mood": self.mood,
            "lubrication": self.lubrication,
        }
        for part, level in self.character.ability_levels.items():
            values[f"ability.{part}"] = level
        for part, value in self.pleasure.items():
            values[f"pleasure.{part}"] = value
        if self.stamina is not None:
            values["stamina"] = self.stamina
        return values

    def _apply(
        self, command: CommandDefinition, success: bool, tier: Tier | None
    ) -> TurnDetails:
        """成否に応じた効果をセッション状態と成果に反映し、計算過程を返す。"""
        levels = self.character.ability_levels
        abilities = MappingProxyType({part: 1 + levels[part] * 0.1 for part in PARTS})
        multiplier = 1.0
        if not success:
            effect = _Effect()
        else:
            rejection = (
                max(0, tier.difficulty * 1.2 - self.mood) if tier is not None else 0
            )
            multiplier = max(0, 1 + (self.mood - 50 - rejection) / 100)
            effect = _Effect(
                mood=command.mood,
                affection=command.affection,
                pleasure=MappingProxyType(
                    {
                        part: command.effects[part] * multiplier * abilities[part]
                        for part in PARTS
                    }
                ),
                rejection=rejection,
            )

        total = sum(effect.pleasure.values())
        indirect = total * 20 - (effect.rejection or 0)
        self.mood = min(100, max(0, self.mood + effect.mood + indirect))
        self.lubrication = min(1, self.lubrication + total * 0.5)
        for part, value in effect.pleasure.items():
            self.pleasure[part] = (self.pleasure[part] + value) % 1
            self.results.gained_experience[part] += value * 100
        self.results.affection_change += effect.affection
        return TurnDetails(
            None,
            effect.rejection,
            command.effects,
            multiplier,
            abilities,
            effect.mood,
            indirect,
            effect.affection,
            tier,
            effect.pleasure,
            command.tiers or (),
        )

    def _respond(
        self,
        action: ActionRecord,
        command: CommandDefinition,
        power: float | None,
        tier: Tier | None,
    ) -> Response:
        details = replace(self._apply(command, action.success, tier), power=power)
        # 口上を選ぶ前に成功時の体力を増減し、体力の条件を増減後の値で判定する。
        if action.success:
            self._change_stamina(action.command_id)
        outcome = "success" if action.success else "failure"
        line = self._choose(
            command.command_id, outcome, command.fixed_lines.get(outcome, ())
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
    return Session(
        save_path=save_path,
        character=character,
        dialogue=dialogue,
        command_definitions=definitions.commands,
    )
