"""台詞の下書きをゲームに反映する（#79）。書き込みはサンプルの一時コピーで確かめる。"""

import json
import os
import re
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from city_of_night.web import create_app

from .content import SAMPLE
from .test_editor import _form, _items

AKARI_TABLE = "/editor/dialogue/akari/talk/success"


def _copy(tmp_path: Path) -> Path:
    return Path(shutil.copytree(SAMPLE, tmp_path / "content"))


def _client(tmp_path: Path, content: Path) -> TestClient:
    return TestClient(
        create_app(
            tmp_path / "saves",
            content,
            draft_dir=tmp_path / "drafts",
            choose_line=lambda candidates: candidates[0],
        )
    )


def _dialogue(content: Path, character: str = "akari") -> dict:
    path = content / "dialogue" / f"{character}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _save_draft(
    client: TestClient, table: str = AKARI_TABLE, **changes: str
) -> dict[str, str]:
    """台詞表を開いて入力欄を書き換え、下書き保存する。保存した入力欄の値を返す。"""
    form = _form(client.get(table).text) | changes
    response = client.post(table, data=form | {"op": "save"})
    assert response.status_code == 200, response.text
    return form


def test_選んだ下書きを反映すると台詞ファイルのその台詞表だけが変わり進行中のゲームですぐ使われる(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    before = _dialogue(content)
    client = _client(tmp_path, content)
    client.post("/new")
    client.post("/accept/akari1")
    _save_draft(client, **{"default-line-1": "「反映した台詞」"})

    page = client.get("/editor/apply")
    assert page.status_code == 200
    assert "アカリ・会話・成功" in page.text
    response = client.post(
        "/editor/apply",
        data={"table": "akari/talk/success", "version-akari/talk/success": "1"},
    )

    assert response.status_code == 200, response.text
    assert "反映しました" in response.text
    success = before["talk"]["success"] | {"default": ["「反映した台詞」"]}
    assert _dialogue(content) == before | {"talk": {"success": success}}
    text = (content / "dialogue" / "akari.json").read_text(encoding="utf-8")
    assert text.startswith('{\n  "talk": {\n')
    assert text.endswith("}\n")
    client.post("/session/start")
    assert "「反映した台詞」" in client.post("/session/action/talk").text


AKARI_KISS = "/editor/dialogue/akari/kiss/success"


def _apply(client: TestClient, *tables: str, **headers: str):
    """反映画面に埋め込まれた版番号のまま、指定した台詞表を選んで反映する。"""
    fields = _form_fields(client.get("/editor/apply").text)
    versions = {k: v for k, v in fields.items() if k.startswith("version-")}
    return client.post(
        "/editor/apply",
        data={"table": [t.removeprefix("/editor/dialogue/") for t in tables]}
        | versions,
        headers=headers,
    )


def _form_fields(html: str) -> dict[str, str]:
    return dict(re.findall(r'name="(version-[^"]+)" value="([^"]*)"', html))


def test_選ばなかった下書きは残り反映した変更は新規開始と再起動後も使われる(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    kiss_before = _dialogue(content)["kiss"]
    client = _client(tmp_path, content)
    _save_draft(client, **{"default-line-1": "「新しい台詞」"})
    _save_draft(client, AKARI_KISS, **{"default-line-1": "「まだ反映しない」"})

    response = _apply(client, AKARI_TABLE)

    assert response.status_code == 200, response.text
    assert _dialogue(content)["kiss"] == kiss_before
    page = client.get("/editor/apply").text
    assert "アカリ・キス・成功" in page
    assert 'value="akari/talk/success"' not in page
    assert _form(client.get(AKARI_KISS).text)["default-line-1"] == "「まだ反映しない」"
    client.post("/new")
    client.post("/accept/akari1")
    client.post("/session/start")
    assert "「新しい台詞」" in client.post("/session/action/talk").text
    restarted = _client(tmp_path, content)
    assert restarted.get("/").status_code == 200
    restarted.post("/new")
    restarted.post("/accept/akari1")
    restarted.post("/session/start")
    assert "「新しい台詞」" in restarted.post("/session/action/talk").text


def _snapshot(directory: Path) -> dict[str, bytes]:
    return {
        str(path.relative_to(directory)): path.read_bytes()
        for path in sorted(directory.rglob("*"))
        if path.is_file()
    }


def test_反映画面を開いた後に別端末でセッションが始まると拒否し定義と下書きを保つ(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    client.post("/new")
    client.post("/accept/akari1")
    _save_draft(client, **{"default-line-1": "「反映したい台詞」"})
    page = client.get("/editor/apply").text
    other = TestClient(client.app)
    other.post("/session/start")
    before = {"content": _snapshot(content), "drafts": _snapshot(tmp_path / "drafts")}

    response = client.post(
        "/editor/apply",
        data={"table": ["akari/talk/success"]} | _form_fields(page),
    )

    assert response.status_code == 409
    assert "セッション中は反映できません" in response.text
    after = {"content": _snapshot(content), "drafts": _snapshot(tmp_path / "drafts")}
    assert after == before
    assert "「反映したい台詞」" not in other.post("/session/action/talk").text


def test_未完成の下書きは選べず理由を示し送られても完成した下書きを含めて何も反映しない(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    _save_draft(client, **{"default-line-1": "「完成した台詞」"})
    _save_draft(client, AKARI_KISS, **{"default-line-1": ""})
    page = client.get("/editor/apply").text
    assert 'value="akari/talk/success"' in page
    assert 'value="akari/kiss/success"' not in page
    assert "通常の台詞：候補1が空です" in page
    before = {"content": _snapshot(content), "drafts": _snapshot(tmp_path / "drafts")}

    response = client.post(
        "/editor/apply",
        data={"table": ["akari/talk/success", "akari/kiss/success"]}
        | _form_fields(page),
    )

    assert response.status_code == 409
    assert "アカリ・キス・成功：通常の台詞：候補1が空です" in response.text
    after = {"content": _snapshot(content), "drafts": _snapshot(tmp_path / "drafts")}
    assert after == before


def test_反映画面を開いた後に別端末で下書きが保存されると拒否し最新の下書きを残す(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    _save_draft(client, **{"default-line-1": "「最初の版」"})
    page = client.get("/editor/apply").text
    _save_draft(client, **{"default-line-1": "「別端末で直した版」"})
    before = _snapshot(content)

    response = client.post(
        "/editor/apply", data={"table": ["akari/talk/success"]} | _form_fields(page)
    )

    assert response.status_code == 409
    assert "アカリ・会話・成功：開いた後に下書きが保存されています" in response.text
    assert 'name="version-akari/talk/success" value="2"' in response.text
    assert _snapshot(content) == before
    form = _form(client.get(AKARI_TABLE).text)
    assert form["default-line-1"] == "「別端末で直した版」"


def test_下書きを書き始めた後に元の台詞ファイルが変わると拒否し変わった台詞を上書きしない(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    _save_draft(client, **{"default-line-1": "「下書きの台詞」"})
    path = content / "dialogue" / "akari.json"
    data = _dialogue(content)
    data["talk"]["success"]["default"] = ["「別の経路で直した台詞」"]
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    before = _snapshot(content)

    response = _apply(client, AKARI_TABLE)

    assert response.status_code == 409
    assert "アカリ・会話・成功：元の台詞が変わっています" in response.text
    assert _snapshot(content) == before
    assert 'name="version-akari/talk/success" value="1"' in response.text


MIO_TABLE = "/editor/dialogue/mio/talk/success"


def test_途中のファイルを書き込めないと書いたファイルも元に戻し下書きと元の定義で遊べる(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    client.post("/new")
    client.post("/accept/akari1")
    _save_draft(client, **{"default-line-1": "「アカリの新しい台詞」"})
    _save_draft(client, MIO_TABLE, **{"default-line-1": "「ミオの新しい台詞」"})
    page = client.get("/editor/apply").text
    before = {"content": _snapshot(content), "drafts": _snapshot(tmp_path / "drafts")}
    replace = os.replace

    def fail_on_mio(source, target):
        if Path(target).name == "mio.json":
            raise OSError("書き込めない")
        replace(source, target)

    monkeypatch.setattr(os, "replace", fail_on_mio)

    response = client.post(
        "/editor/apply",
        data={"table": ["akari/talk/success", "mio/talk/success"]} | _form_fields(page),
    )

    monkeypatch.undo()
    assert response.status_code == 503
    assert "書き込めませんでした" in response.text
    after = {"content": _snapshot(content), "drafts": _snapshot(tmp_path / "drafts")}
    assert after == before
    client.post("/session/start")
    assert "「アカリの新しい台詞」" not in client.post("/session/action/talk").text


def _section(html: str, label: str) -> str:
    match = re.search(
        rf'<section[^>]*aria-label="{label}".*?</section>', html, re.DOTALL
    )
    assert match, f"{label} の欄がない"
    return match.group(0)


def test_反映した台詞表は再起動後も反映済み未公開として一覧に残りコンテンツには記録を置かない(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    files = set(_snapshot(content))
    client = _client(tmp_path, content)
    assert "アカリ・会話・成功" not in _section(
        client.get("/editor/apply").text, "反映済み（未公開）"
    )
    _save_draft(client, **{"default-line-1": "「一度目」"})
    _apply(client, AKARI_TABLE)
    _save_draft(client, **{"default-line-1": "「二度目」"})
    _apply(client, AKARI_TABLE)
    _save_draft(client, MIO_TABLE, **{"default-line-1": "「ミオ」"})
    _apply(client, MIO_TABLE)

    restarted = _client(tmp_path, content)
    applied = _section(restarted.get("/editor/apply").text, "反映済み（未公開）")

    assert applied.count("アカリ・会話・成功") == 1
    assert "ミオ・会話・成功" in applied
    assert set(_snapshot(content)) == files


ROOT = "/city-of-night"


def test_タイトルと拠点から反映画面に入れ公開パスの接頭辞付きで送信できる(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    app = create_app(tmp_path / "saves", content, ROOT, draft_dir=tmp_path / "drafts")
    client = TestClient(app)

    assert f'href="{ROOT}/editor/apply"' in client.get(f"{ROOT}/").text
    client.post(f"{ROOT}/new")
    assert f'href="{ROOT}/editor/apply"' in client.get(f"{ROOT}/").text
    page = client.get(f"{ROOT}/editor/apply").text
    assert f'action="{ROOT}/editor/apply"' in page
    assert f'href="{ROOT}/editor/dialogue"' in page


def test_外部サイトからの反映の送信は拒否し何も書き込まない(tmp_path: Path):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    _save_draft(client, **{"default-line-1": "「反映したい台詞」"})
    before = {"content": _snapshot(content), "drafts": _snapshot(tmp_path / "drafts")}

    response = _apply(client, AKARI_TABLE, **{"Sec-Fetch-Site": "cross-site"})

    assert response.status_code == 403
    after = {"content": _snapshot(content), "drafts": _snapshot(tmp_path / "drafts")}
    assert after == before


def test_反映した候補から抽選した口上は再表示とログで選び直さない(tmp_path: Path):
    content = _copy(tmp_path)
    draws: list[str] = []

    def choose(candidates):
        # 呼ばれるたびに次の候補を選び、選び直すと別の口上になるようにする
        draws.append(candidates[len(draws) % len(candidates)])
        return draws[-1]

    client = TestClient(
        create_app(
            tmp_path / "saves",
            content,
            draft_dir=tmp_path / "drafts",
            choose_line=choose,
        )
    )
    client.post("/new")
    client.post("/accept/akari1")
    form = _form(client.get(AKARI_TABLE).text)
    form = _form(
        client.post(
            AKARI_TABLE,
            data=form | {"op": "add-line:default"},
            headers={"HX-Request": "1"},
        ).text
    )
    _save_draft(
        client,
        **(form | {"default-line-1": "「候補A」", "default-line-2": "「候補B」"}),
    )
    _apply(client, AKARI_TABLE)
    client.post("/session/start")

    client.post("/session/action/talk", headers={"HX-Request": "true"})
    pages = [client.get("/").text for _ in range(3)]

    assert draws == ["「候補A」"]
    assert all("「候補A」" in page and "「候補B」" not in page for page in pages)


AKARI_PERFUME = "/editor/dialogue/akari/equip_perfume/success"


def test_登録済みの人物のまだない台詞表を単独で反映すると台詞ファイルに加わり進行中のゲームの口上が変わる(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    before = _dialogue(content)
    client = _client(tmp_path, content)
    client.post("/new")
    client.post("/accept/akari1")
    _save_draft(client, AKARI_PERFUME, **{"default-line-1": "「似合う？」"})

    response = _apply(client, AKARI_PERFUME)

    assert response.status_code == 200, response.text
    added = {"equip_perfume": {"success": {"rules": [], "default": ["「似合う？」"]}}}
    assert _dialogue(content) == before | added
    client.post("/session/start")
    assert "「似合う？」" in client.post("/session/action/equip_perfume").text
    assert "「香水を外したよ」" in client.post("/session/action/remove_perfume").text


def test_まだない台詞表を書き始めた後に台詞ファイルにその台詞表ができると拒否し上書きしない(
    tmp_path: Path,
):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    _save_draft(client, AKARI_PERFUME, **{"default-line-1": "「下書きの台詞」"})
    path = content / "dialogue" / "akari.json"
    data = _dialogue(content)
    data["equip_perfume"] = {"success": {"default": ["「別の経路で書いた台詞」"]}}
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    before = _snapshot(content)

    response = _apply(client, AKARI_PERFUME)

    assert response.status_code == 409
    assert "アカリ・香水装着・成功：元の台詞が変わっています" in response.text
    assert _snapshot(content) == before


def test_反映した装着の台詞表は台詞一覧に並び新しいコマンドで絞り込める(tmp_path: Path):
    content = _copy(tmp_path)
    client = _client(tmp_path, content)
    _save_draft(client, AKARI_PERFUME, **{"default-line-1": "「似合う？」"})
    assert _apply(client, AKARI_PERFUME).status_code == 200

    page = client.get("/editor/dialogue", params={"command": "equip_perfume"}).text

    assert _items(page) == ["アカリ・香水装着・成功・通常の台詞・候補1"]
    assert '<option value="equip_perfume" selected>香水装着</option>' in page
    assert '<option value="bgm">BGM</option>' in page
