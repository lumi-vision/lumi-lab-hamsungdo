// V2.5 M4: the skip caption appears only once the skip really happened, and a saved explanation replaces the
// hazard types only when it arrives in time. Run: node tests/test_danger_skip.cjs
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const timers = [];
const context = vm.createContext({
  // Caption timers never fire here: the tests read the caption right after each step.
  setTimeout: fn => timers.push(fn), clearTimeout: () => {}, Promise, document: {},
});
const {resultSkipSegments} = require("../web/hazard-display.js");
const {createDangerSkip} = vm.runInContext(
  fs.readFileSync(path.join(__dirname, "../web/danger-skip.js"), "utf8") + "\n;({createDangerSkip})", context);

class FakeMedia extends EventTarget {
  constructor(duration) {
    super();
    this.duration = duration;
    this.readyState = 4;
    this.time = 0;
  }
  get currentTime() { return this.time; }
  set currentTime(value) {  // a browser seek: "seeking" now, "seeked" once the frame is ready
    this.time = value;
    this.dispatchEvent(new Event("seeking"));
  }
  pause() {}
  finishSeek(at = this.time) {
    this.time = at;
    this.dispatchEvent(new Event("seeked"));
  }
  playTo(time) {
    this.time = time;
    this.dispatchEvent(new Event("timeupdate"));
  }
}

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((ok, fail) => { resolve = ok; reject = fail; });
  return {promise, resolve, reject};
}

const settle = () => new Promise(resolve => setImmediate(resolve));
const SEGMENTS = [{start: 5, end: 8, risk: "휘도 플래시"}];
const TYPES = "휘도 플래시 위험으로 건너뜀";

function player(describe, segments = SEGMENTS, engineTitle = undefined, view = "original") {
  const video = new FakeMedia(60);
  const button = new EventTarget();
  button.hidden = true;
  const caption = {hidden: true, textContent: "", title: ""};
  const calls = [];
  const skip = createDangerSkip(video, new FakeMedia(60), caption, button, {
    riskLabel: {textContent: ""}, timeLabel: {textContent: ""}, isCompare: () => false,
    describe: describe && (range => { calls.push(range); return describe(range); }), engineTitle,
  });
  skip.setSegments(segments, view);
  video.playTo(3);  // three seconds before the range: the skip button is offered
  assert.equal(button.hidden, false);
  return {video, button, caption, calls, skip, click: () => button.dispatchEvent(new Event("click"))};
}

const tests = {
  async "caption waits for the seek to land, then the saved scene and reason replace the types"() {
    const answer = deferred();
    const {video, caption, calls, click} = player(() => answer.promise);
    click();
    assert.deepEqual([caption.hidden, video.currentTime], [true, 8]);  // seeking: nothing is claimed yet
    await settle();
    assert.equal(calls.length, 0);
    video.finishSeek();
    assert.deepEqual([caption.hidden, caption.textContent], [false, TYPES]);  // the types show at once
    await settle();
    assert.deepEqual(calls.map(range => [range.start, range.end]), [[5, 8]]);
    answer.resolve({status: "ready", scene: "무대 위에서 가수가 노래하고 있어요.", reason: "깜박임이 빠르게 반복돼 건너뛰었어요.",
      low_info: false});
    await settle();
    assert.equal(caption.textContent, "무대 위에서 가수가 노래하고 있어요.\n깜박임이 빠르게 반복돼 건너뛰었어요.");
  },

  async "a running pipeline says the explanation is being prepared"() {
    const {video, caption, click} = player(async () => ({status: "preparing", scene: "", reason: ""}));
    click();
    video.finishSeek();
    await settle();
    assert.equal(caption.textContent, "설명을 준비하고 있어요\n" + TYPES);
  },

  async "failed pipeline, server off or no saved scene: hazard types only"() {
    for (const describe of [
      async () => ({status: "unavailable", scene: "", reason: "", low_info: false}),
      async () => null,  // app.js: request failed (server off, 404)
      async () => { throw new Error("network"); },
      async () => ({status: "ready", scene: "  ", reason: "깜박임이 빠르게 반복돼 건너뛰었어요."}),  // no scene: no reason either
    ]) {
      const {video, caption, click} = player(describe);
      click();
      video.finishSeek();
      await settle();
      assert.deepEqual([caption.hidden, caption.textContent], [false, TYPES]);
    }
  },

  async "a low-information scene is shown as saved; without a reason the types follow it"() {
    const scene = "화면 전체가 섬광으로 덮여 내용을 확인하기 어려운 구간이에요.";
    const {video, caption, click} = player(async () => ({status: "ready", scene, reason: "", low_info: true}));
    click();
    video.finishSeek();
    await settle();
    assert.equal(caption.textContent, scene + "\n" + TYPES);
  },

  async "a seek that lands elsewhere claims no skip and asks for nothing"() {
    const {video, caption, calls, click} = player(async () => ({status: "ready", scene: "장면", reason: "이유"}));
    click();
    video.finishSeek(2);  // the viewer dragged the slider back before the skip seek finished
    await settle();
    assert.deepEqual([caption.hidden, calls.length], [true, 0]);
    video.finishSeek(8);  // a later seek to the same place is not the skip any more
    await settle();
    assert.deepEqual([caption.hidden, calls.length], [true, 0]);
  },

  async "playing through a range without skipping shows no skip caption"() {
    const {video, caption, calls} = player(async () => ({status: "ready", scene: "장면", reason: "이유"}));
    for (const time of [5, 6.5, 8.2, 12]) video.playTo(time);
    video.finishSeek(9);  // an ordinary seek after the range
    await settle();
    assert.deepEqual([caption.hidden, calls.length], [true, 0]);
  },

  async "a late answer for a skip of an earlier result or video is dropped"() {
    const answer = deferred();
    const {video, caption, click, skip} = player(() => answer.promise);
    click();
    video.finishSeek();
    await settle();
    skip.setSegments([{start: 20, end: 25, risk: "적색 플래시"}], "original");  // another result was opened
    answer.resolve({status: "ready", scene: "이전 영상의 장면", reason: "이전 이유"});
    await settle();
    assert.deepEqual([caption.hidden, caption.textContent], [true, ""]);
  },

  async "only the latest skip's answer is shown"() {
    const first = deferred();
    const answers = [first.promise, Promise.resolve({status: "ready", scene: "두 번째 장면", reason: "두 번째 이유"})];
    const segments = [{start: 5, end: 8, risk: "휘도 플래시"}, {start: 10, end: 12, risk: "적색 플래시"}];
    const {video, caption, button, click} = player(() => answers.shift(), segments);
    click();
    video.finishSeek();
    video.playTo(9);
    assert.equal(button.hidden, false);
    click();
    video.finishSeek();
    await settle();
    first.resolve({status: "ready", scene: "첫 번째 장면", reason: "첫 번째 이유"});
    await settle();
    assert.equal(caption.textContent, "두 번째 장면\n두 번째 이유");
  },

  async "M5: the caption tooltip names the engine of the result that was playing at the skip"() {
    const answer = deferred();
    let engine = "루미 1.0 분석 결과";
    const {video, caption, click, skip} = player(() => answer.promise, SEGMENTS, () => engine);
    click();
    video.finishSeek();
    assert.equal(caption.title, "루미 1.0 분석 결과");
    engine = "루미 1.1 분석 결과";  // the viewer picked another engine's result meanwhile
    answer.resolve({status: "ready", scene: "무대 위의 가수", reason: "깜박임이 빠르게 반복돼 건너뛰었어요."});
    await settle();
    assert.deepEqual([caption.textContent, caption.title],
      ["무대 위의 가수\n깜박임이 빠르게 반복돼 건너뛰었어요.", "루미 1.0 분석 결과"]);
    skip.setSegments([{start: 20, end: 25, risk: "적색 플래시"}], "other");
    assert.deepEqual([caption.hidden, caption.title], [true, ""]);
    const plain = player(null);  // no engine known: no tooltip
    plain.click();
    plain.video.finishSeek();
    assert.equal(plain.caption.title, "");
  },

  async "corrected video shows the same skip button and caption times as the original (backlog 19)"() {
    // A corrected video with nothing left to flag still offers the original range at the same time.
    const segments = resultSkipSegments({danger_segments: SEGMENTS, processed_danger_segments: []}, {});
    const {video, button, caption, click} = player(null, segments, undefined, "result");
    assert.equal(button.hidden, false);
    click();
    assert.equal(video.currentTime, 8);
    video.finishSeek();
    assert.deepEqual([caption.hidden, caption.textContent], [false, TYPES]);
    // Ranges still left in the corrected video are offered too; without any danger list there is nothing to skip.
    const left = resultSkipSegments({danger_segments: SEGMENTS, processed_danger_segments: [{start: 20, end: 22,
      risk: "적색 플래시"}]}, {});
    assert.deepEqual(left.map(segment => segment.start), [5, 20]);
    assert.equal(resultSkipSegments({}, {}), undefined);
  },

  async "several hazard types in one range are listed once each"() {
    const segments = [{start: 5, end: 8, risk: "휘도 플래시"}, {start: 6, end: 7, risk: "적색 플래시"},
      {start: 6, end: 8, risk: "휘도 플래시"}];
    const {video, caption, click} = player(null, segments);
    click();
    video.finishSeek();
    assert.equal(caption.textContent, "휘도 플래시 · 적색 플래시 위험으로 건너뜀");
  },
};

(async () => {
  for (const [name, test] of Object.entries(tests)) {
    await test();
    console.log("ok -", name);
  }
  console.log("Danger skip captions: " + Object.keys(tests).length + " tests OK");
})().catch(error => { console.error(error); process.exitCode = 1; });
