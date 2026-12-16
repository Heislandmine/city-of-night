"""制作者がWeb版から台詞を探し、下書きを書くための処理。"""

import json
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from threading import Lock

from . import write_json
from .game import Definitions

COMMANDS = {"talk": "会話", "kiss": "キス"}
OUTCOMES = {"success": "成功", "failure": "失敗"}
AFFECTIONS = {"below_50": "開始時の好感度50未満", "50_or_more": "開始時の好感度50以上"}
ABILITIES = {"0": "Mアビリティ Lv.0", "1_or_more": "Mアビリティ Lv.1以上"}


@dataclass(frozen=True)
class LineKey:
    """台詞ファイル内の1件の位置。人物・コマンド・成否・好感度帯・アビリティ段階。"""

    character: str
    command: str
    outcome: str
    affection: str
    ability: str

    @property
    def path(self) -> str:
        """URLと下書きの記録に使う「人物/コマンド/成否/好感度帯/段階」の表記。"""
        return (
            f"{self.character}/{self.command}/{self.outcome}"
            f"/{self.affection}/{self.ability}"
        )


@dataclass(frozen=True)
class Line:
    key: LineKey
    label: str
    text: str


FILTERS = ("character", "command", "outcome", "affection", "ability")


def filter_choices(definitions: Definitions) -> dict[str, dict[str, str]]:
    """絞り込みの項目ごとに、選べる値と日本語の表示を返す。"""
    return {
        "character": {
            key: definition.profile.name
            for key, definition in definitions.characters.items()
        },
        "command": COMMANDS,
        "outcome": OUTCOMES,
        "affection": AFFECTIONS,
        "ability": ABILITIES,
    }


def find_lines(definitions: Definitions, conditions: dict[str, str]) -> list[Line]:
    """選んだ条件にすべて一致する台詞を返す。空の条件は絞り込まない。"""
    return [
        line
        for line in dialogue_lines(definitions)
        if all(
            not conditions.get(name) or getattr(line.key, name) == conditions[name]
            for name in FILTERS
        )
    ]


def dialogue_lines(definitions: Definitions) -> Iterator[Line]:
    """全員分の台詞を、条件を日本語にした表示とともにファイルの順で返す。"""
    for character, dialogue in definitions.dialogues.items():
        name = definitions.characters[character].profile.name
        for command, outcomes in dialogue.items():
            for outcome, affections in outcomes.items():
                for affection, abilities in affections.items():
                    for ability, text in abilities.items():
                        key = LineKey(character, command, outcome, affection, ability)
                        label = "・".join(
                            (
                                name,
                                COMMANDS.get(command, command),
                                OUTCOMES.get(outcome, outcome),
                                AFFECTIONS.get(affection, affection),
                                ABILITIES.get(ability, ability),
                            )
                        )
                        yield Line(key, label, text)


def find_line(definitions: Definitions, key: LineKey) -> Line | None:
    """台詞ファイルにある位置なら、その台詞を返す。"""
    for line in dialogue_lines(definitions):
        if line.key == key:
            return line
    return None


@dataclass(frozen=True)
class Draft:
    """書きかけの台詞。version は保存のたびに1ずつ増え、original は作成時の元の台詞。"""

    text: str
    version: int
    original: str


class StaleDraft(Exception):
    """開いた後に別の端末で下書きが保存されていた。latest は最新の下書き。"""

    def __init__(self, latest: Draft | None) -> None:
        super().__init__("別の端末で先に保存されています")
        self.latest = latest


class DraftStore:
    """コンテンツディレクトリごとに分けて、台詞の下書きを draft_dir に保存する。

    ゲームの定義、進行、保存枠とは別の場所に置き、読み込み対象にしない。
    """

    def __init__(self, draft_dir: Path, content_dir: Path) -> None:
        resolved = content_dir.resolve()
        digest = sha256(str(resolved).encode("utf-8")).hexdigest()[:8]
        self.directory = draft_dir / f"{resolved.name}-{digest}" / "dialogue"
        # 版の照合から置き換えまでを、同時に届いた保存と混ぜない
        self._lock = Lock()

    def _path(self, character: str) -> Path:
        return self.directory / f"{character}.json"

    def _read(self, character: str) -> dict[str, dict[str, object]]:
        path = self._path(character)
        if not path.is_file():
            return {}
        return json.loads(path.read_text(encoding="utf-8"))

    def get(self, key: LineKey) -> Draft | None:
        row = self._read(key.character).get(key.path)
        return _draft(row) if row is not None else None

    def keys(self, characters: Iterable[str]) -> set[LineKey]:
        """下書きのある台詞の位置を返す。"""
        return {
            LineKey(*path.split("/"))
            for character in characters
            for path in self._read(character)
        }

    def save(self, key: LineKey, text: str, version: int, original: str) -> Draft:
        """開いた時点の版 version が最新なら保存する。古ければ StaleDraft を送出する。

        書き込みに失敗した場合は OSError を送出し、元の下書きを残す。
        """
        with self._lock:
            rows = self._read(key.character)
            row = rows.get(key.path)
            current = _draft(row) if row is not None else None
            if version != (current.version if current else 0):
                raise StaleDraft(current)
            draft = Draft(text, version + 1, current.original if current else original)
            rows[key.path] = {
                "text": draft.text,
                "version": draft.version,
                "original": draft.original,
            }
            self.directory.mkdir(parents=True, exist_ok=True)
            write_json(self._path(key.character), rows)
            return draft


def _draft(row: dict[str, object]) -> Draft:
    text, version, original = row["text"], row["version"], row["original"]
    assert isinstance(text, str) and isinstance(version, int)
    assert isinstance(original, str)
    return Draft(text, version, original)
