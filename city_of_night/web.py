import mimetypes
import random
from collections.abc import Callable, Sequence
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool
from starlette.types import ASGIApp, Receive, Scope, Send

from .commands import FINISH, command_menu, find_item
from .editor import (
    SELECT_FILTERS,
    VALUE_FILTERS,
    VALUE_LABELS,
    Draft,
    DraftStore,
    Line,
    LineKey,
    StaleDraft,
    filter_choices,
    find_line,
    find_lines,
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
    templates.env.globals["root"] = root_path
    # 全端末で共有する進行中のゲーム
    shared: dict[str, Game] = {}
    # 進行中のセッションの行動ログ。全端末で共有し、セッションの開始時に空にする
    log: list[LogTurn] = []
    # 転送先の / で1回だけ表示する結果画面（テンプレート名と値）。サーバーに残さない
    pending: list[tuple[str, dict[str, object]]] = []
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

    def line_or_404(key: LineKey) -> Line:
        line = find_line(definitions, key)
        if line is None:
            raise HTTPException(404, "台詞がありません")
        return line

    def line_page(
        request: Request,
        line: Line,
        *,
        text: str,
        version: int,
        message: str | None = None,
        saved: bool = False,
        latest: Draft | None = None,
        draft_original: str | None = None,
        status: int = 200,
    ) -> HTMLResponse:
        """台詞の編集画面。HTMXの送信には入力欄の部分だけを返す。"""
        name = (
            "editor_form.html"
            if "HX-Request" in request.headers
            else "editor_line.html"
        )
        return templates.TemplateResponse(
            request,
            name,
            {
                "line": line,
                "text": text,
                "version": version,
                "message": message,
                "saved": saved,
                "latest": latest,
                "draft_original": draft_original,
            },
            status_code=status,
        )

    @app.get(
        "/editor/dialogue/{character}/{command}/{outcome}/{rule}/{candidate}",
        response_class=HTMLResponse,
    )
    def edit_line(
        request: Request,
        character: str,
        command: str,
        outcome: str,
        rule: str,
        candidate: str,
    ) -> HTMLResponse:
        line = line_or_404(LineKey(character, command, outcome, rule, candidate))
        draft = drafts.get(line.key)
        saved = request.query_params.get("saved") == "1"
        return line_page(
            request,
            line,
            text=draft.text if draft else line.text,
            version=draft.version if draft else 0,
            saved=saved and draft is not None,
            draft_original=draft.original if draft else None,
        )

    @app.post(
        "/editor/dialogue/{character}/{command}/{outcome}/{rule}/{candidate}",
        response_model=None,
    )
    async def save_line(
        request: Request,
        character: str,
        command: str,
        outcome: str,
        rule: str,
        candidate: str,
    ) -> Response:
        if not _same_site(request):
            raise HTTPException(403, "外部のサイトからは保存できません")
        line = line_or_404(LineKey(character, command, outcome, rule, candidate))
        form = parse_qs((await request.body()).decode("utf-8"), keep_blank_values=True)
        text = form.get("text", [""])[0]
        try:
            version = int(form.get("version", [""])[0])
        except ValueError:
            raise HTTPException(400, "版番号がありません") from None
        try:
            draft = await run_in_threadpool(
                drafts.save, line.key, text, version, line.text
            )
        except StaleDraft as error:
            message = "保存できません：別の端末で先に保存されています。最新の下書きを確認してください"
            latest = error.latest
            return line_page(
                request,
                line,
                text=text,
                version=latest.version if latest else 0,
                message=message,
                latest=latest,
                status=409,
            )
        except OSError:
            message = (
                "保存できません：下書きを書き込めませんでした。もう一度保存してください"
            )
            return line_page(
                request, line, text=text, version=version, message=message, status=503
            )
        if "HX-Request" not in request.headers:
            url = f"{root_path}/editor/dialogue/{line.key.path}?saved=1"
            return RedirectResponse(url, status_code=303)
        return line_page(
            request,
            line,
            text=draft.text,
            version=draft.version,
            saved=True,
        )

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
