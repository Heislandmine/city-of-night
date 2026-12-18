import json
import random
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import MappingProxyType
from typing import Literal

from . import Character, EndState, Session, write_json
from .command_data import CommandDefinition, CommandFormatError, parse_commands
from .dialogue import Dialogue, parse_dialogue

_DAILY_RECOVERY = 20
_REST_RECOVERY = 30
_MANUAL_SLOTS = range(1, 11)

type Slot = int | Literal["auto"]


def _slot_path(save_dir: Path, slot: Slot) -> Path:
    if slot == "auto":
        return save_dir / "auto.json"
    if slot not in _MANUAL_SLOTS:
        raise ValueError("手動保存の枠は1〜10で指定してください")
    return save_dir / f"slot{slot}.json"


def has_save(save_dir: Path, slot: Slot = "auto") -> bool:
    return _slot_path(save_dir, slot).is_file()


@dataclass(frozen=True)
class SaveSummary:
    """保存枠の要約。readable が偽なら日付と所持金を読めない保存データ。"""

    day: int
    money: int
    readable: bool = True


_UNREADABLE = SaveSummary(0, 0, readable=False)


def saved_slots(save_dir: Path) -> dict[Slot, SaveSummary | None]:
    """自動枠と手動枠1〜10の保存内容の要約を返す。空き枠はNoneになる。"""
    result: dict[Slot, SaveSummary | None] = {}
    for slot in ("auto", *_MANUAL_SLOTS):
        path = _slot_path(save_dir, slot)
        if not path.is_file():
            result[slot] = None
            continue
        try:
            data = json.loads(path.read_text(encoding="utf8"))
            result[slot] = SaveSummary(int(data["day"]), int(data["money"]))
        except OSError, UnicodeDecodeError, ValueError, KeyError, TypeError:
            # 一覧は開けるようにし、その枠だけ読めないと示す
            result[slot] = _UNREADABLE
    return result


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
    # 無効な人物の依頼は新規受注の候補に出さない。IDと定義は残す
    disabled: bool = False
    initial_traits: tuple[str, ...] = ()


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
    # 無効な依頼は新規受注の候補に出さない。IDと定義は残す
    disabled: bool = False


@dataclass(frozen=True)
class TraitDefinition:
    id: str
    name: str
    description: str = ""
    disabled: bool = False


@dataclass(frozen=True)
class Definitions:
    characters: MappingProxyType[str, CharacterDefinition]
    requests: MappingProxyType[str, Request]
    dialogues: MappingProxyType[str, Dialogue]
    # コマンドID → 定義。記載順がメニューの並び順
    commands: Mapping[str, CommandDefinition]
    traits: Mapping[str, TraitDefinition]


class TraitFormatError(ValueError):
    """素質の定義を読み込めない。"""


def _load_traits(path: Path) -> Mapping[str, TraitDefinition]:
    try:
        rows = json.loads(path.read_text(encoding="utf8"))
    except FileNotFoundError:
        raise TraitFormatError(f"素質の定義がありません：{path}") from None
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise TraitFormatError(f"素質の定義を読めません：{path}：{error}") from None
    if not isinstance(rows, list):
        raise TraitFormatError(f"{path} は素質の配列で書いてください")
    traits: dict[str, TraitDefinition] = {}
    names: set[str] = set()
    for index, row in enumerate(rows, 1):
        where = f"{path} の {index} 件目"
        if not isinstance(row, dict):
            raise TraitFormatError(f"{where} は素質の定義で書いてください")
        trait_id = row.get("id")
        name = row.get("name")
        description = row.get("description", "")
        disabled = row.get("disabled", False)
        if not isinstance(trait_id, str) or not trait_id.strip():
            raise TraitFormatError(f"{where} の id は空でない文字列にしてください")
        if not isinstance(name, str) or not name.strip():
            raise TraitFormatError(f"{where} の name は空でない文字列にしてください")
        if not isinstance(description, str) or not isinstance(disabled, bool):
            raise TraitFormatError(
                f"{where} の description または disabled の型が不正です"
            )
        if trait_id in traits:
            raise TraitFormatError(f"{where} の id {trait_id} が重複しています")
        trimmed_name = name.strip()
        if trimmed_name in names:
            raise TraitFormatError(f"{where} の name {trimmed_name} が重複しています")
        names.add(trimmed_name)
        traits[trait_id] = TraitDefinition(trait_id, name, description, disabled)
    return MappingProxyType(traits)


def _initial_traits(
    character_id: str, value: object, traits: Mapping[str, TraitDefinition]
) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(key, str) for key in value):
        raise TraitFormatError(
            f"人物 {character_id} の初期素質はIDの配列にしてください"
        )
    for key in value:
        if key not in traits:
            raise TraitFormatError(f"人物 {character_id} の初期素質 {key} がありません")
    return tuple(dict.fromkeys(value))


def load_definitions(directory: Path) -> Definitions:
    """キャラクター・依頼・台詞・コマンド・素質を directory から読み込む。

    欠けていれば失敗する。
    """
    commands_path = directory / "commands.json"
    if not commands_path.is_file():
        raise CommandFormatError(
            f"コマンドの定義がありません：{commands_path}。"
            "コンテンツディレクトリの直下に commands.json を置いてください"
        )
    traits = _load_traits(directory / "traits.json")
    characters = {
        path.stem: json.loads(path.read_text(encoding="utf8"))
        for path in sorted((directory / "characters").iterdir())
        if path.is_file() and path.suffix == ".json"
    }
    requests = json.loads((directory / "requests.json").read_text(encoding="utf8"))
    dialogues = {
        key: parse_dialogue(
            json.loads(
                (directory / "dialogue" / f"{key}.json").read_text(encoding="utf8")
            )
        )
        for key in characters
    }
    return Definitions(
        MappingProxyType(
            {
                key: CharacterDefinition(
                    Profile(**row["profile"]),
                    row["affection"],
                    MappingProxyType(row["experience"]),
                    row["max_stamina"],
                    row.get("disabled", False),
                    _initial_traits(key, row.get("initial_traits", []), traits),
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
        MappingProxyType(dialogues),
        parse_commands(json.loads(commands_path.read_text(encoding="utf8"))),
        traits,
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

    @property
    def completed(self) -> bool:
        return all(self.achieved)


@dataclass
class Game:
    definitions: Definitions
    people: dict[str, Person]
    finished: dict[str, Settlement]
    day: int = 1
    money: int = 0
    trained_id: str | None = None

    active: Offer | None = None
    accepted_day: int = 0
    session: Session | None = None
    save_dir: Path | None = None
    # セッションの口上で、最初に一致した条件の候補から1件選ぶ
    choose_line: Callable[[Sequence[str]], str] = field(
        default=random.choice, repr=False, compare=False
    )

    @property
    def session_done(self) -> bool:
        return self.trained_id is not None

    @property
    def prototype_finished(self) -> bool:
        return self.active is None and not self.available_requests()

    def update_person(self, character: Character, stamina: int) -> None:
        self.people[character.character_id] = Person(character, stamina)

    def _offer(self, request_id: str) -> Offer:
        r = self.definitions.requests[request_id]
        return Offer(
            r.id,
            r.title,
            r.description,
            self.definitions.characters[r.character_id].profile,
            r.days,
            r.goals,
            r.bonus,
        )

    def save(self, slot: int) -> None:
        """手動枠に保存する。"""
        if self.save_dir is None:
            raise ValueError("保存先が指定されていません")
        if self.session is not None:
            raise ValueError("進行中のセッションがあります")
        self._write(_slot_path(self.save_dir, slot))

    def autosave(self) -> None:
        """自動枠に保存する。"""
        if self.save_dir is None:
            raise ValueError("保存先が指定されていません")
        self._write(_slot_path(self.save_dir, "auto"))

    @contextmanager
    def _autosaving(self) -> Iterator[None]:
        """変更後に自動保存し、失敗した場合は変更前の状態に戻す。"""
        before = replace(self, people=self.people.copy(), finished=self.finished.copy())
        try:
            yield
            if self.save_dir is not None:
                self._write(_slot_path(self.save_dir, "auto"))
        except BaseException:
            vars(self).update(vars(before))
            raise

    def _write(self, path: Path) -> None:
        data = {
            "day": self.day,
            "money": self.money,
            "active": self.active and self.active.id,
            "accepted_day": self.accepted_day,
            "trained_id": self.trained_id,
            "finished": {
                key: {"achieved": result.achieved, "payment": result.payment}
                for key, result in self.finished.items()
            },
            "people": {
                key: {
                    "affection": person.character.affection,
                    "experience": dict(person.character.experience),
                    "ability_levels": dict(person.character.ability_levels),
                    "traits": person.character.traits,
                    "marks": person.character.marks,
                    "stamina": person.stamina,
                }
                for key, person in self.people.items()
            },
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        write_json(path, data)

    def available_requests(self) -> list[Offer]:
        return [
            self._offer(r.id)
            for r in self.definitions.requests.values()
            if r.id not in self.finished
            and not r.disabled
            and not self.definitions.characters[r.character_id].disabled
            and (
                r.prerequisite is None
                or (
                    r.prerequisite in self.finished
                    and self.finished[r.prerequisite].completed
                )
            )
        ]

    def accept_request(self, request_id: str) -> None:
        if self.active is not None:
            raise ValueError("すでに契約中です")
        offer = next((o for o in self.available_requests() if o.id == request_id), None)
        if offer is None:
            raise ValueError("候補にない依頼です")
        with self._autosaving():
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
            dialogue=self.definitions.dialogues[key],
            command_definitions=self.definitions.commands,
            choose_line=self.choose_line,
            stamina=contract.stamina,
            max_stamina=contract.max_stamina,
        )
        return self.session

    def next_day(self) -> Settlement | None:
        if self.session is not None:
            raise ValueError("進行中のセッションがあります")
        contract = self.current_contract()
        expiring = contract is not None and contract.remaining_days == 1
        # 満了時の精算と回復を分けて保存すると、再開時に重複しうる。
        with self._autosaving():
            settlement = self._settle() if expiring else None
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
        stamina = 1 if session.exhausted else session.stamina

        def commit(after: Character, _state: EndState) -> Character:
            with self._autosaving():
                self.update_person(after, stamina)
                self.session = None
                self.trained_id = after.character_id
            return after

        # 確定前のイベント内で保存し、失敗してもセッションを終了し直せるようにする。
        return session.finish(after_update=(commit,))

    def settle(self) -> Settlement:
        with self._autosaving():
            return self._settle()

    def _settle(self) -> Settlement:
        contract = self.current_contract()
        if contract is None:
            raise ValueError("契約中の依頼がありません")
        if self.session is not None:
            raise ValueError("進行中のセッションがあります")
        offer = contract.offer
        payment = sum(
            goal.reward
            for goal, achieved in zip(offer.goals, contract.achieved, strict=True)
            if achieved
        )
        if all(contract.achieved):
            payment += offer.bonus
        settlement = Settlement(offer, contract.achieved, payment)
        self.money += payment
        self.finished[offer.id] = settlement
        self.active = None
        return settlement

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


def new_game(
    definitions: Definitions,
    save_dir: Path | None = None,
    *,
    choose_line: Callable[[Sequence[str]], str] = random.choice,
) -> Game:
    return _create_game(definitions, save_dir, choose_line, use_initial_traits=True)


def _create_game(
    definitions: Definitions,
    save_dir: Path | None,
    choose_line: Callable[[Sequence[str]], str],
    *,
    use_initial_traits: bool,
) -> Game:
    people = {
        key: Person(
            Character(
                d.profile.name,
                d.affection,
                d.experience,
                MappingProxyType(dict.fromkeys(d.experience, 0)),
                traits=d.initial_traits if use_initial_traits else (),
                character_id=key,
            ),
            d.max_stamina,
        )
        for key, d in definitions.characters.items()
    }
    return Game(definitions, people, {}, save_dir=save_dir, choose_line=choose_line)


class SaveIncompatible(Exception):
    """保存データを今の定義で復元できない。reason は利用者に見せる理由。

    開発中は旧セーブとの互換性を保証しないため、移行せずに読み込みを諦める。
    """

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def load_game(
    save_dir: Path,
    slot: Slot = "auto",
    *,
    definitions: Definitions,
    choose_line: Callable[[Sequence[str]], str] = random.choice,
) -> Game:
    """保存枠から進行を復元する。

    空の枠は ValueError、今の定義と合わない・読めない保存データは SaveIncompatible。
    """
    path = _slot_path(save_dir, slot)
    if not path.exists():
        raise ValueError("保存データがありません")
    try:
        data = json.loads(path.read_text(encoding="utf8"))
    except OSError, UnicodeDecodeError, json.JSONDecodeError:
        raise SaveIncompatible("保存データを読めません") from None
    try:
        return _restore(data, definitions, save_dir, choose_line)
    except SaveIncompatible:
        raise
    except AttributeError, KeyError, TypeError, ValueError:
        raise SaveIncompatible("保存データの形式が正しくありません") from None


def _restore(
    data: dict,
    definitions: Definitions,
    save_dir: Path,
    choose_line: Callable[[Sequence[str]], str],
) -> Game:
    requests = [*([data["active"]] if data["active"] else []), *data["finished"]]
    for request_id in requests:
        if request_id not in definitions.requests:
            raise SaveIncompatible(f"依頼 {request_id} がありません")
    for key in data["people"]:
        if key not in definitions.characters:
            raise SaveIncompatible(f"人物 {key} がいません")
    game = _create_game(definitions, save_dir, choose_line, use_initial_traits=False)
    game.day = data["day"]
    game.money = data["money"]
    game.active = data["active"] and game._offer(data["active"])
    game.accepted_day = data["accepted_day"]
    game.trained_id = data["trained_id"]
    for key, row in data["finished"].items():
        game.finished[key] = Settlement(
            game._offer(key), tuple(row["achieved"]), row["payment"]
        )
    for key, row in data["people"].items():
        traits = row["traits"]
        if not isinstance(traits, list) or not all(
            isinstance(trait, str) for trait in traits
        ):
            raise ValueError("素質の所持状態はIDの配列にしてください")
        for trait in traits:
            if trait not in definitions.traits:
                raise SaveIncompatible(f"人物 {key} の素質 {trait} がありません")
        game.people[key] = Person(
            replace(
                game.people[key].character,
                affection=row["affection"],
                experience=MappingProxyType(row["experience"]),
                ability_levels=MappingProxyType(row["ability_levels"]),
                traits=tuple(dict.fromkeys(traits)),
                marks=tuple(row["marks"]),
            ),
            row["stamina"],
        )
    return game
