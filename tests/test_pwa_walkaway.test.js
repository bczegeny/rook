const test = require("node:test");
const assert = require("node:assert/strict");

const {
  PLAYED_TURNS_KEY,
  MAX_PLAYED_TURNS,
  shouldAutoDeliverRequest,
  shouldAutoDeliverNotice,
  spokenPreview,
  createWalkawayController,
} = require("../phone/pwa.js");

function makeStorage() {
  const data = new Map();
  return {
    getItem(k) { return data.has(k) ? data.get(k) : null; },
    setItem(k, v) { data.set(k, String(v)); },
    removeItem(k) { data.delete(k); },
  };
}

test("shouldAutoDeliverRequest respects authoritative route and suppresses desk echo", () => {
  const deskTurn = { turn: "t-d", source: "spoken", client: "desktop", answer: "Hello" };
  assert.equal(shouldAutoDeliverRequest(deskTurn, "desktop"), false);
  assert.equal(shouldAutoDeliverRequest(deskTurn, null), false);

  const phoneTurn = { turn: "t-p", source: "spoken", client: "dev-pwa", answer: "Got it" };
  assert.equal(shouldAutoDeliverRequest(phoneTurn, "phone"), true);
  assert.equal(shouldAutoDeliverRequest(phoneTurn, null), true);

  const proactive = { turn: "t-w", source: "watch", client: "desktop", answer: "PR merged" };
  assert.equal(shouldAutoDeliverRequest(proactive, "phone"), true);
  assert.equal(shouldAutoDeliverRequest(proactive, "desktop"), false);

  const silentPass = { turn: "t-pass", source: "watch", client: "desktop", answer: "PASS" };
  assert.equal(shouldAutoDeliverRequest(silentPass, "phone"), false);
});

test("shouldAutoDeliverNotice respects authoritative route", () => {
  assert.equal(shouldAutoDeliverNotice("desktop"), false);
  assert.equal(shouldAutoDeliverNotice("phone"), true);
  assert.equal(shouldAutoDeliverNotice(undefined), true);
  assert.equal(shouldAutoDeliverNotice(""), true);
});

test("spokenPreview extracts first paragraph, drops PASS, and caps at 240 chars", () => {
  assert.equal(spokenPreview("First line.\n\nSecond paragraph details."), "First line.");
  assert.equal(spokenPreview("PASS"), "");
  assert.equal(spokenPreview("   "), "");
  const longText = "a".repeat(300);
  const preview = spokenPreview(longText);
  assert.equal(preview.length, 238);
  assert.ok(preview.endsWith("…"));
});

test("once-per-turn deduplication prevents double playback between speech stream, request, and notification tap", () => {
  const storage = makeStorage();
  const ctrl = createWalkawayController(storage);

  // Case 1: Live SSE speech stream plays turn t-stream.
  assert.equal(ctrl.shouldAcceptSpeechChunk("t-stream"), true);
  ctrl.markSpeechStreamTurn("t-stream");
  // Additional chunks for the same stream continue to be accepted.
  assert.equal(ctrl.shouldAcceptSpeechChunk("t-stream"), true);
  // Full-turn playback via request/notice or notification tap is blocked.
  assert.equal(ctrl.canStartTurnAudio("t-stream"), false);
  assert.equal(ctrl.beginTurnAudio("t-stream"), false);
  assert.equal(ctrl.canPlayNotificationTap("t-stream", { hidden: false, isPlaying: false }), false);

  // Case 2: Full-turn playback via request/notice for t-full.
  assert.equal(ctrl.beginTurnAudio("t-full"), true);
  // While in-flight, duplicate start, late speech chunk, and notification tap are all blocked.
  assert.equal(ctrl.beginTurnAudio("t-full"), false);
  assert.equal(ctrl.shouldAcceptSpeechChunk("t-full"), false);
  assert.equal(ctrl.canPlayNotificationTap("t-full", { hidden: false, isPlaying: false }), false);
  ctrl.finishTurnAudio("t-full", { played: true });
  assert.equal(ctrl.hasPlayedTurn("t-full"), true);
  assert.equal(ctrl.canPlayNotificationTap("t-full", { hidden: false, isPlaying: false }), false);

  // Case 3: Autoplay blocked (played: false) clears in-flight so manual Play Audio / tap still works.
  assert.equal(ctrl.beginTurnAudio("t-blocked"), true);
  ctrl.finishTurnAudio("t-blocked", { played: false });
  assert.equal(ctrl.hasPlayedTurn("t-blocked"), false);
  assert.equal(ctrl.canPlayNotificationTap("t-blocked", { hidden: false, isPlaying: false }), true);

  // Case 4: Notification tap ignored while hidden or while audio is already playing.
  assert.equal(ctrl.canPlayNotificationTap("t-blocked", { hidden: true, isPlaying: false }), false);
  assert.equal(ctrl.canPlayNotificationTap("t-blocked", { hidden: false, isPlaying: true }), false);
});

test("playedTurnIDs persist across reloads and stay bounded to MAX_PLAYED_TURNS", () => {
  const storage = makeStorage();
  const ctrl1 = createWalkawayController(storage);
  for (let i = 0; i < MAX_PLAYED_TURNS + 25; i += 1) {
    ctrl1.markTurnPlayed(`t-${i}`);
  }
  const stored = JSON.parse(storage.getItem(PLAYED_TURNS_KEY));
  assert.equal(stored.length, MAX_PLAYED_TURNS);
  assert.equal(stored[0], "t-25");
  assert.equal(stored[stored.length - 1], `t-${MAX_PLAYED_TURNS + 24}`);

  // Fresh controller instance simulates app reload / cold launch.
  const ctrl2 = createWalkawayController(storage);
  assert.equal(ctrl2.hasPlayedTurn("t-0"), false);
  assert.equal(ctrl2.hasPlayedTurn("t-25"), true);
  assert.equal(ctrl2.canPlayNotificationTap(`t-${MAX_PLAYED_TURNS + 24}`), false);
});

test("background updates preference persists across reloads", () => {
  const storage = makeStorage();
  const ctrl1 = createWalkawayController(storage);
  assert.equal(ctrl1.isEnabled(), false);
  assert.equal(ctrl1.hasExplicitPreference(), false);

  ctrl1.setEnabled(true);
  assert.equal(ctrl1.isEnabled(), true);
  assert.equal(ctrl1.hasExplicitPreference(), true);

  const ctrl2 = createWalkawayController(storage);
  assert.equal(ctrl2.isEnabled(), true);
  assert.equal(ctrl2.hasExplicitPreference(), true);

  ctrl2.setEnabled(false);
  const ctrl3 = createWalkawayController(storage);
  assert.equal(ctrl3.isEnabled(), false);
  assert.equal(ctrl3.hasExplicitPreference(), true);
});
