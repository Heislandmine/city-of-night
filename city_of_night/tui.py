from pathlib import Path
from typing import ClassVar

from textual.app import App, ComposeResult
from textual.binding import BindingType
from textual.screen import ModalScreen, Screen
from textual.widgets import Button, Footer, Label

from . import Session, start_session


class ConfirmOverwrite(ModalScreen[bool]):
    def compose(self) -> ComposeResult:
        yield Label("セッション終了時に保存データを上書きします。")
        yield Button("取消", id="cancel")
        yield Button("はじめから", id="confirm")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.dismiss(event.button.id == "confirm")


class SessionScreen(Screen):
    def __init__(self, session: Session):
        super().__init__()
        self.session = session

    def compose(self) -> ComposeResult:
        character = self.session.character
        yield Label("セッション画面（仮）")
        yield Label(f"{character.name}  好感度 {character.affection:g}")
        yield Footer()


class CityOfNight(App[None]):
    BINDINGS: ClassVar[list[BindingType]] = [("q", "quit", "終了")]
    CSS = """
    Screen { align: center middle; }
    Label { text-style: bold; color: $accent; }
    """

    def __init__(self, save_path: Path) -> None:
        super().__init__()
        self.save_path = save_path

    def compose(self) -> ComposeResult:
        yield Label("City of Night")
        yield Button("続きから", id="resume", disabled=not self.save_path.is_file())
        yield Button("はじめから", id="new")
        yield Button("ゲーム終了", id="quit")
        yield Footer()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "new":
            if self.save_path.exists():
                self.push_screen(ConfirmOverwrite(), self._start_new)
            else:
                self._start_new(True)
        elif event.button.id == "resume":
            self.push_screen(SessionScreen(start_session(self.save_path)))
        elif event.button.id == "quit":
            self.exit()

    def _start_new(self, confirmed: bool | None) -> None:
        if confirmed:
            self.push_screen(
                SessionScreen(start_session(self.save_path, new_game=True))
            )
