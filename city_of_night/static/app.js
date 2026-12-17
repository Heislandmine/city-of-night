"use strict";

// 通信を待たない画面内の操作と演出をここに置く。

// data-confirm を持つフォームやボタンは、承認したときだけ送信する。押したボタンの
// 確認文を優先する。HTMXより先に判定するため、捕捉段階で受け取る。
document.addEventListener(
  "submit",
  (event) => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement)) return;
    const message =
      event.submitter?.dataset.confirm ?? form.dataset.confirm;
    if (message && !window.confirm(message)) {
      event.preventDefault();
      event.stopImmediatePropagation();
    }
  },
  true,
);

// 実行不可（409）と保存失敗（503）の応答も画面に反映し、理由を表示する。
window.htmx.config.responseHandling = [
  { code: "204", swap: false },
  { code: "[23]..", swap: true },
  { code: "409|503", swap: true },
  { code: "[45]..", swap: false, error: true },
];

// HTMXは差し替えた要素の送信処理を整定（既定20ミリ秒後）で登録する。それまでに
// 番号を確定すると通常の送信になり、再読み込みで同じコマンドを再送してしまうため、
// 差し替えと同時に登録する。
window.htmx.config.defaultSettleDelay = 0;

// セッション画面のコマンド選択。数字キーで番号を入力し、Enterで確定する。
let digits = "";

function commandButtons() {
  return [...document.querySelectorAll("#commands button[data-number]")];
}

function showNumber() {
  const box = document.getElementById("number-input");
  if (!box) return;
  box.hidden = digits === "";
  box.querySelector("output").textContent = digits;
  for (const button of commandButtons()) {
    button.classList.toggle("match", digits !== "" && button.dataset.number === digits);
  }
}

function moveSelection(step) {
  const buttons = commandButtons();
  if (buttons.length === 0) return;
  const index = buttons.indexOf(document.activeElement);
  const next =
    index < 0 ? (step > 0 ? 0 : buttons.length - 1) : (index + step + buttons.length) % buttons.length;
  buttons[next].focus();
}

document.addEventListener("keydown", (event) => {
  if (!document.getElementById("commands")) return;
  // 設定欄の入力はコマンド選択に使わない
  if (event.target.closest?.("#settings")) return;
  if (event.ctrlKey || event.altKey || event.metaKey || event.isComposing) return;
  const key = event.key;
  if (playback) {
    // 送りの間はコマンドを選ばせず、送りとスキップだけを受け付ける
    if (key === "Enter" || key === " ") advance();
    else if (key === "Escape") skipRest();
    else return;
    event.preventDefault();
    return;
  }
  if (/^[0-9]$/.test(key)) {
    digits += key;
  } else if (key === "Backspace" && digits) {
    digits = digits.slice(0, -1);
  } else if (key === "Escape" && digits) {
    digits = "";
  } else if (key === "Enter" && digits) {
    // 一致する番号がなければ入力を残し、訂正できるようにする
    const match = commandButtons().find((button) => button.dataset.number === digits);
    if (match) {
      digits = "";
      showNumber();
      match.click();
    }
  } else if (key === "ArrowDown" || key === "ArrowRight") {
    moveSelection(1);
  } else if (key === "ArrowUp" || key === "ArrowLeft") {
    moveSelection(-1);
  } else {
    // 入力が空のEnterは、矢印で選んだボタンの既定の動作で実行する
    return;
  }
  event.preventDefault();
  showNumber();
});

// 送信した入力は消し、差し替え後の画面で入力中の番号とキーボードの選択を引き継ぐ。
// HTMXの準備前の通常の送信はサーバーが拠点へ転送するため、読み込み直した画面では送りを再生しない。
let focusedNumber = null;
document.addEventListener("htmx:beforeRequest", () => {
  digits = "";
  showNumber();
  focusedNumber = document.activeElement?.dataset?.number ?? null;
});
document.addEventListener("htmx:afterSwap", () => {
  showNumber();
  startPlayback();
  if (!playback) restoreFocus();
});

function restoreFocus() {
  const button = commandButtons().find((b) => b.dataset.number === focusedNumber);
  button?.focus();
}

// 口上の送り。そのターンの口上を発生順に1件ずつ表示し、ログも送った分だけ見せる。
// 送りとスキップは画面内だけで行い、サーバーには送信しない。
// 実行直後の画面（data-play）は、サーバーが最初の口上だけを見せコマンドを止めた状態で返す。
let playback = null;

function dialogueParts() {
  const dialogue = document.getElementById("dialogue");
  if (!dialogue) return null;
  const lines = [...dialogue.querySelectorAll(".line")];
  const entries = [
    ...document.querySelectorAll(`#log .turn[data-turn="${dialogue.dataset.turn}"] .entry`),
  ];
  return { lines, entries, controls: document.getElementById("dialogue-controls") };
}

function setCommandsEnabled(enabled) {
  for (const button of commandButtons()) button.disabled = !enabled;
}

function scrollLog() {
  const list = document.querySelector("#log ol");
  if (list) list.scrollTop = list.scrollHeight;
}

function reveal(parts, index) {
  parts.lines.forEach((line, i) => {
    line.hidden = i !== index;
  });
  parts.entries.forEach((entry, i) => {
    entry.hidden = i > index;
  });
  scrollLog();
}

function startPlayback() {
  stopTyping();
  playback = null;
  const parts = dialogueParts();
  if (!parts || !document.getElementById("dialogue").hasAttribute("data-play")) return;
  playback = { ...parts, index: 0, timer: null };
  if (parts.lines.length > 1 || setting("mode") === "typewriter") {
    setCommandsEnabled(false);
    playback.controls.hidden = false;
    document.getElementById("dialogue").focus();
  }
  showLine(0);
}

// 口上を表示する。タイプライター表示では設定の速度で1文字ずつ出す。
function showLine(index) {
  playback.index = index;
  reveal(playback, index);
  const line = playback.lines[index];
  line.dataset.text ??= line.textContent;
  if (setting("mode") !== "typewriter") {
    completeLine();
    return;
  }
  const text = line.dataset.text;
  let shown = 0;
  line.textContent = "";
  playback.timer = setInterval(() => {
    shown += 1;
    line.textContent = text.slice(0, shown);
    if (shown >= text.length) completeLine();
  }, 1000 / CHARS_PER_SECOND[setting("speed")]);
}

function stopTyping() {
  if (!playback?.timer) return;
  clearInterval(playback.timer);
  playback.timer = null;
  const line = playback.lines[playback.index];
  line.textContent = line.dataset.text;
}

// 表示中の口上を全文にする。最後の口上ならコマンドを選べるようにする。
function completeLine() {
  stopTyping();
  if (playback.index === playback.lines.length - 1) finishPlayback();
}

// 表示途中なら全文を出し、全文を表示済みなら次の口上へ進む。
function advance() {
  if (!playback) return;
  if (playback.timer) completeLine();
  else showLine(playback.index + 1);
}

function skipRest() {
  if (!playback) return;
  stopTyping();
  playback.index = playback.lines.length - 1;
  reveal(playback, playback.index);
  finishPlayback();
}

function finishPlayback() {
  const { controls } = playback;
  playback = null;
  controls.hidden = true;
  setCommandsEnabled(true);
  restoreFocus();
}

document.addEventListener("click", (event) => {
  if (!playback) return;
  if (event.target.closest("#dialogue-skip")) skipRest();
  else if (event.target.closest("#dialogue")) advance();
});

// ブラウザごとの表示設定。ローカルストレージに保存し、端末間では同期しない。
const SETTINGS = {
  fontSize: { key: "city-of-night.font-size", fallback: "medium" },
  mode: { key: "city-of-night.dialogue-mode", fallback: "instant" },
  speed: { key: "city-of-night.dialogue-speed", fallback: "normal" },
  debug: { key: "city-of-night.debug", fallback: "off" },
  details: { key: "city-of-night.details", fallback: "closed" },
};
const CHARS_PER_SECOND = { slow: 15, normal: 30, fast: 60 };

function setting(name) {
  const { key, fallback } = SETTINGS[name];
  try {
    return localStorage.getItem(key) ?? fallback;
  } catch {
    return fallback;
  }
}

function storeSetting(name, value) {
  try {
    localStorage.setItem(SETTINGS[name].key, value);
  } catch {
    // 保存できない環境では、この画面の間だけ反映する
  }
}

function applySettings() {
  document.documentElement.dataset.debug = setting("debug");
  document.documentElement.dataset.fontSize = setting("fontSize");
  const fontSize = document.getElementById("setting-font-size");
  if (fontSize) fontSize.value = setting("fontSize");
  const details = document.getElementById("details");
  if (details) details.open = setting("details") === "open";
  const mode = document.getElementById("setting-mode");
  if (mode) mode.value = setting("mode");
  const speed = document.getElementById("setting-speed");
  if (speed) speed.value = setting("speed");
  const debug = document.getElementById("setting-debug");
  if (debug) debug.checked = setting("debug") === "on";
  scrollLog();
}

document.addEventListener("change", (event) => {
  const target = event.target;
  if (target.id === "setting-font-size") storeSetting("fontSize", target.value);
  else if (target.id === "setting-mode") storeSetting("mode", target.value);
  else if (target.id === "setting-speed") storeSetting("speed", target.value);
  else if (target.id === "setting-debug") storeSetting("debug", target.checked ? "on" : "off");
  else return;
  applySettings();
});
// 詳細欄の開閉も設定として残す。toggle イベントは開閉の後に遅れて届き、
// 直後の再読み込みで失われるため、見出しを押した時点で開閉後の状態を保存する
document.addEventListener("click", (event) => {
  const summary = event.target.closest?.("#details > summary");
  if (summary) storeSetting("details", summary.parentElement.open ? "closed" : "open");
});
document.addEventListener("htmx:afterSwap", applySettings);

applySettings();

// 台詞表の編集。通信できない場合や予期しない応答では、入力を残したまま
// 送れなかったことを示す。成功の表示はサーバーの応答で差し替えたときだけ出る。
function isTableEditor(target) {
  return target instanceof HTMLFormElement && target.id === "table-editor";
}

function showSendError(form, reason) {
  const box = form.querySelector(".client-error");
  if (!box) return;
  for (const message of form.querySelectorAll(".message:not(.client-error)")) message.remove();
  const saving = (form.dataset.op ?? "save") === "save";
  box.textContent = saving
    ? `保存できません：${reason}。入力は残っています。もう一度保存してください`
    : `操作できません：${reason}。入力は残っています。もう一度押してください`;
  box.hidden = false;
}

// どのボタンで送ったかを覚え、失敗の表示を保存とそれ以外の操作で分ける
document.addEventListener("click", (event) => {
  const button = event.target.closest?.("#table-editor button[name=op]");
  if (button) button.form.dataset.op = button.value;
});

document.addEventListener("htmx:beforeRequest", (event) => {
  if (!isTableEditor(event.target)) return;
  const box = event.target.querySelector(".client-error");
  if (box) box.hidden = true;
});

document.addEventListener("htmx:sendError", (event) => {
  if (!isTableEditor(event.target)) return;
  showSendError(event.target, "通信できませんでした。接続を確かめてください");
});

document.addEventListener("htmx:responseError", (event) => {
  if (!isTableEditor(event.target)) return;
  const status = event.detail.xhr.status;
  const reason = status === 403 ? "この画面以外からは送れません" : `サーバーが応答できませんでした（${status}）`;
  showSendError(event.target, reason);
});

// プレビューは入力欄の上に出るため、押した位置から見える所へ移して読み上げる
document.addEventListener("htmx:afterSwap", () => {
  const preview = document.querySelector("#table-editor .preview");
  if (!preview) return;
  preview.scrollIntoView({ block: "start" });
  preview.focus({ preventScroll: true });
});
