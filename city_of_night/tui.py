from typing import ClassVar

from textual.app import App, ComposeResult
from textual.binding import BindingType
from textual.widgets import Footer, Label

from . import Session


class CityOfNight(App[None]):
    BINDINGS: ClassVar[list[BindingType]] = [("q", "quit", "終了")]
    CSS = """
    Screen { align: center middle; }
    Label { text-style: bold; color: $accent; }
    """

    def __init__(self, session: Session) -> None:
        super().__init__()
        self.session = session

    def compose(self) -> ComposeResult:
        yield Label("City of Night")
        yield Footer()
