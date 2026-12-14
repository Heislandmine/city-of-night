import json
from dataclasses import dataclass, replace
from pathlib import Path
from types import MappingProxyType

from . import Character, Session

_DAILY_RECOVERY = 20
_REST_RECOVERY = 30


@dataclass(frozen=True)
class Profile:
    name: str
    age: int
    job: str
    intro: str


@dataclass(frozen=True)
class CharacterDefinition:
    profile: Profile
    affection: float
    experience: MappingProxyType[str, float]
    max_stamina: int


@dataclass(frozen=True)
class Goal:
    stat: str
    target: int
    reward: int


@dataclass(frozen=True)
class Request:
    id: str
    title: str
    description: str
    character_id: str
    days: int
    goals: tuple[Goal, ...]
    bonus: int = 0
    prerequisite: str | None = None


@dataclass(frozen=True)
class Definitions:
    characters: MappingProxyType[str, CharacterDefinition]
    requests: MappingProxyType[str, Request]


def load_definitions(directory: Path = Path(__file__).parent) -> Definitions:
    characters = {
        path.stem: json.loads(path.read_text(encoding="utf8"))
        for path in sorted((directory / "characters").iterdir())
        if path.is_file() and path.suffix == ".json"
    }
    requests = json.loads((directory / "requests.json").read_text(encoding="utf8"))
    return Definitions(
        MappingProxyType(
            {
                key: CharacterDefinition(
                    Profile(**row["profile"]),
                    row["affection"],
                    MappingProxyType(row["experience"]),
                    row["max_stamina"],
                )
                for key, row in characters.items()
            }
        ),
        MappingProxyType(
            {
                key: Request(
                    id=key,
                    goals=tuple(Goal(**goal) for goal in row.pop("goals")),
                    **row,
                )
                for key, row in requests.items()
            }
        ),
    )


@dataclass(frozen=True)
class Person:
    character: Character
    stamina: int


@dataclass(frozen=True)
class Offer:
    id: str
    title: str
    description: str
    profile: Profile
    days: int
    goals: tuple[Goal, ...]
    bonus: int


@dataclass
class Contract:
    offer: Offer
    remaining_days: int
    stamina: int
    max_stamina: int
    affection: float
    ability_levels: MappingProxyType[str, int]
    achieved: tuple[bool, ...]


@dataclass(frozen=True)
class Settlement:
    offer: Offer
    achieved: tuple[bool, ...]
    payment: int


@dataclass
class Game:
    definitions: Definitions
    people: dict[str, Person]
    finished: dict[str, bool]
    day: int = 1
    money: int = 0
    trained_id: str | None = None

    active: Offer | None = None
    accepted_day: int = 0
    session: Session | None = None

    @property
    def session_done(self) -> bool:
        return self.trained_id is not None

    @property
    def prototype_finished(self) -> bool:
        return self.active is None and not self.available_requests()

    def update_person(self, character: Character, stamina: int) -> None:
        self.people[character.character_id] = Person(character, stamina)

    def available_requests(self) -> list[Offer]:
        return [
            Offer(
                r.id,
                r.title,
                r.description,
                self.definitions.characters[r.character_id].profile,
                r.days,
                r.goals,
                r.bonus,
            )
            for r in self.definitions.requests.values()
            if r.id not in self.finished
            and (r.prerequisite is None or self.finished.get(r.prerequisite, False))
        ]

    def accept_request(self, request_id: str) -> None:
        if self.active is not None:
            raise ValueError("すでに契約中です")
        offer = next((o for o in self.available_requests() if o.id == request_id), None)
        if offer is None:
            raise ValueError("候補にない依頼です")
        self.active = offer
        self.accepted_day = self.day

    def start_session(self) -> Session:
        contract = self.current_contract()
        if contract is None:
            raise ValueError("契約中の依頼がありません")
        if self.session is not None:
            raise ValueError("進行中のセッションがあります")
        if self.session_done:
            raise ValueError("本日のセッションは実施済みです")
        key = self.definitions.requests[contract.offer.id].character_id
        self.session = Session(
            self.people[key].character,
            stamina=contract.stamina,
            max_stamina=contract.max_stamina,
        )
        return self.session

    def next_day(self) -> Settlement | None:
        if self.session is not None:
            raise ValueError("進行中のセッションがあります")
        contract = self.current_contract()
        expiring = contract is not None and contract.remaining_days == 1
        settlement = self.settle() if expiring else None
        for key, person in self.people.items():
            recovery = _DAILY_RECOVERY
            if key != self.trained_id:
                recovery += _REST_RECOVERY
            limit = self.definitions.characters[key].max_stamina
            self.people[key] = replace(
                person, stamina=min(limit, person.stamina + recovery)
            )
        self.day += 1
        self.trained_id = None
        return settlement

    def finish_session(self) -> Character:
        session = self.session
        if session is None or session.stamina is None:
            raise ValueError("進行中のセッションがありません")
        after = session.finish()
        self.update_person(after, 1 if session.exhausted else session.stamina)
        self.session = None
        self.trained_id = after.character_id
        return after

    def settle(self) -> Settlement:
        contract = self.current_contract()
        if contract is None:
            raise ValueError("契約中の依頼がありません")
        if self.session is not None:
            raise ValueError("進行中のセッションがあります")
        offer = contract.offer
        completed = all(contract.achieved)
        payment = sum(
            goal.reward
            for goal, achieved in zip(offer.goals, contract.achieved, strict=True)
            if achieved
        )
        if completed:
            payment += offer.bonus
        self.money += payment
        self.finished[offer.id] = completed
        self.active = None
        return Settlement(offer, contract.achieved, payment)

    def current_contract(self) -> Contract | None:
        offer = self.active
        if offer is None:
            return None
        key = self.definitions.requests[offer.id].character_id
        person = self.people[key]
        character = person.character
        achieved = tuple(
            (
                character.affection
                if goal.stat == "affection"
                else character.ability_levels[goal.stat]
            )
            >= goal.target
            for goal in offer.goals
        )
        return Contract(
            offer,
            offer.days - (self.day - self.accepted_day),
            person.stamina,
            self.definitions.characters[key].max_stamina,
            character.affection,
            character.ability_levels,
            achieved,
        )


def new_game(definitions: Definitions | None = None) -> Game:
    data = definitions or load_definitions()
    people = {
        key: Person(
            Character(
                d.profile.name,
                d.affection,
                d.experience,
                MappingProxyType(dict.fromkeys(d.experience, 0)),
                character_id=key,
            ),
            d.max_stamina,
        )
        for key, d in data.characters.items()
    }
    return Game(data, people, {})
