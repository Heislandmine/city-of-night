from dataclasses import dataclass, field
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


@dataclass
class Session:
    character: Character
    commands: tuple[str, ...] = ("会話", "キス")
    mood: float = 20
    lubrication: float = 0
    pleasure: dict[str, float] = field(
        default_factory=lambda: dict.fromkeys("BCVAM", 0.0)
    )
    history: tuple[object, ...] = ()
    results: SessionResults = field(default_factory=SessionResults)


def start_session() -> Session:
    return Session(
        character=Character(
            name="アカリ",
            affection=30,
            experience=MappingProxyType(dict.fromkeys("BCVAM", 0.0)),
            ability_levels=MappingProxyType(dict.fromkeys("BCVAM", 0)),
        )
    )
