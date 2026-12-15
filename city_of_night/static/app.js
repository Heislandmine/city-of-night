"use strict";

// 通信を待たない画面内の操作と演出をここに置く。

// data-confirm を持つフォームは、承認したときだけ送信する。
// HTMXより先に判定するため、捕捉段階で受け取る。
document.addEventListener(
  "submit",
  (event) => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement)) return;
    const message = form.dataset.confirm;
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
  if (event.ctrlKey || event.altKey || event.metaKey || event.isComposing) return;
  const key = event.key;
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
let focusedNumber = null;
document.addEventListener("htmx:beforeRequest", () => {
  digits = "";
  showNumber();
  focusedNumber = document.activeElement?.dataset?.number ?? null;
});
document.addEventListener("htmx:afterSwap", () => {
  showNumber();
  const button = commandButtons().find((b) => b.dataset.number === focusedNumber);
  button?.focus();
});
