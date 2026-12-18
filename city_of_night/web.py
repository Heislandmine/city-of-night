import mimetypes
import random
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from threading import Lock
from urllib.parse import parse_qs, urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool
from starlette.types import ASGIApp, Receive, Scope, Send

from .character_editor import (
    EXPERIENCES,
    CharacterText,
    character_problems,
    character_text,
    parse_character_form,
)
from .command_data import (
    PARTS,
    command_names,
    game_tables,
    switch_names,
)
from .command_editor import (
    CATEGORY_LABELS,
    JUDGEMENTS,
    OUTCOME_LABELS,
    CommandText,
    apply_command_op,
    command_problems,
    command_text,
    parse_command_form,
    shown_names,
)
from .commands import FINISH, command_menu, find_item
from .editor import (
    OUTCOMES,
    SELECT_FILTERS,
    SESSION_VALUE_FILTERS,
    TEMPLATE_TABLE,
    VALUE_FILTERS,
    VALUE_LABELS,
    Applied,
    ApplyRefused,
    BadId,
    CommandKey,
    Draft,
    DraftStore,
    LineKey,
    Preview,
    RequestKey,
    StaleDraft,
    TableKey,
    TableText,
    TraitText,
    apply_drafts,
    apply_op,
    filter_choices,
    find_line,
    find_lines,
    find_table,
    item_choices,
    next_id,
    parse_table_form,
    preview_of,
    problem_text,
    table_label,
    table_problems,
    table_summary,
    table_text,
    trait_route_key,
)
from .formatting import LogTurn, number, play_logged, result_rows, signed
from .game import (
    Game,
    Offer,
    SaveIncompatible,
    Slot,
    has_save,
    load_definitions,
    load_game,
    new_game,
    saved_slots,
)
from .publish import (
    PublishRefused,
    PushFailed,
    publish,
    push,
    unpublished_changes,
)
from .request_editor import (
    STATS,
    RequestText,
    apply_goal_op,
    parse_request_form,
    request_problems,
    request_text,
)

_PACKAGE = Path(__file__).parent


class _StripPrefix:
    """パスの先頭に公開パスの接頭辞があれば除いて渡す。"""

    def __init__(self, app: ASGIApp, prefix: str) -> None:
        self.app = app
        self.prefix = prefix

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path: str = scope.get("path", "")
        if self.prefix and (path == self.prefix or path.startswith(self.prefix + "/")):
            scope = {**scope, "path": path[len(self.prefix) :] or "/"}
        await self.app(scope, receive, send)


def create_app(
    save_dir: Path,
    content_dir: Path,
    root_path: str = "",
    *,
    choose_line: Callable[[Sequence[str]], str] = random.choice,
    draft_dir: Path | None = None,
) -> FastAPI:
    """content_dir のキャラクター・依頼・台詞で遊ぶWeb版を作る。

    choose_line は口上の候補から1件選ぶ。テストでは抽選結果を制御できる。
    台詞の下書きは draft_dir（省略時は save_dir/drafts）にコンテンツごとに分けて保存する。
    """
    definitions = load_definitions(content_dir)
    drafts = DraftStore(draft_dir or save_dir / "drafts", content_dir)
    # Windowsのレジストリに左右されず、RFC 9239の種類で配信する
    mimetypes.add_type("text/javascript", ".js")
    app = FastAPI()
    # 公開パスの接頭辞は、中継で除かれた場合も付いたままの場合も受け付ける
    app.add_middleware(_StripPrefix, prefix=root_path)
    app.mount("/static", StaticFiles(directory=_PACKAGE / "static"), name="static")
    templates = Jinja2Templates(directory=_PACKAGE / "templates")
    templates.env.filters["number"] = number
    templates.env.filters["signed"] = signed
    templates.env.globals["zip"] = zip
    templates.env.filters["summary"] = table_summary
    templates.env.globals["root"] = root_path
    # 全端末で共有する進行中のゲーム
    shared: dict[str, Game] = {}
    # 進行中のセッションの行動ログ。全端末で共有し、セッションの開始時に空にする
    log: list[LogTurn] = []
    # 転送先の / で1回だけ表示する結果画面（テンプレート名と値）。サーバーに残さない
    pending: list[tuple[str, dict[str, object]]] = []
    # セッション開始とゲームへの反映を混ぜないためのロック
    game_lock = Lock()
    # 自動枠や進行中のゲームを復元できなかった理由。ゲームを始めるかロードするまでタイトル画面に示す
    title_notice: list[str] = []
    if has_save(save_dir):
        try:
            shared["game"] = load_game(
                save_dir, definitions=definitions, choose_line=choose_line
            )
        except SaveIncompatible as error:
            # 開発中は旧セーブを移行しない。ファイルは残し、新規開始で上書きさせる
            title_notice.append(
                f"自動枠を読み込めませんでした：{error.reason}。新規開始してください"
            )

    def title_page(
        request: Request, message: str | None = None, status: int = 200
    ) -> HTMLResponse:
        notice = message or (title_notice[0] if title_notice else None)
        return templates.TemplateResponse(
            request,
            "title.html",
            {
                "playing": "game" in shared,
                "slots": saved_slots(save_dir),
                "notice": notice,
            },
            status_code=status,
        )

    def home_page(
        request: Request, game: Game, message: str | None = None, status: int = 200
    ) -> HTMLResponse:
        return templates.TemplateResponse(
            request,
            "home.html",
            {"game": game, "slots": saved_slots(save_dir), "notice": message},
            status_code=status,
        )

    @app.get("/", response_class=HTMLResponse)
    def top(request: Request) -> HTMLResponse:
        if pending:
            name, context = pending.pop()
            return templates.TemplateResponse(request, name, context)
        game = shared.get("game")
        if game is None:
            return title_page(request)
        if game.session is not None:
            return session_page(request, game)
        return home_page(request, game)

    def session_page(
        request: Request,
        game: Game,
        message: str | None = None,
        status: int = 200,
        *,
        played: int | None = None,
    ) -> HTMLResponse:
        """played は実行直後のコマンドの番号。そのターンの口上を送りで見せる。"""
        session = game.session
        assert session is not None
        return templates.TemplateResponse(
            request,
            "session.html",
            {
                "session": session,
                "menu": command_menu(session),
                "log": log,
                "notice": message,
                "played": played,
                "contract": game.current_contract(),
            },
            status_code=status,
        )

    @app.post("/session/start", response_model=None)
    def start_session(request: Request) -> Response:
        game = shared.get("game")
        if game is None:
            return RedirectResponse(root_path + "/", status_code=303)
        try:
            with game_lock:
                game.start_session()
        except ValueError as error:
            return home_page(request, game, f"開始できません：{error}", 409)
        log.clear()
        return RedirectResponse(root_path + "/", status_code=303)

    @app.post("/session/action/{action_id}", response_model=None)
    def act(request: Request, action_id: str) -> Response:
        game = shared.get("game")
        if game is None:
            return title_page(request)
        session = game.session
        if session is None:
            message = "実行できません：進行中のセッションがありません"
            return home_page(request, game, message, 409)
        item = find_item(session, action_id)
        if item is None or item.action_id == FINISH:
            message = "実行できません：現在は選べないコマンドです"
            return session_page(request, game, message, 409)
        log.append(play_logged(session, item.name))
        if session.exhausted:
            return finish_page(request, game)
        if "HX-Request" not in request.headers:
            # HTMXの準備前の通常の送信は、再読み込みで再実行しないよう転送する
            return RedirectResponse(root_path + "/", status_code=303)
        return session_page(request, game, played=item.number)

    @app.post("/session/finish", response_model=None)
    def finish(request: Request) -> Response:
        game = shared.get("game")
        if game is None:
            return title_page(request)
        if game.session is None:
            message = "実行できません：進行中のセッションがありません"
            return home_page(request, game, message, 409)
        return finish_page(request, game)

    def finish_page(request: Request, game: Game) -> Response:
        """セッションを終了して成果を表示する。保存に失敗したらセッションに戻す。

        HTMXの準備前の通常の送信では、再読み込みで再送しないよう / へ転送して表示する。
        """
        session = game.session
        assert session is not None
        before = session.character
        forced = session.exhausted
        try:
            after = game.finish_session()
        except OSError:
            message = "自動保存に失敗しました。もう一度終了してください"
            return session_page(request, game, message, 503)
        log.clear()
        context: dict[str, object] = {
            "rows": list(result_rows(before, after, session.command_definitions)),
            "forced": forced,
            "contract": game.current_contract(),
        }
        if "HX-Request" not in request.headers:
            return show_once("result.html", context)
        return templates.TemplateResponse(request, "result.html", context)

    def show_once(name: str, context: dict[str, object]) -> RedirectResponse:
        """結果を / で1回だけ表示するよう転送する。再読み込みでは拠点に戻り、再送しない。"""
        pending[:] = [(name, context)]
        return RedirectResponse(root_path + "/", status_code=303)

    def _refuse(request: Request, game: Game, message: str) -> HTMLResponse:
        """拠点の操作を拒否し、現在の画面に理由を添えて返す。"""
        if game.session is not None:
            return session_page(request, game, message, 409)
        return home_page(request, game, message, 409)

    @app.post("/next-day", response_model=None)
    def next_day(request: Request) -> Response:
        game = shared.get("game")
        if game is None:
            return RedirectResponse(root_path + "/", status_code=303)
        contract = game.current_contract()
        offers = game.available_requests()
        before = contract and contract.stamina
        try:
            settlement = game.next_day()
        except ValueError as error:
            return _refuse(request, game, f"進められません：{error}")
        except OSError:
            message = "自動保存に失敗しました。もう一度翌日へ進んでください"
            return home_page(request, game, message, 503)
        recovery = None
        if contract is not None:
            # 受注前の情報を伏せるため、回復は契約中だった対象者だけ示す
            key = game.definitions.requests[contract.offer.id].character_id
            recovery = (before, game.people[key].stamina, contract.max_stamina)
        return show_once(
            "day.html",
            {
                "game": game,
                "contract": contract,
                "recovery": recovery,
                "settlement": settlement,
                "unlocked": _unlocked(offers, game),
            },
        )

    @app.post("/settle", response_model=None)
    def settle(request: Request) -> Response:
        game = shared.get("game")
        if game is None:
            return RedirectResponse(root_path + "/", status_code=303)
        before = game.available_requests()
        try:
            settlement = game.settle()
        except ValueError as error:
            return _refuse(request, game, f"精算できません：{error}")
        except OSError:
            message = "自動保存に失敗しました。もう一度精算してください"
            return home_page(request, game, message, 503)
        return show_once(
            "settled.html",
            {
                "game": game,
                "settlement": settlement,
                "unlocked": _unlocked(before, game),
            },
        )

    @app.get("/editor/dialogue", response_class=HTMLResponse)
    def dialogue_list(request: Request) -> HTMLResponse:
        names = (*SELECT_FILTERS, *VALUE_FILTERS)
        query = {name: request.query_params.get(name, "") for name in names}
        return templates.TemplateResponse(
            request,
            "editor_list.html",
            {
                "lines": find_lines(definitions, query),
                "choices": filter_choices(definitions),
                "value_labels": VALUE_LABELS,
                "session_values": SESSION_VALUE_FILTERS,
                # 入力した値が隠れないよう、どれかに値があれば欄を開いて表示する
                "session_open": any(query[name] for name in SESSION_VALUE_FILTERS),
                "query": query,
                "drafted": drafts.keys(definitions.dialogues),
            },
        )

    @app.get(
        "/editor/dialogue/{character}/{command}/{outcome}/{rule}/{candidate}",
        response_class=RedirectResponse,
    )
    def edit_line(
        character: str, command: str, outcome: str, rule: str, candidate: str
    ) -> RedirectResponse:
        """#77 の候補ごとのURLを、台詞表の該当する候補の位置へ転送する。"""
        key = LineKey(character, command, outcome, rule, candidate)
        if find_line(definitions, key) is None:
            raise HTTPException(404, "台詞がありません")
        url = f"{root_path}/editor/dialogue/{key.anchor}"
        return RedirectResponse(url, status_code=303)

    def draft_name(character: str) -> str | None:
        """未登録の人物なら、下書きの名前（空ならID）を返す。登録済みや下書きがなければ None。"""
        if character in definitions.characters:
            return None
        draft = drafts.get_character(character)
        if draft is None:
            return None
        return draft.character.name.strip() or character

    def label(key: TableKey) -> str:
        return table_label(definitions, key, draft_name(key.character))

    def table_or_404(key: TableKey) -> TableText:
        """台詞ファイルにある台詞表を入力欄の値にして返す。

        登録済みの人物と、下書きのある未登録の人物は、ゲームが使う台詞表をひな形から
        書き始められる。
        """
        table = find_table(definitions, key)
        if table is not None:
            return table_text(table)
        tables = (
            game_tables(definitions.commands)
            if key.character in definitions.characters
            or draft_name(key.character) is not None
            else ()
        )
        if (key.command, key.outcome) in tables:
            return TEMPLATE_TABLE
        raise HTTPException(404, "台詞がありません")

    def table_page(
        request: Request,
        key: TableKey,
        *,
        table: TableText,
        version: int,
        message: str | None = None,
        saved: bool = False,
        preview: Preview | None = None,
        latest: Draft | None = None,
        original: TableText | None = None,
        status: int = 200,
    ) -> HTMLResponse:
        """台詞表の編集画面。HTMXの送信には入力欄の部分だけを返す。

        original は下書きを書き始めたときの元の台詞表で、今の台詞表と違うときだけ知らせる。
        """
        current = table_or_404(key)
        draft = drafts.get(key)
        name = (
            "editor_table_form.html"
            if "HX-Request" in request.headers
            else "editor_table.html"
        )
        return templates.TemplateResponse(
            request,
            name,
            {
                "key": key,
                "label": label(key),
                "registered": find_table(definitions, key) is not None,
                "deleted": draft is not None and draft.deleted,
                "table": table,
                "current": current,
                "changed": original if original not in (None, current) else None,
                "version": version,
                "message": message,
                "saved": saved,
                "preview": preview,
                "latest": latest,
                "problems": table_problems(table),
                "items": item_choices(),
                "name": draft_name(key.character)
                or definitions.characters[key.character].profile.name,
                "command": command_names(definitions.commands).get(
                    key.command, key.command
                ),
                "outcome": OUTCOMES.get(key.outcome, key.outcome),
            },
            status_code=status,
        )

    @app.get(
        "/editor/dialogue/{character}/{command}/{outcome}",
        response_class=HTMLResponse,
    )
    def edit_table(
        request: Request, character: str, command: str, outcome: str
    ) -> HTMLResponse:
        key = TableKey(character, command, outcome)
        current = table_or_404(key)
        draft = drafts.get(key)
        saved = request.query_params.get("saved") == "1"
        if draft is None:
            table = drafts.legacy(key, current) or current
            return table_page(request, key, table=table, version=0)
        return table_page(
            request,
            key,
            table=draft.table,
            version=draft.version,
            saved=saved,
            original=draft.original,
        )

    @app.post("/editor/dialogue/{character}/{command}/{outcome}", response_model=None)
    async def post_table(
        request: Request, character: str, command: str, outcome: str
    ) -> Response:
        """「下書き保存」なら保存し、それ以外のボタンは操作を反映した入力欄を返す。"""
        if not _same_site(request):
            raise HTTPException(403, "外部のサイトからは保存できません")
        key = TableKey(character, command, outcome)
        current = table_or_404(key)
        fields = parse_qs(
            (await request.body()).decode("utf-8"), keep_blank_values=True
        )
        form = {name: values[0] for name, values in fields.items()}
        try:
            table = parse_table_form(form)
            version = int(form.get("version", ""))
        except ValueError:
            raise HTTPException(400, "入力欄の値を読めません") from None
        op = form.get("op", "save")
        if op == "discard":
            try:
                await run_in_threadpool(drafts.discard, key, version)
            except StaleDraft as error:
                latest = error.latest
                return table_page(
                    request,
                    key,
                    table=table,
                    version=latest.version if latest else 0,
                    message="破棄できません：別の端末で先に保存されています。もう一度確認してから破棄してください",
                    latest=latest,
                    status=409,
                )
            if "HX-Request" not in request.headers:
                url = f"{root_path}/editor/dialogue/{key.path}"
                return RedirectResponse(url, status_code=303)
            return table_page(request, key, table=current, version=0)
        if op == "delete":
            if find_table(definitions, key) is None:
                raise HTTPException(404, "台詞ファイルにない台詞表です")
            try:
                draft = await run_in_threadpool(
                    drafts.save, key, current, version, current, deleted=True
                )
            except StaleDraft as error:
                latest = error.latest
                return table_page(
                    request,
                    key,
                    table=table,
                    version=latest.version if latest else 0,
                    message="削除できません：別の端末で先に保存されています。最新の下書きを確認してください",
                    latest=latest,
                    status=409,
                )
            if "HX-Request" not in request.headers:
                url = f"{root_path}/editor/dialogue/{key.path}"
                return RedirectResponse(url, status_code=303)
            return table_page(request, key, table=draft.table, version=draft.version)
        if op != "save":
            # プレビューも含め、ゲームの状態と下書きには触れずに入力欄を返す
            return table_page(
                request,
                key,
                table=apply_op(table, op),
                version=version,
                preview=preview_of(table, op),
            )
        try:
            draft = await run_in_threadpool(drafts.save, key, table, version, current)
        except StaleDraft as error:
            message = "保存できません：別の端末で先に保存されています。最新の下書きを確認してください"
            latest = error.latest
            return table_page(
                request,
                key,
                table=table,
                version=latest.version if latest else 0,
                message=message,
                latest=latest,
                status=409,
            )
        except OSError:
            message = (
                "保存できません：下書きを書き込めませんでした。もう一度保存してください"
            )
            return table_page(
                request, key, table=table, version=version, message=message, status=503
            )
        if "HX-Request" not in request.headers:
            url = f"{root_path}/editor/dialogue/{key.path}?saved=1"
            return RedirectResponse(url, status_code=303)
        return table_page(
            request,
            key,
            table=draft.table,
            version=draft.version,
            saved=True,
            original=draft.original,
        )

    @app.get("/editor/characters", response_class=HTMLResponse)
    def character_list(request: Request) -> HTMLResponse:
        found = drafts.character_drafts()
        characters = [
            (
                key,
                definition.profile.name,
                key in found,
                True,
                definition.disabled,
                key in found and found[key].deleted,
            )
            for key, definition in definitions.characters.items()
        ]
        characters.extend(
            (key, draft.character.name or key, True, False, False, False)
            for key, draft in found.items()
            if key not in definitions.characters
        )
        return templates.TemplateResponse(
            request, "editor_characters.html", {"characters": characters}
        )

    def table_state(key: TableKey) -> str:
        """人物の画面に出す台詞表の状態。下書きがあれば作成済みより優先する。"""
        draft = drafts.get(key)
        if draft is not None:
            return "削除予定" if draft.deleted else "下書きあり"
        if find_table(definitions, key) is not None:
            return "作成済み"
        return "未作成"

    def character_page(
        request: Request,
        character_id: str | None,
        *,
        text: CharacterText,
        version: int,
        new_id: str = "",
        message: str | None = None,
        saved: bool = False,
        preview: bool = False,
        status: int = 200,
    ) -> HTMLResponse:
        """人物の編集画面。character_id が None なら新しい人物（IDを入力する）。"""
        registered = character_id in definitions.characters
        draft = drafts.get_character(character_id) if character_id else None
        return templates.TemplateResponse(
            request,
            "editor_character.html",
            {
                "character_id": character_id,
                "registered": registered,
                "deleted": draft is not None and draft.deleted,
                "new_id": new_id,
                "text": text,
                "version": version,
                "message": message,
                "saved": saved,
                "preview": preview,
                "problems": character_problems(text),
                "experiences": EXPERIENCES,
                "templates": []
                if character_id is None or registered
                else [
                    (key, label(key), drafts.get(key) is not None)
                    for key in (
                        TableKey(character_id, command, outcome)
                        for command, outcome in game_tables(definitions.commands)
                    )
                ],
                "tables": [
                    (key, label(key), table_state(key))
                    for key in (
                        TableKey(character_id, command, outcome)
                        for command, outcome in game_tables(definitions.commands)
                    )
                ]
                if character_id is not None and registered
                else [],
            },
            status_code=status,
        )

    async def read_form(request: Request) -> dict[str, str]:
        fields = parse_qs(
            (await request.body()).decode("utf-8"), keep_blank_values=True
        )
        return {name: values[0] for name, values in fields.items()}

    def form_version(form: dict[str, str]) -> int:
        try:
            return int(form.get("version", ""))
        except ValueError:
            raise HTTPException(400, "入力欄の値を読めません") from None

    @app.get("/editor/characters/new", response_class=HTMLResponse)
    def new_character(request: Request) -> HTMLResponse:
        new_id = next_id(
            "character", {*definitions.characters, *drafts.character_drafts()}
        )
        return character_page(
            request, None, text=CharacterText(), version=0, new_id=new_id
        )

    @app.post("/editor/characters/new", response_model=None)
    async def post_new_character(request: Request) -> Response:
        """IDを確かめて新しい人物の下書きを保存する。プレビューは何も保存しない。"""
        if not _same_site(request):
            raise HTTPException(403, "外部のサイトからは保存できません")
        form = await read_form(request)
        text = parse_character_form(form)
        version = form_version(form)
        new_id = form.get("id", "").strip()
        if form.get("op", "save") != "save":
            return character_page(
                request, None, text=text, version=version, new_id=new_id, preview=True
            )
        try:
            await run_in_threadpool(
                drafts.save_character,
                new_id,
                text,
                0,
                None,
                taken=set(definitions.characters),
            )
        except BadId as error:
            return character_page(
                request,
                None,
                text=text,
                version=version,
                new_id=new_id,
                message=f"保存できません：{error}",
                status=409,
            )
        except OSError:
            return character_page(
                request,
                None,
                text=text,
                version=version,
                new_id=new_id,
                message="保存できません：下書きを書き込めませんでした。もう一度保存してください",
                status=503,
            )
        url = f"{root_path}/editor/characters/{new_id}?saved=1"
        return RedirectResponse(url, status_code=303)

    def current_character(character_id: str) -> CharacterText | None:
        """コンテンツにある人物を入力欄の値にして返す。未登録なら None。"""
        definition = definitions.characters.get(character_id)
        return None if definition is None else character_text(definition)

    @app.get("/editor/characters/{character_id}", response_class=HTMLResponse)
    def edit_character(request: Request, character_id: str) -> HTMLResponse:
        current = current_character(character_id)
        draft = drafts.get_character(character_id)
        if draft is not None:
            return character_page(
                request,
                character_id,
                text=draft.character,
                version=draft.version,
                saved=request.query_params.get("saved") == "1",
            )
        if current is None:
            raise HTTPException(404, "人物がいません")
        return character_page(request, character_id, text=current, version=0)

    @app.post("/editor/characters/{character_id}", response_model=None)
    async def post_character(request: Request, character_id: str) -> Response:
        """人物の下書きを保存する。IDはURLのものを使い、入力欄からは変えられない。"""
        if not _same_site(request):
            raise HTTPException(403, "外部のサイトからは保存できません")
        current = current_character(character_id)
        if current is None and drafts.get_character(character_id) is None:
            raise HTTPException(404, "人物がいません")
        form = await read_form(request)
        text = parse_character_form(form)
        version = form_version(form)
        op = form.get("op", "save")
        if op == "discard":
            try:
                await run_in_threadpool(drafts.discard_character, character_id, version)
            except StaleDraft:
                latest = drafts.get_character(character_id)
                return character_page(
                    request,
                    character_id,
                    text=text,
                    version=latest.version if latest else 0,
                    message="破棄できません：別の端末で先に保存されています。もう一度確認してから破棄してください",
                    status=409,
                )
            return RedirectResponse(f"{root_path}/editor/characters", status_code=303)
        if op == "delete":
            if current is None:
                raise HTTPException(404, "人物が登録されていません")
            try:
                await run_in_threadpool(
                    drafts.save_character,
                    character_id,
                    current,
                    version,
                    current,
                    deleted=True,
                )
            except StaleDraft:
                latest = drafts.get_character(character_id)
                return character_page(
                    request,
                    character_id,
                    text=text,
                    version=latest.version if latest else 0,
                    message="削除できません：別の端末で先に保存されています。もう一度確認してから削除してください",
                    status=409,
                )
            return RedirectResponse(f"{root_path}/editor/characters", status_code=303)
        if op != "save":
            return character_page(
                request, character_id, text=text, version=version, preview=True
            )
        try:
            await run_in_threadpool(
                drafts.save_character, character_id, text, version, current
            )
        except StaleDraft:
            latest = drafts.get_character(character_id)
            return character_page(
                request,
                character_id,
                text=text,
                version=latest.version if latest else 0,
                message="保存できません：別の端末で先に保存されています。もう一度確認してから保存してください",
                status=409,
            )
        except OSError:
            return character_page(
                request,
                character_id,
                text=text,
                version=version,
                message="保存できません：下書きを書き込めませんでした。もう一度保存してください",
                status=503,
            )
        url = f"{root_path}/editor/characters/{character_id}?saved=1"
        return RedirectResponse(url, status_code=303)

    @app.get("/editor/requests", response_class=HTMLResponse)
    def request_list(request: Request) -> HTMLResponse:
        found = drafts.request_drafts()
        rows = [
            (
                key,
                r.title,
                key in found,
                True,
                r.disabled,
                key in found and found[key].deleted,
            )
            for key, r in definitions.requests.items()
        ]
        rows.extend(
            (key, draft.request.title or key, True, False, False, False)
            for key, draft in found.items()
            if key not in definitions.requests
        )
        return templates.TemplateResponse(
            request, "editor_requests.html", {"requests": rows}
        )

    def character_choices() -> list[tuple[str, str]]:
        """対象人物の選択欄。登録済みの人物と未登録の人物の下書き。"""
        choices = [
            (k, d.profile.name + ("（無効）" if d.disabled else ""))
            for k, d in definitions.characters.items()
        ]
        choices.extend(
            (k, f"{d.character.name or k}（未登録）")
            for k, d in drafts.character_drafts().items()
            if k not in definitions.characters
        )
        return choices

    def prerequisite_choices(request_id: str | None) -> list[tuple[str, str]]:
        """前提依頼の選択欄。登録済みの依頼とほかの依頼の下書き（自分自身は除く）。"""
        choices = [
            (k, r.title) for k, r in definitions.requests.items() if k != request_id
        ]
        choices.extend(
            (k, f"{d.request.title or k}（未登録）")
            for k, d in drafts.request_drafts().items()
            if k not in definitions.requests and k != request_id
        )
        return choices

    def target_profile(character: str) -> CharacterText | None:
        """プレビューに出す対象人物。未登録なら下書きの値、どちらもなければ None。"""
        definition = definitions.characters.get(character)
        if definition is not None:
            return character_text(definition)
        draft = drafts.get_character(character)
        return None if draft is None else draft.character

    def draft_request_problems(
        request_id: str, text: RequestText
    ) -> list[tuple[str, str]]:
        """編集画面に出す理由。登録済みと下書きの人物・依頼をすべて参照できるものとする。"""
        prerequisites = {k: r.prerequisite for k, r in definitions.requests.items()}
        prerequisites |= {
            k: d.request.prerequisite or None
            for k, d in drafts.request_drafts().items()
        }
        characters = {*definitions.characters, *drafts.character_drafts()}
        return request_problems(request_id, text, characters, prerequisites)

    def request_page(
        request: Request,
        request_id: str | None,
        *,
        text: RequestText,
        version: int,
        new_id: str = "",
        message: str | None = None,
        saved: bool = False,
        preview: bool = False,
        status: int = 200,
    ) -> HTMLResponse:
        """依頼の編集画面。request_id が None なら新しい依頼（IDを入力する）。"""
        problems: dict[str, list[str]] = {}
        for field, reason in draft_request_problems(request_id or new_id, text):
            problems.setdefault(field, []).append(reason)
        draft = drafts.get_request(request_id) if request_id else None
        return templates.TemplateResponse(
            request,
            "editor_request.html",
            {
                "request_id": request_id,
                "registered": request_id in definitions.requests,
                "deleted": draft is not None and draft.deleted,
                "new_id": new_id,
                "text": text,
                "version": version,
                "message": message,
                "saved": saved,
                "preview": preview,
                "stats": STATS,
                "characters": character_choices(),
                "prerequisites": prerequisite_choices(request_id),
                "profile": target_profile(text.character) if preview else None,
                "problems": problems,
            },
            status_code=status,
        )

    def read_request_form(form: dict[str, str]) -> RequestText:
        try:
            return parse_request_form(form)
        except ValueError:
            raise HTTPException(400, "入力欄の値を読めません") from None

    @app.get("/editor/requests/new", response_class=HTMLResponse)
    def new_request(request: Request) -> HTMLResponse:
        new_id = next_id("request", {*definitions.requests, *drafts.request_drafts()})
        return request_page(request, None, text=RequestText(), version=0, new_id=new_id)

    @app.post("/editor/requests/new", response_model=None)
    async def post_new_request(request: Request) -> Response:
        """IDを確かめて新しい依頼の下書きを保存する。保存以外の操作は何も保存しない。"""
        if not _same_site(request):
            raise HTTPException(403, "外部のサイトからは保存できません")
        form = await read_form(request)
        text = read_request_form(form)
        version = form_version(form)
        new_id = form.get("id", "").strip()
        op = form.get("op", "save")
        if op != "save":
            return request_page(
                request,
                None,
                text=apply_goal_op(text, op),
                version=version,
                new_id=new_id,
                preview=op == "preview",
            )
        try:
            await run_in_threadpool(
                drafts.save_request,
                new_id,
                text,
                0,
                None,
                taken=set(definitions.requests),
            )
        except BadId as error:
            return request_page(
                request,
                None,
                text=text,
                version=version,
                new_id=new_id,
                message=f"保存できません：{error}",
                status=409,
            )
        except OSError:
            return request_page(
                request,
                None,
                text=text,
                version=version,
                new_id=new_id,
                message="保存できません：下書きを書き込めませんでした。もう一度保存してください",
                status=503,
            )
        url = f"{root_path}/editor/requests/{new_id}?saved=1"
        return RedirectResponse(url, status_code=303)

    def current_request(request_id: str) -> RequestText | None:
        """コンテンツにある依頼を入力欄の値にして返す。未登録なら None。"""
        found = definitions.requests.get(request_id)
        return None if found is None else request_text(found)

    @app.get("/editor/requests/{request_id}", response_class=HTMLResponse)
    def edit_request(request: Request, request_id: str) -> HTMLResponse:
        draft = drafts.get_request(request_id)
        if draft is not None:
            return request_page(
                request,
                request_id,
                text=draft.request,
                version=draft.version,
                saved=request.query_params.get("saved") == "1",
            )
        current = current_request(request_id)
        if current is None:
            raise HTTPException(404, "依頼がありません")
        return request_page(request, request_id, text=current, version=0)

    @app.post("/editor/requests/{request_id}", response_model=None)
    async def post_request(request: Request, request_id: str) -> Response:
        """依頼の下書きを保存する。IDはURLのものを使い、入力欄からは変えられない。"""
        if not _same_site(request):
            raise HTTPException(403, "外部のサイトからは保存できません")
        current = current_request(request_id)
        if current is None and drafts.get_request(request_id) is None:
            raise HTTPException(404, "依頼がありません")
        form = await read_form(request)
        text = read_request_form(form)
        version = form_version(form)
        op = form.get("op", "save")
        if op == "discard":
            try:
                await run_in_threadpool(drafts.discard_request, request_id, version)
            except StaleDraft:
                latest = drafts.get_request(request_id)
                return request_page(
                    request,
                    request_id,
                    text=text,
                    version=latest.version if latest else 0,
                    message="破棄できません：別の端末で先に保存されています。もう一度確認してから破棄してください",
                    status=409,
                )
            return RedirectResponse(f"{root_path}/editor/requests", status_code=303)
        if op == "delete":
            if current is None:
                raise HTTPException(404, "依頼が登録されていません")
            try:
                await run_in_threadpool(
                    drafts.save_request,
                    request_id,
                    current,
                    version,
                    current,
                    deleted=True,
                )
            except StaleDraft:
                latest = drafts.get_request(request_id)
                return request_page(
                    request,
                    request_id,
                    text=text,
                    version=latest.version if latest else 0,
                    message="削除できません：別の端末で先に保存されています。もう一度確認してから削除してください",
                    status=409,
                )
            return RedirectResponse(f"{root_path}/editor/requests", status_code=303)
        if op != "save":
            return request_page(
                request,
                request_id,
                text=apply_goal_op(text, op),
                version=version,
                preview=op == "preview",
            )
        try:
            await run_in_threadpool(
                drafts.save_request, request_id, text, version, current
            )
        except StaleDraft:
            latest = drafts.get_request(request_id)
            return request_page(
                request,
                request_id,
                text=text,
                version=latest.version if latest else 0,
                message="保存できません：別の端末で先に保存されています。もう一度確認してから保存してください",
                status=409,
            )
        except OSError:
            return request_page(
                request,
                request_id,
                text=text,
                version=version,
                message="保存できません：下書きを書き込めませんでした。もう一度保存してください",
                status=503,
            )
        url = f"{root_path}/editor/requests/{request_id}?saved=1"
        return RedirectResponse(url, status_code=303)

    @app.get("/editor/traits", response_class=HTMLResponse)
    def trait_list(request: Request) -> HTMLResponse:
        query = request.query_params.get("q", "")
        found = drafts.trait_drafts()
        rows = []
        for key in dict.fromkeys((*definitions.traits, *found)):
            registered = definitions.traits.get(key)
            draft = found.get(key)
            text = draft.text if draft is not None else current_trait(key)
            assert text is not None
            if query in text.name:
                rows.append(
                    (
                        key,
                        trait_route_key(key),
                        text.name or key,
                        registered is not None,
                        draft is not None,
                        text.disabled,
                        draft is not None and draft.deleted,
                    )
                )
        return templates.TemplateResponse(
            request, "editor_traits.html", {"traits": rows, "query": query}
        )

    def current_trait(trait_id: str) -> TraitText | None:
        trait = definitions.traits.get(trait_id)
        return (
            None
            if trait is None
            else TraitText(trait.name, trait.description, trait.disabled)
        )

    def trait_id_from_path(key: str) -> str:
        if key.startswith("~"):
            for trait_id in (*definitions.traits, *drafts.trait_drafts()):
                if trait_route_key(trait_id) == key:
                    return trait_id
            raise HTTPException(404, "素質がありません")
        return key

    def trait_name_problem(trait_id: str | None, text: TraitText) -> str | None:
        name = text.name.strip()
        if not name:
            return "名前を入力してください"
        names = {key: trait.name for key, trait in definitions.traits.items()}
        names.update(
            {
                key: draft.text.name
                for key, draft in drafts.trait_drafts().items()
                if not draft.deleted
            }
        )
        if any(
            key != trait_id and other.strip() == name for key, other in names.items()
        ):
            return f"名前 {name} がほかの素質と重なっています"
        return None

    def trait_page(
        request: Request,
        trait_id: str,
        text: TraitText,
        version: int,
        *,
        new: bool = False,
        message: str | None = None,
        status: int = 200,
    ) -> HTMLResponse:
        draft = None if new else drafts.get_trait(trait_id)
        return templates.TemplateResponse(
            request,
            "editor_trait.html",
            {
                "trait_id": trait_id,
                "route_key": trait_route_key(trait_id),
                "new": new,
                "text": text,
                "version": version,
                "drafted": draft is not None,
                "deleted": draft is not None and draft.deleted,
                "registered": not new and trait_id in definitions.traits,
                "saved": message is None
                and not new
                and version > 0
                and request.query_params.get("saved") == "1",
                "message": message,
                "problem": trait_name_problem(None if new else trait_id, text),
            },
            status_code=status,
        )

    @app.get("/editor/traits/{trait_id}", response_class=HTMLResponse)
    def edit_trait(request: Request, trait_id: str) -> HTMLResponse:
        if trait_id == "new":
            new_id = next_id("trait", {*definitions.traits, *drafts.trait_drafts()})
            return trait_page(request, new_id, TraitText(), 0, new=True)
        trait_id = trait_id_from_path(trait_id)
        draft = drafts.get_trait(trait_id)
        if draft is not None:
            return trait_page(request, trait_id, draft.text, draft.version)
        current = current_trait(trait_id)
        if current is None:
            raise HTTPException(404, "素質がありません")
        return trait_page(request, trait_id, current, 0)

    @app.post("/editor/traits/{trait_id}", response_model=None)
    async def post_trait(request: Request, trait_id: str) -> Response:
        if not _same_site(request):
            raise HTTPException(403, "外部のサイトからは保存できません")
        new = trait_id == "new"
        if not new:
            trait_id = trait_id_from_path(trait_id)
        current = None if new else current_trait(trait_id)
        draft = None if new else drafts.get_trait(trait_id)
        if not new and current is None and draft is None:
            raise HTTPException(404, "素質がありません")
        form = await read_form(request)
        text = TraitText(
            form.get("name", ""),
            form.get("description", "").replace("\r\n", "\n").replace("\r", "\n"),
            "disabled" in form,
        )
        version = form_version(form)
        op = form.get("op", "save")
        if op not in (("save",) if new else ("save", "discard", "delete")):
            raise HTTPException(400, "操作を読めません")
        if op == "delete" and current is None:
            raise HTTPException(404, "素質が登録されていません")
        if (
            op != "discard"
            and draft is not None
            and draft.deleted
            and version == draft.version
        ):
            raise HTTPException(409, "削除予定を取り消すには下書きを破棄してください")
        action = {"discard": "破棄", "delete": "削除", "save": "保存"}[op]
        if new:
            trait_id = form.get("id", "").strip()
        try:
            if op == "discard":
                await run_in_threadpool(drafts.discard_trait, trait_id, version)
                return RedirectResponse(f"{root_path}/editor/traits", status_code=303)
            await run_in_threadpool(
                drafts.save_trait,
                trait_id,
                current if op == "delete" and current is not None else text,
                0 if new else version,
                current,
                taken=set(definitions.traits) if new else None,
                deleted=op == "delete",
            )
        except BadId as error:
            return trait_page(
                request,
                trait_id,
                text,
                version,
                new=new,
                message=f"保存できません：{error}",
                status=409,
            )
        except StaleDraft:
            latest = drafts.get_trait(trait_id)
            return trait_page(
                request,
                trait_id,
                text,
                latest.version if latest else 0,
                message=f"{action}できません：別の端末で先に保存されています。もう一度確認してください",
                status=409,
            )
        except OSError:
            return trait_page(
                request,
                trait_id,
                text,
                version,
                new=new,
                message=f"{action}できません：下書きを更新できませんでした。もう一度{action}してください",
                status=503,
            )
        url = f"{root_path}/editor/traits"
        if op == "save":
            url += f"/{trait_route_key(trait_id)}?saved=1"
        return RedirectResponse(url, status_code=303)

    @app.get("/editor/commands", response_class=HTMLResponse)
    def command_list(request: Request) -> HTMLResponse:
        found = drafts.command_drafts()
        rows = [
            (
                key,
                c.name,
                key in found,
                True,
                c.disabled,
                key in found and found[key].deleted,
            )
            for key, c in definitions.commands.items()
        ]
        rows.extend(
            (key, draft.command.name or key, True, False, False, False)
            for key, draft in found.items()
            if key not in definitions.commands
        )
        return templates.TemplateResponse(
            request, "editor_commands.html", {"commands": rows}
        )

    def draft_command_problems(
        command_id: str, text: CommandText
    ) -> list[tuple[str, str]]:
        """編集画面に出す理由。ほかの登録済みのコマンドと下書きの表示名と照らす。"""
        commands = {k: command_text(c) for k, c in definitions.commands.items()}
        commands |= {k: d.command for k, d in drafts.command_drafts().items()}
        others = {
            name
            for key, other in commands.items()
            if key != command_id
            for name in shown_names(other)
        }
        return command_problems(text, others)

    def command_page(
        request: Request,
        command_id: str | None,
        *,
        text: CommandText,
        version: int,
        new_id: str = "",
        message: str | None = None,
        saved: bool = False,
        status: int = 200,
    ) -> HTMLResponse:
        """コマンドの編集画面。command_id が None なら新しいコマンド（IDを入力する）。"""
        problems: dict[str, list[str]] = {}
        for field, reason in draft_command_problems(command_id or new_id, text):
            problems.setdefault(field, []).append(reason)
        draft = drafts.get_command(command_id) if command_id else None
        return templates.TemplateResponse(
            request,
            "editor_command.html",
            {
                "command_id": command_id,
                "registered": command_id in definitions.commands,
                "deleted": draft is not None and draft.deleted,
                "new_id": new_id,
                "text": text,
                "version": version,
                "message": message,
                "saved": saved,
                "categories": CATEGORY_LABELS,
                "judgements": JUDGEMENTS,
                "outcomes": OUTCOME_LABELS,
                "parts": PARTS,
                "problems": problems,
            },
            status_code=status,
        )

    def read_command_form(form: dict[str, str]) -> CommandText:
        try:
            return parse_command_form(form)
        except ValueError:
            raise HTTPException(400, "入力欄の値を読めません") from None

    def taken_command_ids() -> set[str]:
        """新しいコマンドに使えないID。登録済みのIDと切り替えのコマンドID。"""
        taken = set(definitions.commands)
        for command in definitions.commands.values():
            taken |= set(switch_names(command))
        return taken

    @app.get("/editor/commands/new", response_class=HTMLResponse)
    def new_command(request: Request) -> HTMLResponse:
        new_id = next_id("command", {*definitions.commands, *drafts.command_drafts()})
        return command_page(request, None, text=CommandText(), version=0, new_id=new_id)

    @app.post("/editor/commands/new", response_model=None)
    async def post_new_command(request: Request) -> Response:
        """IDを確かめて新しいコマンドの下書きを保存する。保存以外の操作は何も保存しない。"""
        if not _same_site(request):
            raise HTTPException(403, "外部のサイトからは保存できません")
        form = await read_form(request)
        text = read_command_form(form)
        version = form_version(form)
        new_id = form.get("id", "").strip()
        op = form.get("op", "save")
        if op != "save":
            return command_page(
                request,
                None,
                text=apply_command_op(text, op),
                version=version,
                new_id=new_id,
            )
        try:
            await run_in_threadpool(
                drafts.save_command,
                new_id,
                text,
                0,
                None,
                taken=taken_command_ids(),
            )
        except BadId as error:
            return command_page(
                request,
                None,
                text=text,
                version=version,
                new_id=new_id,
                message=f"保存できません：{error}",
                status=409,
            )
        except OSError:
            return command_page(
                request,
                None,
                text=text,
                version=version,
                new_id=new_id,
                message="保存できません：下書きを書き込めませんでした。もう一度保存してください",
                status=503,
            )
        url = f"{root_path}/editor/commands/{new_id}?saved=1"
        return RedirectResponse(url, status_code=303)

    def current_command(command_id: str) -> CommandText | None:
        """コンテンツにあるコマンドを入力欄の値にして返す。未登録なら None。"""
        found = definitions.commands.get(command_id)
        return None if found is None else command_text(found)

    @app.get("/editor/commands/{command_id}", response_class=HTMLResponse)
    def edit_command(request: Request, command_id: str) -> HTMLResponse:
        draft = drafts.get_command(command_id)
        if draft is not None:
            return command_page(
                request,
                command_id,
                text=draft.command,
                version=draft.version,
                saved=request.query_params.get("saved") == "1",
            )
        current = current_command(command_id)
        if current is None:
            raise HTTPException(404, "コマンドがありません")
        return command_page(request, command_id, text=current, version=0)

    @app.post("/editor/commands/{command_id}", response_model=None)
    async def post_command(request: Request, command_id: str) -> Response:
        """コマンドの下書きを保存する。IDはURLのものを使い、入力欄からは変えられない。

        登録済みのコマンドのカテゴリは今のものを使い、入力欄からは変えられない。
        """
        if not _same_site(request):
            raise HTTPException(403, "外部のサイトからは保存できません")
        current = current_command(command_id)
        if current is None and drafts.get_command(command_id) is None:
            raise HTTPException(404, "コマンドがありません")
        form = await read_form(request)
        text = read_command_form(form)
        if current is not None:
            text = replace(text, category=current.category)
        version = form_version(form)
        op = form.get("op", "save")
        if op == "discard":
            try:
                await run_in_threadpool(drafts.discard_command, command_id, version)
            except StaleDraft:
                latest = drafts.get_command(command_id)
                return command_page(
                    request,
                    command_id,
                    text=text,
                    version=latest.version if latest else 0,
                    message="破棄できません：別の端末で先に保存されています。もう一度確認してから破棄してください",
                    status=409,
                )
            return RedirectResponse(f"{root_path}/editor/commands", status_code=303)
        if op == "delete":
            if current is None:
                raise HTTPException(404, "コマンドが登録されていません")
            try:
                await run_in_threadpool(
                    drafts.save_command,
                    command_id,
                    current,
                    version,
                    current,
                    deleted=True,
                )
            except StaleDraft:
                latest = drafts.get_command(command_id)
                return command_page(
                    request,
                    command_id,
                    text=text,
                    version=latest.version if latest else 0,
                    message="削除できません：別の端末で先に保存されています。もう一度確認してから削除してください",
                    status=409,
                )
            return RedirectResponse(f"{root_path}/editor/commands", status_code=303)
        if op != "save":
            return command_page(
                request,
                command_id,
                text=apply_command_op(text, op),
                version=version,
            )
        try:
            await run_in_threadpool(
                drafts.save_command, command_id, text, version, current
            )
        except StaleDraft:
            latest = drafts.get_command(command_id)
            return command_page(
                request,
                command_id,
                text=text,
                version=latest.version if latest else 0,
                message="保存できません：別の端末で先に保存されています。もう一度確認してから保存してください",
                status=409,
            )
        except OSError:
            return command_page(
                request,
                command_id,
                text=text,
                version=version,
                message="保存できません：下書きを書き込めませんでした。もう一度保存してください",
                status=503,
            )
        url = f"{root_path}/editor/commands/{command_id}?saved=1"
        return RedirectResponse(url, status_code=303)

    def character_label(character: str) -> str:
        """「人物：ハル」のような表示。未登録なら下書きの名前を使う。"""
        name = draft_name(character)
        if name is None:
            definition = definitions.characters.get(character)
            name = definition.profile.name if definition else character
        return f"人物：{name}"

    def request_label(request_id: str) -> str:
        """「依頼：花の市」のような表示。未登録なら下書きのタイトルを使う。"""
        found = definitions.requests.get(request_id)
        if found is not None:
            return f"依頼：{found.title}"
        draft = drafts.get_request(request_id)
        title = draft.request.title.strip() if draft else ""
        return f"依頼：{title or request_id}"

    def command_label(command_id: str) -> str:
        """「コマンド：ハグ」のような表示。未登録なら下書きの名前を使う。"""
        found = definitions.commands.get(command_id)
        if found is not None:
            return f"コマンド：{found.name}"
        draft = drafts.get_command(command_id)
        name = draft.command.name.strip() if draft else ""
        return f"コマンド：{name or command_id}"

    def applied_label(applied: Applied) -> str | None:
        """反映済みの人物・台詞表・依頼・コマンドの表示。今の定義にないものは None。

        削除したものは削除前の名前に「（削除）」を付ける。
        """
        key = applied.key
        if applied.deleted:
            if isinstance(key, CommandKey):
                return f"コマンド：{applied.name or key.id}（削除）"
            if isinstance(key, RequestKey):
                return f"依頼：{applied.name or key.id}（削除）"
            if isinstance(key, str):
                return f"人物：{applied.name or key}（削除）"
            if key.character not in definitions.characters:
                return None
            return f"{label(key)}（削除）"
        if isinstance(key, CommandKey):
            return command_label(key.id) if key.id in definitions.commands else None
        if isinstance(key, RequestKey):
            return request_label(key.id) if key.id in definitions.requests else None
        if isinstance(key, str):
            return character_label(key) if key in definitions.characters else None
        return label(key) if find_table(definitions, key) is not None else None

    def apply_page(
        request: Request,
        *,
        message: str | None = None,
        reasons: Sequence[str] = (),
        applied: list[str] | None = None,
        status: int = 200,
    ) -> HTMLResponse:
        """反映画面。下書きのある人物と台詞表を、未完成の理由とともに並べる。"""
        people = drafts.character_drafts()
        found = drafts.drafts({*definitions.dialogues, *people})
        published = [
            (text, a.applied_at)
            for a in drafts.applied()
            if (text := applied_label(a)) is not None
        ]
        return templates.TemplateResponse(
            request,
            "editor_apply.html",
            {
                "characters": [
                    (
                        key,
                        character_label(key)
                        + ("" if key in definitions.characters else "（新しい人物）")
                        + ("（削除）" if draft.deleted else "")
                        + (
                            "（無効）"
                            if draft.character.disabled and not draft.deleted
                            else ""
                        ),
                        draft,
                        [] if draft.deleted else character_problems(draft.character),
                    )
                    for key, draft in people.items()
                ],
                "drafts": [
                    (
                        key,
                        label(key) + ("（削除）" if draft.deleted else ""),
                        draft,
                        [] if draft.deleted else table_problems(draft.table),
                    )
                    for key, draft in found.items()
                ],
                "requests": [
                    (
                        key,
                        request_label(key)
                        + ("" if key in definitions.requests else "（新しい依頼）")
                        + ("（削除）" if draft.deleted else "")
                        + (
                            "（無効）"
                            if draft.request.disabled and not draft.deleted
                            else ""
                        ),
                        draft,
                        []
                        if draft.deleted
                        else [
                            problem_text(field, reason)
                            for field, reason in draft_request_problems(
                                key, draft.request
                            )
                        ],
                    )
                    for key, draft in drafts.request_drafts().items()
                ],
                "commands": [
                    (
                        key,
                        command_label(key)
                        + ("" if key in definitions.commands else "（新しいコマンド）")
                        + ("（削除）" if draft.deleted else "")
                        + (
                            "（無効）"
                            if draft.command.disabled and not draft.deleted
                            else ""
                        ),
                        draft,
                        []
                        if draft.deleted
                        else [
                            reason
                            for _, reason in draft_command_problems(key, draft.command)
                        ],
                    )
                    for key, draft in drafts.command_drafts().items()
                ],
                "message": message,
                "reasons": reasons,
                "published": published,
                "applied": applied,
            },
            status_code=status,
        )

    @app.get("/editor/apply", response_class=HTMLResponse)
    def apply_form(request: Request) -> HTMLResponse:
        return apply_page(request)

    @app.post("/editor/apply", response_class=HTMLResponse)
    async def apply(request: Request) -> HTMLResponse:
        """選んだ人物と台詞表の下書きをコンテンツに書き、ゲームの定義を読み直す。"""
        if not _same_site(request):
            raise HTTPException(403, "外部のサイトからは反映できません")
        fields = parse_qs(
            (await request.body()).decode("utf-8"), keep_blank_values=True
        )
        try:
            selected = {
                TableKey(*path.split("/")): int(fields[f"version-{path}"][0])
                for path in fields.get("table", [])
            }
            characters = {
                character: int(fields[f"version-character-{character}"][0])
                for character in fields.get("character", [])
            }
            requests = {
                request_id: int(fields[f"version-request-{request_id}"][0])
                for request_id in fields.get("request", [])
            }
            commands = {
                command_id: int(fields[f"version-command-{command_id}"][0])
                for command_id in fields.get("command", [])
            }
        except KeyError, TypeError, ValueError:
            raise HTTPException(400, "選んだ台詞表を読めません") from None
        labels = [character_label(c) for c in characters]
        labels += [label(key) for key in selected]
        labels += [request_label(r) for r in requests]
        labels += [command_label(c) for c in commands]
        try:
            (
                before,
                before_characters,
                before_requests,
                before_commands,
                written,
            ) = await run_in_threadpool(
                apply_selected, selected, characters, requests, commands
            )
        except ApplyRefused as error:
            return apply_page(
                request, message=str(error), reasons=error.reasons, status=409
            )
        except OSError:
            message = (
                "反映できません：ファイルを書き込めませんでした。"
                "元の内容と下書きはそのままです"
            )
            return apply_page(request, message=message, status=503)
        try:
            await run_in_threadpool(
                drafts.mark_applied,
                selected,
                before,
                datetime.now(),
                characters,
                before_characters,
                requests,
                before_requests,
                commands,
                before_commands,
            )
            await run_in_threadpool(drafts.record_files, content_dir, written)
        except OSError:
            message = "反映済みの記録と下書きの整理に失敗しました。下書きは残っています"
            return apply_page(request, message=message, applied=labels)
        return apply_page(request, applied=labels)

    @app.get("/editor/publish", response_class=HTMLResponse)
    def publish_form(request: Request) -> HTMLResponse:
        """反映済みの未公開差分をまとめて表示する。コミットも送信もしない。"""
        return publish_page(request)

    def publish_page(
        request: Request,
        *,
        message: str | None = None,
        reasons: Sequence[str] = (),
        detail: str = "",
        status: int = 200,
    ) -> HTMLResponse:
        """公開前の確認画面。message・reasons・detail は公開の結果と理由、Gitの出力。"""
        changes = unpublished_changes(content_dir, drafts)
        return templates.TemplateResponse(
            request,
            "editor_publish.html",
            {
                "changes": changes,
                "message": message,
                "reasons": reasons,
                "detail": detail,
                "unsent": drafts.unsent(),
            },
            status_code=status,
        )

    async def run_publish(request: Request, action: Callable[[], None]) -> HTMLResponse:
        """反映と排他にして公開か再送信を行い、結果の画面を返す。"""

        def run() -> None:
            with game_lock:
                action()

        try:
            await run_in_threadpool(run)
        except PublishRefused as error:
            return publish_page(
                request, message=str(error), reasons=error.reasons, status=409
            )
        except PushFailed as error:
            return publish_page(
                request, message=str(error), detail=error.detail, status=502
            )
        return publish_page(request, message="公開しました")

    @app.post("/editor/publish", response_class=HTMLResponse)
    async def publish_changes(request: Request) -> HTMLResponse:
        """確認した未公開差分をコミットし、upstream へ送る。"""
        labels = [
            text
            for a in reversed(drafts.applied())
            if (text := applied_label(a)) is not None
        ]
        message = "Webエディターから公開：" + "、".join(labels)

        digest = (await read_form(request)).get("digest", "")
        return await run_publish(
            request, lambda: publish(content_dir, drafts, digest, message)
        )

    @app.post("/editor/publish/retry", response_class=HTMLResponse)
    async def retry_publish(request: Request) -> HTMLResponse:
        """コミット済みで未送信の公開を送り直す。新しいコミットは作らない。"""
        return await run_publish(request, lambda: push(content_dir, drafts))

    def replace_game(game: Game) -> None:
        """進行中のゲームを、自動枠から新しい定義で読み直す。

        新しい定義と合わなければゲームを外し、タイトル画面で新規開始を促す。旧セーブとの
        不整合を理由に反映は止めない。
        """
        try:
            shared["game"] = load_game(
                save_dir, definitions=definitions, choose_line=game.choose_line
            )
        except SaveIncompatible as error:
            reason = error.reason
        except ValueError as error:
            reason = str(error)
        else:
            return
        del shared["game"]
        title_notice[:] = [
            f"進行中のゲームを新しい定義で続けられません：{reason}。新規開始してください"
        ]

    def apply_selected(
        selected: dict[TableKey, int],
        characters: dict[str, int],
        requests: dict[str, int],
        commands: dict[str, int],
    ) -> tuple[
        dict[TableKey, TableText | None],
        dict[str, CharacterText | None],
        dict[str, RequestText | None],
        dict[str, CommandText | None],
        tuple[Path, ...],
    ]:
        """共有ゲームの状態を確かめてから書き込み、定義を差し替える。反映前の内容と書いたファイルを返す。

        確認から差し替えまでの間に別端末でセッションが始まらないよう、開始と排他にする。
        """
        nonlocal definitions
        with game_lock:
            game = shared.get("game")
            if game is not None and game.session is not None:
                raise ApplyRefused("セッション中は反映できません")
            new, written = apply_drafts(
                content_dir,
                definitions,
                drafts,
                selected,
                characters,
                requests,
                commands,
            )
            before = {
                key: None
                if (table := find_table(definitions, key)) is None
                else table_text(table)
                for key in selected
            }
            before_characters = {c: current_character(c) for c in characters}
            before_requests = {r: current_request(r) for r in requests}
            before_commands = {c: current_command(c) for c in commands}
            definitions = new
            if game is not None:
                replace_game(game)
            return before, before_characters, before_requests, before_commands, written

    @app.get("/title", response_class=HTMLResponse)
    def title(request: Request) -> HTMLResponse:
        return title_page(request)

    @app.post("/new")
    def start() -> RedirectResponse:
        game = new_game(definitions, save_dir, choose_line=choose_line)
        game.autosave()
        shared["game"] = game
        title_notice.clear()
        return RedirectResponse(root_path + "/", status_code=303)

    @app.post("/load/{slot}", response_model=None)
    def load(request: Request, slot: str) -> Response:
        try:
            game = load_game(
                save_dir,
                _parse_slot(slot),
                definitions=definitions,
                choose_line=choose_line,
            )
        except ValueError as error:
            raise HTTPException(404, str(error)) from None
        except SaveIncompatible as error:
            # 読み込めない枠は移行しない。進行中のゲームはそのまま続けられる
            label = "自動枠" if slot == "auto" else f"枠{slot}"
            message = f"{label}をロードできません：{error.reason}"
            current = shared.get("game")
            if current is None:
                return title_page(request, message, 409)
            return home_page(request, current, message, 409)
        game.autosave()
        shared["game"] = game
        title_notice.clear()
        return RedirectResponse(root_path + "/", status_code=303)

    @app.post("/accept/{request_id}", response_model=None)
    def accept(request: Request, request_id: str) -> Response:
        game = shared.get("game")
        if game is None:
            return RedirectResponse(root_path + "/", status_code=303)
        try:
            game.accept_request(request_id)
        except ValueError as error:
            return home_page(request, game, f"受注できません：{error}", 409)
        except OSError:
            message = "自動保存に失敗しました。もう一度受注してください"
            return home_page(request, game, message, 503)
        return RedirectResponse(root_path + "/", status_code=303)

    @app.post("/save/{slot}", response_class=HTMLResponse)
    def save(request: Request, slot: int) -> HTMLResponse:
        game = shared.get("game")
        try:
            if game is None:
                raise ValueError("ゲームが開始されていません")
            game.save(slot)
            message = f"枠{slot}に保存しました"
        except ValueError as error:
            message = f"保存できません：{error}"
        return templates.TemplateResponse(
            request,
            "slot_list.html",
            {"slots": saved_slots(save_dir), "saving": True, "message": message},
        )

    return app


def _same_site(request: Request) -> bool:
    """この画面から送られた要求かを、ブラウザが付ける送信元の情報で判定する。

    Sec-Fetch-Site があれば same-origin だけを受け付ける。なければ Origin のホスト名と
    ポートを Host と比べる。中継でHTTPSを終端するため、方式（https/http）は比べない。
    どちらもない要求（ブラウザ以外）は受け付ける。
    """
    site = request.headers.get("sec-fetch-site")
    if site is not None:
        return site == "same-origin"
    origin = request.headers.get("origin")
    if origin is None:
        return True
    return urlsplit(origin).netloc == request.headers.get("host")


def _unlocked(before: list[Offer], game: Game) -> list[Offer]:
    """精算で新しく候補に加わった依頼を返す。"""
    known = {offer.id for offer in before}
    return [offer for offer in game.available_requests() if offer.id not in known]


def _parse_slot(text: str) -> Slot:
    if text == "auto":
        return "auto"
    try:
        return int(text)
    except ValueError:
        raise HTTPException(404) from None
