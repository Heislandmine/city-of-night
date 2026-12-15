import mimetypes
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

_PACKAGE = Path(__file__).parent


def create_app() -> FastAPI:
    # Windowsのレジストリに左右されず、RFC 9239の種類で配信する
    mimetypes.add_type("text/javascript", ".js")
    app = FastAPI()
    app.mount("/static", StaticFiles(directory=_PACKAGE / "static"), name="static")
    templates = Jinja2Templates(directory=_PACKAGE / "templates")

    @app.get("/", response_class=HTMLResponse)
    def title(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(request, "title.html")

    return app
