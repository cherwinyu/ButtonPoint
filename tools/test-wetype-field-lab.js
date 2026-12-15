"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { createFieldLabRecording } = require("./wetype-field-lab.js");

function fixture(scenario = "commit") {
  const editor = () => ({
    textLength: 0,
    selectionStart: 0,
    selectionEnd: 0,
    get value() { throw new Error("The recorder must not read editor text"); },
  });
  const editors = { A: editor(), B: editor() };
  let now = 100;
  const recording = createFieldLabRecording(scenario, editors, () => now++);
  return { editors, recording, report: () => JSON.parse(recording.serialize()) };
}

test("records ordered editor events with only numeric text and selection changes", () => {
  const { editors, recording, report } = fixture();
  recording.record("A", { type: "focus", isTrusted: true });
  recording.record("A", {
    type: "compositionstart",
    isTrusted: true,
    get data() { throw new Error("The recorder must not read composition data"); },
  });
  recording.record("A", { type: "beforeinput", isTrusted: true, isComposing: true, inputType: "insertCompositionText" });
  editors.A.textLength = 3;
  editors.A.selectionStart = 2;
  editors.A.selectionEnd = 3;
  recording.record("A", { type: "input", isTrusted: true, isComposing: true, inputType: "insertCompositionText" });
  recording.record("A", { type: "compositionend", isTrusted: false });
  recording.record("A", { type: "blur", isTrusted: true });
  recording.record("B", { type: "focus", isTrusted: true });
  recording.stop();
  const result = report();
  assert.equal(result.evidence, "browser-observation-only");
  assert.equal(result.state, "stopped");
  assert.deepEqual(result.events.map(e => [e.ordinal, e.elapsedMs, e.editor, e.type, e.trusted]), [
    [1, 1, "A", "focus", true],
    [2, 2, "A", "compositionstart", true],
    [3, 3, "A", "beforeinput", true],
    [4, 4, "A", "input", true],
    [5, 5, "A", "compositionend", false],
    [6, 6, "A", "blur", true],
    [7, 7, "B", "focus", true],
  ]);
  assert.deepEqual(result.events[3], {
    ordinal: 4, elapsedMs: 4, editor: "A", type: "input", trusted: true, composing: true,
    inputType: "insertCompositionText", length: 3, selectionStart: 2, selectionEnd: 3,
    lengthDelta: 3, selectionStartDelta: 2, selectionEndDelta: 3,
  });
  assert.equal(result.events[6].length, 0);
});

test("labels a cancellation expectation without recording it as an outcome", () => {
  const { recording, report } = fixture("cancel");
  recording.record("A", { type: "input", inputType: "unrecognized payload", isTrusted: false });
  recording.record("A", { type: "keydown", key: "private key content" });
  recording.record("arbitrary editor", { type: "focus", isTrusted: true });
  recording.stop();
  recording.record("B", { type: "input" });
  assert.equal(report().events.length, 1);
  assert.equal(report().events[0].inputType, "other");
  assert.equal(report().scenario, "cancel");
  assert.equal(report().evidence, "browser-observation-only");
  for (const value of ["unrecognized payload", "private key content", "arbitrary editor"]) {
    assert.equal(recording.serialize().includes(value), false);
  }
  assert.throws(() => fixture("confirmed"), RangeError);
});

test("bounds the report and marks recording that reached capacity", () => {
  const { recording, report } = fixture("wrong-target");
  for (let i = 0; i < 2050; i++) recording.record("A", { type: "input" });
  recording.stop();
  assert.equal(report().state, "limit-reached");
  assert.equal(report().events.length, 2048);
  assert.equal(report().events.at(-1).ordinal, 2048);
});
