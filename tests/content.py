import json
import shutil
from pathlib import Path

from city_of_night.game import Definitions, load_definitions

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "sample_content"


def variant(directory: Path, label: str) -> Path:
    """サンプルを複製し、アカリの名前・好感度、依頼名、会話の口上だけを変える。"""
    shutil.copytree(SAMPLE, directory)
    path = directory / "characters" / "akari.json"
    character = json.loads(path.read_text(encoding="utf-8"))
    character["profile"]["name"] = f"アカリ{label}"
    character["affection"] = 10
    path.write_text(json.dumps(character, ensure_ascii=False), encoding="utf-8")
    path = directory / "requests.json"
    requests = json.loads(path.read_text(encoding="utf-8"))
    requests["akari1"]["title"] = f"依頼{label}"
    path.write_text(json.dumps(requests, ensure_ascii=False), encoding="utf-8")
    path = directory / "dialogue" / "akari.json"
    dialogue = json.loads(path.read_text(encoding="utf-8"))
    for lines in dialogue["talk"]["success"].values():
        for level in lines:
            lines[level] = f"「口上{label}」"
    path.write_text(json.dumps(dialogue, ensure_ascii=False), encoding="utf-8")
    return directory


def sample() -> Definitions:
    return load_definitions(SAMPLE)
