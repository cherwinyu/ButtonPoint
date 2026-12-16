"use strict";

const fieldLabEvents = new Set(["focus", "blur", "beforeinput", "input", "compositionstart", "compositionupdate", "compositionend"]);
const fieldLabInputTypes = new Set([
  "insertText", "insertReplacementText", "insertCompositionText", "insertFromComposition", "insertFromPaste",
  "insertFromDrop", "insertLineBreak", "insertParagraph", "deleteCompositionText", "deleteByComposition",
  "deleteContentBackward", "deleteContentForward", "deleteByCut", "historyUndo", "historyRedo",
]);
const fieldLabScenarios = new Set(["commit", "cancel", "wrong-target", "manual-edit"]);
const fieldLabEditors = ["A", "B"];
const fieldLabLimit = 2048;

function editorSnapshot(editor) {
  return { length: editor.textLength, selectionStart: editor.selectionStart, selectionEnd: editor.selectionEnd };
}

function createFieldLabRecording(scenario, editors, now) {
  if (!fieldLabScenarios.has(scenario)) throw new RangeError("Unknown field lab scenario");
  const startedAt = now();
  const initial = Object.fromEntries(fieldLabEditors.map(id => [id, editorSnapshot(editors[id])]));
  const previous = { ...initial };
  const events = [];
  let state = "recording";

  return {
    record(id, event) {
      if (state !== "recording" || !fieldLabEditors.includes(id) || !fieldLabEvents.has(event.type)) return;
      const sample = editorSnapshot(editors[id]);
      const prior = previous[id];
      const isInput = event.type === "input" || event.type === "beforeinput";
      events.push({
        ordinal: events.length + 1,
        elapsedMs: now() - startedAt,
        editor: id,
        type: event.type,
        trusted: event.isTrusted === true,
        composing: isInput ? event.isComposing === true : null,
        inputType: isInput && event.inputType ? (fieldLabInputTypes.has(event.inputType) ? event.inputType : "other") : null,
        ...sample,
        lengthDelta: sample.length - prior.length,
        selectionStartDelta: sample.selectionStart - prior.selectionStart,
        selectionEndDelta: sample.selectionEnd - prior.selectionEnd,
      });
      previous[id] = sample;
      if (events.length === fieldLabLimit) state = "limit-reached";
    },
    stop() {
      if (state === "recording") state = "stopped";
    },
    get state() { return state; },
    get count() { return events.length; },
    serialize() {
      return JSON.stringify({
        schema: "buttonpoint-wetype-field-lab-v1",
        evidence: "browser-observation-only",
        clock: "performance.now-relative-ms",
        scenario,
        state,
        initial,
        events,
      }, null, 2);
    },
  };
}

function initializeFieldLab(document, browser) {
  const get = id => document.getElementById(id);
  const editors = { A: get("editor-a"), B: get("editor-b") };
  const scenario = get("scenario");
  const start = get("start");
  const stop = get("stop");
  const download = get("download");
  const reset = get("reset");
  const status = get("status");
  let recording = null;

  function refresh() {
    const active = recording?.state === "recording";
    start.disabled = scenario.disabled = recording !== null;
    stop.disabled = !active;
    reset.disabled = download.disabled = !recording || active;
    if (!recording) status.textContent = "尚未开始采集。";
    else if (active) status.textContent = "采集中。";
    else if (recording.state === "limit-reached") status.textContent = `已到 ${recording.count} 条上限，自动停止。此次采集不完整。`;
    else status.textContent = `已停止，记录 ${recording.count} 条事件。`;
  }

  start.addEventListener("click", () => {
    if (fieldLabEditors.some(id => editors[id].textLength !== 0)) {
      status.textContent = "请先清空两个测试编辑框。";
      return;
    }
    recording = createFieldLabRecording(scenario.value, editors, () => browser.performance.now());
    refresh();
    editors.A.focus();
  });
  stop.addEventListener("click", () => { recording?.stop(); refresh(); });
  reset.addEventListener("click", () => {
    recording = null;
    fieldLabEditors.forEach(id => { editors[id].value = ""; });
    refresh();
  });
  download.addEventListener("click", () => {
    if (!recording || recording.state === "recording") return;
    const url = browser.URL.createObjectURL(new browser.Blob([recording.serialize()], { type: "application/json" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = "wetype-browser-observation.json";
    link.click();
    browser.setTimeout(() => browser.URL.revokeObjectURL(url), 1000);
  });
  for (const id of fieldLabEditors) {
    for (const type of fieldLabEvents) {
      editors[id].addEventListener(type, event => {
        if (recording?.state !== "recording") return;
        recording.record(id, event);
        if (recording.state !== "recording") refresh();
      });
    }
  }
}

if (typeof module !== "undefined" && module.exports) module.exports = { createFieldLabRecording };
if (typeof document !== "undefined") initializeFieldLab(document, window);
