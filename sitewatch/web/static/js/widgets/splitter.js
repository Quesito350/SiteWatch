// A drag handle (1.0.0): between two panels ("vertical": drag left / right) or above the Overview's map
// ("horizontal": drag up / down). Mouse, touch and pen through pointer events; the keyboard with the arrow keys
// (a few percent a press). onMove(dx or dy in px since the drag began) while dragging, onDone() when it ends.

import { h } from "../dom.js";

export function splitter({ orientation, label, onStart, onMove, onDone, onKey }) {
  const vertical = orientation === "vertical";
  const el = h("div", { class: `splitter ${vertical ? "split-v" : "split-h"}`, role: "separator", tabindex: "0",
    "aria-orientation": vertical ? "vertical" : "horizontal", "aria-label": label, title: `${label} - drag, or use the arrow keys` });
  let start = null;
  el.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    e.preventDefault();
    start = vertical ? e.clientX : e.clientY;
    try { el.setPointerCapture(e.pointerId); } catch { /* the move events still arrive while over the handle */ }
    el.classList.add("dragging");
    document.body.classList.add(vertical ? "resizing-x" : "resizing-y");
    onStart?.();
  });
  el.addEventListener("pointermove", (e) => {
    if (start == null) return;
    onMove((vertical ? e.clientX : e.clientY) - start);
  });
  const end = (e) => {
    if (start == null) return;
    start = null;
    try { el.releasePointerCapture(e.pointerId); } catch { /* already released */ }
    el.classList.remove("dragging");
    document.body.classList.remove("resizing-x", "resizing-y");
    onDone?.();
  };
  el.addEventListener("pointerup", end);
  el.addEventListener("pointercancel", end);
  el.addEventListener("keydown", (e) => {
    const back = vertical ? "ArrowLeft" : "ArrowUp", fwd = vertical ? "ArrowRight" : "ArrowDown";
    if (e.key !== back && e.key !== fwd) return;
    e.preventDefault();
    onKey(e.key === fwd ? 1 : -1);
  });
  return el;
}
