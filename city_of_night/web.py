import mimetypes
import random
from collections.abc import Callable, Sequence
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
    PARTS,
    CharacterText,
    character_problems,
    character_text,
    parse_character_form,
    suggest_id,
)
from .commands import FINISH, command_menu, find_item
from .editor import (
    COMMANDS,
    OUTCOMES,
    REQUIRED_TABLES,
    SELECT_FILTERS,
    TEMPLATE_TABLE,
    VALUE_FILTERS,
    VALUE_LABELS,
    ApplyRefused,
    CharacterDraft,
    Draft,
    DraftStore,
    IdRefused,
    LineKey,
    Preview,
    StaleCharacterDraft,
    StaleDraft,
    TableKey,
    TableText,
    apply_drafts,
    apply_op,
    filter_choices,
    find_line,
    find_lines,
    find_table,
    item_choices,
    parse_table_form,
    preview_of,
    table_label,
    table_problems,
    table_summary,
    table_text,
)
from .formatting import LogTurn, number, play_logged, result_rows, signed
from .game import (
    Game,
    Offer,
    Slot,
    has_save,
    load_definitions,
    load_game,
    new_game,
    saved_slots,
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
    if has_save(save_dir):
        shared["game"] = load_game(
            save_dir, definitions=definitions, choose_line=choose_line
        )

    def title_page(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(
            request,
            "title.html",
            {"playing": "game" in shared, "slots": saved_slots(save_dir)},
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
            "rows": list(result_rows(before, after)),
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

    def is_new_character(character_id: str) -> bool:
        """まだ反映していない、下書きだけの新しい人物か。"""
        return (
            character_id not in definitions.characters
            and character_id in drafts.character_ids()
        )

    def table_or_404(key: TableKey) -> TableText:
        """台詞ファイルにある台詞表を入力欄の値にして返す。

        新しい人物の必要な台詞表は、ファイルにまだないためひな形を返す。
        """
        table = find_table(definitions, key)
        if table is not None:
            return table_text(table)
        if (
            is_new_character(key.character)
            and (key.command, key.outcome) in REQUIRED_TABLES
        ):
            return TEMPLATE_TABLE
        raise HTTPException(404, "台詞がありません")

    def character_name(character_id: str) -> str:
        """人物の名前。新しい人物は下書きの名前（未入力ならID）。"""
        definition = definitions.characters.get(character_id)
        if definition is not None:
            return definition.profile.name
        draft = drafts.character(character_id)
        name = draft.character.name.strip() if draft else ""
        return name or character_id

    def dialogue_label(key: TableKey) -> str:
        """「アカリ・会話・成功」のような台詞表の表示。"""
        return "・".join(
            (
                character_name(key.character),
                COMMANDS.get(key.command, key.command),
                OUTCOMES.get(key.outcome, key.outcome),
            )
        )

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
                "label": dialogue_label(key),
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
                "name": character_name(key.character),
                "command": COMMANDS.get(key.command, key.command),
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

    def character_or_404(character_id: str) -> CharacterText | None:
        """読み込み済みのキャラクターを入力欄の値にして返す。新しい人物の下書きなら None。"""
        definition = definitions.characters.get(character_id)
        if definition is not None:
            return character_text(definition)
        if character_id in drafts.character_ids():
            return None
        raise HTTPException(404, "キャラクターがいません")

    def character_label(character_id: str) -> str:
        name = character_name(character_id)
        return f"{name}（新しい人物）" if is_new_character(character_id) else name

    def required_tables(character_id: str) -> list[tuple[TableKey, str]]:
        """人物に必要な台詞表と、その下書きの状態（未完成・完成・登録済み）。"""
        result = []
        for command, outcome in REQUIRED_TABLES:
            key = TableKey(character_id, command, outcome)
            draft = drafts.get(key)
            if draft is None:
                state = "登録済み"
            else:
                state = "未完成" if table_problems(draft.table) else "完成"
            result.append((key, state))
        return result

    def character_page(
        request: Request,
        character_id: str,
        *,
        character: CharacterText,
        version: int,
        message: str | None = None,
        saved: bool = False,
        latest: CharacterDraft | None = None,
        preview: bool = False,
        status: int = 200,
    ) -> HTMLResponse:
        """キャラクターの編集画面。HTMXの送信には入力欄の部分だけを返す。"""
        name = (
            "editor_character_form.html"
            if "HX-Request" in request.headers
            else "editor_character.html"
        )
        return templates.TemplateResponse(
            request,
            name,
            {
                "character_id": character_id,
                "label": character_label(character_id),
                "tables": required_tables(character_id),
                "commands": COMMANDS,
                "outcomes": OUTCOMES,
                "character": character,
                "parts": PARTS,
                "version": version,
                "message": message,
                "saved": saved,
                "latest": latest,
                "problems": character_problems(character),
                "preview": preview,
            },
            status_code=status,
        )

    def character_marks(character_id: str) -> list[str]:
        """一覧で人物に付ける印。新しい人物は人物と必要な台詞がすべて完成するまで未完成。"""
        draft = drafts.character(character_id)
        if is_new_character(character_id):
            incomplete = (
                draft is None
                or character_problems(draft.character)
                or any(state == "未完成" for _, state in required_tables(character_id))
            )
            return ["未完成" if incomplete else "反映できます"]
        if draft is None:
            return []
        return [
            "下書きあり",
            *(["未完成"] if character_problems(draft.character) else []),
        ]

    @app.get("/editor/characters", response_class=HTMLResponse)
    def character_list(request: Request) -> HTMLResponse:
        new = [c for c in drafts.character_ids() if c not in definitions.characters]
        return templates.TemplateResponse(
            request,
            "editor_characters.html",
            {
                "characters": [
                    (c, character_label(c), character_marks(c))
                    for c in (*definitions.characters, *new)
                ]
            },
        )

    def new_character_page(
        request: Request,
        character_id: str = "",
        problems: Sequence[str] = (),
        status: int = 200,
    ) -> HTMLResponse:
        return templates.TemplateResponse(
            request,
            "editor_character_new.html",
            {"character_id": character_id, "problems": problems},
            status_code=status,
        )

    @app.get("/editor/characters/new", response_class=HTMLResponse)
    def new_character(request: Request) -> HTMLResponse:
        return new_character_page(request)

    @app.post("/editor/characters/new", response_model=None)
    async def create_character(request: Request) -> Response:
        """「自動採番」ならIDを入れた入力欄を返し、「作成」なら新しい人物の下書きを作る。"""
        if not _same_site(request):
            raise HTTPException(403, "外部のサイトからは作成できません")
        fields = parse_qs(
            (await request.body()).decode("utf-8"), keep_blank_values=True
        )
        form = {name: values[0] for name, values in fields.items()}
        character_id = form.get("id", "")
        if form.get("op") == "suggest-id":
            taken = {*definitions.characters, *drafts.character_ids()}
            return new_character_page(request, suggest_id(taken))
        try:
            await run_in_threadpool(
                drafts.create_character, character_id, definitions.characters
            )
        except IdRefused as error:
            return new_character_page(request, character_id, error.reasons, 409)
        except OSError:
            message = (
                "作成できません：下書きを書き込めませんでした。もう一度作成してください"
            )
            return new_character_page(request, character_id, [message], 503)
        url = f"{root_path}/editor/characters/{character_id}"
        return RedirectResponse(url, status_code=303)

    @app.get("/editor/characters/{character_id}", response_class=HTMLResponse)
    def edit_character(request: Request, character_id: str) -> HTMLResponse:
        current = character_or_404(character_id)
        draft = drafts.character(character_id)
        saved = request.query_params.get("saved") == "1"
        if draft is None:
            assert current is not None
            return character_page(request, character_id, character=current, version=0)
        return character_page(
            request,
            character_id,
            character=draft.character,
            version=draft.version,
            saved=saved,
        )

    @app.post("/editor/characters/{character_id}", response_model=None)
    async def post_character(request: Request, character_id: str) -> Response:
        """「下書き保存」ならキャラクターの下書きを保存する。"""
        if not _same_site(request):
            raise HTTPException(403, "外部のサイトからは保存できません")
        current = character_or_404(character_id)
        fields = parse_qs(
            (await request.body()).decode("utf-8"), keep_blank_values=True
        )
        form = {name: values[0] for name, values in fields.items()}
        character = parse_character_form(form)
        try:
            version = int(form.get("version", ""))
        except ValueError:
            raise HTTPException(400, "入力欄の値を読めません") from None
        op = form.get("op", "save")
        if op != "save":
            # ゲームの状態と下書きには触れずに入力欄を返す
            return character_page(
                request,
                character_id,
                character=character,
                version=version,
                preview=op == "preview",
            )
        try:
            draft: CharacterDraft = await run_in_threadpool(
                drafts.save_character, character_id, character, version, current
            )
        except StaleCharacterDraft as error:
            message = "保存できません：別の端末で先に保存されています。最新の下書きを確認してください"
            latest = error.latest
            return character_page(
                request,
                character_id,
                character=character,
                version=latest.version if latest else 0,
                message=message,
                latest=latest,
                status=409,
            )
        except OSError:
            message = (
                "保存できません：下書きを書き込めませんでした。もう一度保存してください"
            )
            return character_page(
                request,
                character_id,
                character=character,
                version=version,
                message=message,
                status=503,
            )
        if "HX-Request" not in request.headers:
            url = f"{root_path}/editor/characters/{character_id}?saved=1"
            return RedirectResponse(url, status_code=303)
        return character_page(
            request,
            character_id,
            character=draft.character,
            version=draft.version,
            saved=True,
        )

    def apply_page(
        request: Request,
        *,
        message: str | None = None,
        reasons: Sequence[str] = (),
        applied: list[str] | None = None,
        status: int = 200,
    ) -> HTMLResponse:
        """反映画面。人物と台詞表の下書きを、未完成の理由とともに並べる。

        新しい人物の台詞表は単独では選ばせず、人物の項目にまとめて並べる。
        """
        found = drafts.drafts([*definitions.dialogues, *drafts.character_ids()])
        characters = []
        for character_id in drafts.character_ids():
            draft = drafts.character(character_id)
            if draft is None:
                continue
            problems = [
                f"キャラクター：{problem}"
                for problem in character_problems(draft.character)
            ]
            tables = []
            if is_new_character(character_id):
                for command, outcome in REQUIRED_TABLES:
                    key = TableKey(character_id, command, outcome)
                    table = found.get(key)
                    if table is None:
                        problems.append(f"{dialogue_label(key)}：下書きがありません")
                        continue
                    tables.append((key, table))
                    problems.extend(
                        f"{dialogue_label(key)}：{problem}"
                        for problem in table_problems(table.table)
                    )
            characters.append(
                (
                    character_id,
                    f"キャラクター：{character_name(character_id)}",
                    draft,
                    problems,
                    tables,
                )
            )
        return templates.TemplateResponse(
            request,
            "editor_apply.html",
            {
                "characters": characters,
                "commands": COMMANDS,
                "outcomes": OUTCOMES,
                "drafts": [
                    (
                        key,
                        dialogue_label(key),
                        draft,
                        table_problems(draft.table),
                    )
                    for key, draft in found.items()
                    if not is_new_character(key.character)
                ],
                "message": message,
                "reasons": reasons,
                "published": [
                    (f"キャラクター：{character_name(c)}", at)
                    for c, at in drafts.applied_characters()
                ]
                + [
                    (table_label(definitions, a.key), a.applied_at)
                    for a in drafts.applied()
                    if find_table(definitions, a.key) is not None
                ],
                "applied": applied,
            },
            status_code=status,
        )

    @app.get("/editor/apply", response_class=HTMLResponse)
    def apply_form(request: Request) -> HTMLResponse:
        return apply_page(request)

    @app.post("/editor/apply", response_class=HTMLResponse)
    async def apply(request: Request) -> HTMLResponse:
        """選んだ人物と台詞表の下書きをファイルに書き、ゲームの定義を読み直す。"""
        if not _same_site(request):
            raise HTTPException(403, "外部のサイトからは反映できません")
        fields = parse_qs(
            (await request.body()).decode("utf-8"), keep_blank_values=True
        )
        try:
            characters = {
                character_id: int(fields[f"character-version-{character_id}"][0])
                for character_id in fields.get("character", [])
            }
            tables = [TableKey(*path.split("/")) for path in fields.get("table", [])]
            # 新しい人物は必要な台詞表と一緒に反映する
            tables.extend(
                TableKey(character_id, command, outcome)
                for character_id in characters
                if is_new_character(character_id)
                for command, outcome in REQUIRED_TABLES
            )
            selected = {key: int(fields[f"version-{key.path}"][0]) for key in tables}
        except KeyError, TypeError, ValueError:
            raise HTTPException(400, "選んだ下書きを読めません") from None
        labels = [f"キャラクター：{character_name(c)}" for c in characters] + [
            dialogue_label(key) for key in selected
        ]
        try:
            before, characters_before = await run_in_threadpool(
                apply_selected, selected, characters
            )
        except ApplyRefused as error:
            return apply_page(
                request, message=str(error), reasons=error.reasons, status=409
            )
        except OSError:
            message = (
                "反映できません：ファイルを書き込めませんでした。"
                "元の定義と下書きはそのままです"
            )
            return apply_page(request, message=message, status=503)
        try:
            await run_in_threadpool(
                drafts.mark_applied,
                selected,
                before,
                datetime.now(),
                characters,
                characters_before,
            )
        except OSError:
            message = "反映済みの記録と下書きの整理に失敗しました。下書きは残っています"
            return apply_page(request, message=message, applied=labels)
        return apply_page(request, applied=labels)

    def apply_selected(
        selected: dict[TableKey, int], characters: dict[str, int]
    ) -> tuple[dict[TableKey, TableText], dict[str, CharacterText | None]]:
        """共有ゲームの状態を確かめてから書き込み、定義を差し替える。反映前の内容を返す。

        確認から差し替えまでの間に別端末でセッションが始まらないよう、開始と排他にする。
        新しい人物と、その台詞表の反映前は記録しない（人物は None）。
        """
        nonlocal definitions
        with game_lock:
            game = shared.get("game")
            if game is not None and game.session is not None:
                raise ApplyRefused("セッション中は反映できません")
            new = apply_drafts(content_dir, definitions, drafts, selected, characters)
            before = {
                key: table_text(table)
                for key in selected
                if (table := find_table(definitions, key)) is not None
            }
            characters_before = {
                c: character_text(d) if (d := definitions.characters.get(c)) else None
                for c in characters
            }
            definitions = new
            if game is not None:
                game.definitions = definitions
            return before, characters_before

    @app.get("/title", response_class=HTMLResponse)
    def title(request: Request) -> HTMLResponse:
        return title_page(request)

    @app.post("/new")
    def start() -> RedirectResponse:
        game = new_game(definitions, save_dir, choose_line=choose_line)
        game.autosave()
        shared["game"] = game
        return RedirectResponse(root_path + "/", status_code=303)

    @app.post("/load/{slot}")
    def load(slot: str) -> RedirectResponse:
        try:
            game = load_game(
                save_dir,
                _parse_slot(slot),
                definitions=definitions,
                choose_line=choose_line,
            )
        except ValueError as error:
            raise HTTPException(404, str(error)) from None
        game.autosave()
        shared["game"] = game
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
