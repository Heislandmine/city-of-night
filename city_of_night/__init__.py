import json
import os
from dataclasses import dataclass, field, replace
from pathlib import Path
from tempfile import NamedTemporaryFile
from types import MappingProxyType


@dataclass(frozen=True)
class Character:
    name: str
    affection: float
    experience: MappingProxyType[str, float]
    ability_levels: MappingProxyType[str, int]
    traits: tuple[str, ...] = ()
    marks: tuple[str, ...] = ()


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
class TurnDetails:
    power: float | None
    rejection: float | None
    base_m: float
    mood_multiplier: float
    ability_multiplier: float
    direct_mood: float
    indirect_mood: float
    affection: float


@dataclass(frozen=True)
class Response:
    action: ActionRecord
    line: str
    details: TurnDetails


@dataclass(frozen=True)
class _Effect:
    mood: float = 0
    affection: float = 0
    pleasure_m: float = 0
    rejection: float | None = None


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
    _finished: bool = field(default=False, init=False)

    def _ensure_active(self) -> None:
        if self._finished:
            raise ValueError("このセッションは終了しています。")

    def finish(self) -> Character:
        self._ensure_active()
        if not self.history:
            raise ValueError("1ターン目の応答後から終了できます。")
        before = self.character
        experience = {
            part: value + self.results.gained_experience[part]
            for part, value in before.experience.items()
        }
        after = replace(
            before,
            experience=MappingProxyType(experience),
            affection=max(
                -100, min(100, before.affection + self.results.affection_change)
            ),
        )
        if self.save_path is not None:
            data = {
                "name": after.name,
                "experience": experience,
                "affection": after.affection,
                "ability_levels": dict(after.ability_levels),
                "traits": after.traits,
                "marks": after.marks,
            }
            temporary_path = None
            try:
                with NamedTemporaryFile(
                    mode="w", encoding="utf-8", dir=self.save_path.parent, delete=False
                ) as temporary:
                    temporary_path = Path(temporary.name)
                    json.dump(data, temporary, ensure_ascii=False)
                os.replace(temporary_path, self.save_path)
            finally:
                if temporary_path is not None:
                    temporary_path.unlink(missing_ok=True)
        self._finished = True
        return after

    def play_turn(self, command: str) -> Response:
        self._ensure_active()
        if command not in self.commands:
            raise ValueError(f"未対応のコマンドです。{command}")
        if command == "会話":
            action = ActionRecord(command, "talk", True)
        else:
            action = ActionRecord(
                command, "kiss", self.mood >= 50 and self.character.affection >= 30
            )

        response = self._respond(action)
        self.history += (action,)
        return response

    def _respond(self, action: ActionRecord) -> Response:
        kiss = action.command_id == "kiss"
        power = self.mood if kiss else None
        base_m = 0.05 if kiss else 0
        ability = 1 + self.character.ability_levels["M"] * 0.1
        multiplier = 1.0
        if not action.success:
            effect = _Effect()
        else:
            rejection = max(0, 50 * 1.2 - self.mood) if kiss else 0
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

        if not kiss:
            line = "「ふふっ、そうなんだ」"
        elif action.success:
            line = "「……ちょっと照れるね」"
        else:
            line = "「……まだ、そういう気分じゃないの」"
        details = TurnDetails(
            power,
            effect.rejection,
            base_m,
            multiplier,
            ability,
            effect.mood,
            indirect,
            effect.affection,
        )
        return Response(action, line, details)


def start_session(save_path: Path | None = None) -> Session:
    if save_path is not None and save_path.exists():
        data = json.loads(save_path.read_text(encoding="utf-8"))
        return Session(
            save_path=save_path,
            character=Character(
                name=data["name"],
                experience=MappingProxyType(data["experience"]),
                affection=data["affection"],
                ability_levels=MappingProxyType(data["ability_levels"]),
                traits=tuple(data["traits"]),
                marks=tuple(data["marks"]),
            ),
        )
    return Session(
        save_path=save_path,
        character=Character(
            name="アカリ",
            affection=30,
            experience=MappingProxyType(dict.fromkeys("BCVAM", 0.0)),
            ability_levels=MappingProxyType(dict.fromkeys("BCVAM", 0)),
        ),
    )
