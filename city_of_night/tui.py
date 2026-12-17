from collections.abc import Mapping
from pathlib import Path
from typing import ClassVar

from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal
from textual.screen import ModalScreen, Screen
from textual.widgets import Button, Footer, Label, Log

from . import Character, Session, start_session
from .command_data import CommandDefinition
from .formatting import by_part, detail_lines, number, result_lines, signed


class ConfirmOverwrite(ModalScreen[bool]):
    def compose(self) -> ComposeResult:
        yield Label("セッション終了時に保存データを上書きします。")
        yield Button("取消", id="cancel")
        yield Button("はじめから", id="confirm")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.dismiss(event.button.id == "confirm")


class ConfirmDiscard(ModalScreen[bool]):
    BINDINGS: ClassVar[list[BindingType]] = [("escape", "cancel", "取消")]

    def compose(self) -> ComposeResult:
        yield Label("未確定のセッション成果を破棄しますか？")
        yield Button("取消", id="cancel")
        yield Button("破棄する", id="confirm")

    def action_cancel(self) -> None:
        self.dismiss(False)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.dismiss(event.button.id == "confirm")


class SessionDetails(ModalScreen[None]):
    BINDINGS: ClassVar[list[BindingType]] = [("escape", "back", "戻る")]

    def __init__(self, session: Session):
        super().__init__()
        self.session = session

    def compose(self) -> ComposeResult:
        character = self.session.character
        results = self.session.results
        yield Label(f"【{character.name}の詳細】")
        yield Label(f"アビリティ  {by_part(character.ability_levels, 'Lv.')}")
        yield Label(f"経験  {by_part(character.experience)}")
        yield Label(f"累積快感  {by_part(self.session.pleasure, places=4)}")
        yield Label(f"獲得経験  {by_part(results.gained_experience)}")
        yield Label(f"好感度増減量 {signed(results.affection_change)}")
        yield Button("Esc 戻る", id="back", action="screen.back")

    def action_back(self) -> None:
        self.dismiss()


class SessionResult(Screen):
    def __init__(
        self,
        before: Character,
        after: Character,
        commands: Mapping[str, CommandDefinition],
    ):
        super().__init__()
        self.before = before
        self.after = after
        self.commands = commands

    def compose(self) -> ComposeResult:
        for line in result_lines(self.before, self.after, self.commands):
            yield Label(line)
        yield Button("次のセッション", id="next")
        yield Button("タイトル", id="title")
        yield Button("ゲーム終了", id="quit")


class SessionMenu(ModalScreen[Character]):
    BINDINGS: ClassVar[list[BindingType]] = [("escape", "back", "戻る")]

    def __init__(self, session: Session):
        super().__init__()
        self.session = session

    def compose(self) -> ComposeResult:
        yield Label("", id="save-error")
        yield Button("戻る", id="back", action="screen.back")
        yield Button("詳細", id="details", action="screen.details")
        yield Button(
            "セッション終了",
            id="finish",
            action="screen.finish",
            disabled=not self.session.history,
        )
        yield Button("タイトル", id="title")
        yield Button("ゲーム終了", id="quit")

    def action_back(self) -> None:
        self.dismiss()

    def action_finish(self) -> None:
        try:
            after = self.session.finish()
        except OSError:
            self.query_one("#save-error", Label).update(
                "保存に失敗しました。保存先を確認して再試行してください。"
            )
            return
        self.dismiss(after)

    def action_details(self) -> None:
        self.app.push_screen(SessionDetails(self.session))


class SessionScreen(Screen):
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "menu"),
        Binding("d,D", "toggle_debug"),
        Binding("s,S", "details"),
        Binding("pageup", "previous_page", priority=True),
        Binding("pagedown", "next_page", priority=True),
        Binding("end", "latest", priority=True),
        Binding("up", "move(-1)", priority=True),
        Binding("down", "move(1)", priority=True),
        Binding("enter", "play", priority=True),
        Binding("left,shift+tab", "tab(-1)", priority=True),
        Binding("right,tab", "tab(1)", priority=True),
        *(Binding(str(i + 1), f"play({i})", priority=True) for i in range(9)),
    ]
    AUTO_FOCUS = None
    tabs = ("基本", "装着", "環境", "その他")

    @property
    def commands(self) -> tuple[str, ...]:
        if self.tab_index == 0:
            return self.session.commands
        if self.tab_index == 3:
            return ()
        endings = ("装着", "解除") if self.tab_index == 1 else ("オン", "オフ")
        return tuple(name for name in self.session.switches if name.endswith(endings))

    def action_toggle_debug(self) -> None:
        self.debug_enabled = not self.debug_enabled
        state = "オン" if self.debug_enabled else "オフ"
        self.query_one("#debug", Button).label = f"D デバッグ {state}"

    def action_details(self) -> None:
        self.app.push_screen(SessionDetails(self.session))

    def action_menu(self) -> None:
        def show_result(after: Character | None) -> None:
            if after is not None:
                self.app.switch_screen(
                    SessionResult(
                        self.session.character,
                        after,
                        self.session.command_definitions,
                    )
                )

        self.app.push_screen(SessionMenu(self.session), show_result)

    def action_tab(self, step: int) -> None:
        self.tab_index = (self.tab_index + step) % len(self.tabs)
        self.selected = 0
        for i, button in enumerate(self.query("#tabs Button").results(Button)):
            button.variant = "primary" if i == self.tab_index else "default"
        self.update_choices()

    def update_choices(self) -> None:
        commands = self.commands
        self.query_one("#empty").display = not commands
        for i, button in enumerate(self.query("#actions Button").results(Button)):
            button.display = i < len(commands)
            if button.display:
                button.label = f"{i + 1} {commands[i]}"
                button.variant = "success" if i == self.selected else "default"
        self.set_focus(None)

    def action_previous_page(self) -> None:
        self.query_one(Log).scroll_page_up(animate=False)

    def action_next_page(self) -> None:
        self.query_one(Log).scroll_page_down(animate=False)

    def action_latest(self) -> None:
        self.query_one(Log).scroll_end(animate=False)

    def action_move(self, step: int) -> None:
        if self.commands:
            self.selected = (self.selected + step) % len(self.commands)
            self.update_choices()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        kind, index = str(event.button.id).split("-")
        if kind == "tab":
            self.action_tab(int(index) - self.tab_index)
        else:
            self.action_play(int(index))

    def action_play(self, index: int | None = None) -> None:
        if index is None:
            index = self.selected
        if index >= len(self.commands):
            return
        self.selected = index
        session = self.session
        mood = session.mood
        lubrication = session.lubrication
        items_before = session.equipped
        environment_before = session.environment.copy()
        response = session.play_turn(self.commands[index])
        turn = f"{len(session.history)}ターン目"
        log = self.query_one(Log)
        for auto in response.automatic:
            delta = auto.mood_after - mood
            log.write_lines(
                [
                    f"{turn}  【自動】{auto.name}",
                    auto.line,
                    f"ムード {signed(delta)}" if delta else "変化なし",
                ]
            )
            mood = auto.mood_after
            if self.debug_enabled:
                log.write_line(f"ムード {number(mood)}")
        outcome = "成功" if response.action.success else "失敗"
        changes = []
        if session.mood != mood:
            changes.append(f"ムード {signed(session.mood - mood)}")
        if response.details.affection:
            changes.append(f"好感度 {signed(response.details.affection)}")
        if session.lubrication != lubrication:
            changes.append(f"潤滑 {signed(session.lubrication - lubrication, 4)}")
        items = "・".join(session.equipped) or "なし"
        environment = "・".join(sorted(session.environment)) or "なし"
        if items_before != session.equipped:
            changes.append(f"装着 {items}")
        if environment_before != session.environment:
            changes.append(f"環境 {environment}")
        log.write_lines(
            [
                f"{turn}  {response.action.name} {outcome}",
                response.line,
                "  ".join(changes) or "変化なし",
            ]
        )
        for part, pleasure in response.details.pleasure.items():
            if pleasure:
                log.write_line(
                    f"{part}快感 {signed(pleasure, 4)}  {part}経験 {signed(pleasure * 100)}"
                )
        if self.debug_enabled:
            log.write_lines(detail_lines(response.details))
        self.query_one("#status", Label).update(self.status_text())
        self.query_one("#active", Label).update(f"装着 {items}    環境 {environment}")
        self.update_choices()

    def status_text(self) -> str:
        session = self.session
        return f"{len(session.history) + 1}ターン目  ムード {number(session.mood)}  潤滑 {number(session.lubrication, 4)}"

    def __init__(self, session: Session):
        super().__init__()
        self.session = session
        self.debug_enabled = False
        self.tab_index = 0
        self.selected = 0

    def compose(self) -> ComposeResult:
        character = self.session.character
        yield Label(f"{character.name}  好感度 {number(character.affection)}")
        yield Label(self.status_text(), id="status")
        yield Label("装着 なし    環境 なし", id="active")
        with Horizontal(id="tabs"):
            for index, title in enumerate(self.tabs):
                yield Button(
                    title,
                    id=f"tab-{index}",
                    variant="primary" if index == 0 else "default",
                )
        with Horizontal(id="actions"):
            for index, name in enumerate(self.session.commands):
                yield Button(
                    f"{index + 1} {name}",
                    id=f"action-{index}",
                    variant="success" if index == 0 else "default",
                )
            empty = Label("該当コマンドなし", id="empty")
            empty.display = False
            yield empty
        yield Log()
        with Horizontal():
            yield Button("S 詳細", id="details", action="screen.details")
            debug = Button("D デバッグ オフ", id="debug", action="screen.toggle_debug")
            debug.active_effect_duration = 0
            yield debug
            yield Button("Esc メニュー", id="menu", action="screen.menu")
        yield Label("← → / Tab / Shift+Tab タブ   ↑ ↓ 選択   Enter 決定   1〜9 実行")
        yield Label("PageUp / PageDown 履歴   End 最新   クリック 選択・実行   Q 終了")


class CityOfNight(App[None]):
    BINDINGS: ClassVar[list[BindingType]] = [("q,Q", "quit", "終了")]
    CSS = """
    Screen { align: center middle; }
    SessionScreen { align: left top; padding: 1 0; }
    SessionScreen > * { margin: 0 2; }
    SessionScreen Horizontal { height: 3; }
    SessionScreen Button { width: 1fr; min-width: 0; }
    Label { text-style: bold; color: $accent; }
    """

    def __init__(self, save_path: Path, content_dir: Path) -> None:
        super().__init__()
        self.save_path = save_path
        self.content_dir = content_dir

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
            self.push_screen(
                SessionScreen(start_session(self.content_dir, self.save_path))
            )
        elif event.button.id == "next":
            self.switch_screen(
                SessionScreen(start_session(self.content_dir, self.save_path))
            )
        elif event.button.id in ("title", "quit"):
            self.leave(event.button.id == "title")

    async def action_quit(self) -> None:
        self.leave(False)

    def leave(self, to_title: bool) -> None:
        if isinstance(self.screen, ConfirmDiscard):
            return

        def complete(confirmed: bool | None) -> None:
            if not confirmed:
                return
            if to_title:
                while len(self.screen_stack) > 1:
                    self.pop_screen()
                resume = self.screen.query_one("#resume", Button)
                resume.disabled = not self.save_path.is_file()
                if not resume.disabled:
                    resume.focus()
            else:
                self.exit()

        if any(
            isinstance(screen, SessionScreen) and screen.session.history
            for screen in self.screen_stack
        ):
            self.push_screen(ConfirmDiscard(), complete)
        else:
            complete(True)

    def _start_new(self, confirmed: bool | None) -> None:
        if confirmed:
            self.push_screen(
                SessionScreen(
                    start_session(self.content_dir, self.save_path, new_game=True)
                )
            )
