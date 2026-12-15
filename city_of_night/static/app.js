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
