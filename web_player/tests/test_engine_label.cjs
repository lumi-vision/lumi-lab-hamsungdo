// V2.5 M5 (spec 04 §2.3, V02, V05): the job list, the result status and the skip caption tooltip name the engine
// of the result. Run: node tests/test_engine_label.cjs
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const context = vm.createContext({});
const label = vm.runInContext(
  fs.readFileSync(path.join(__dirname, "../web/engine-label.js"), "utf8") +
  "\n;({engineLabel, jobTitle, resultStatus, dangerViewPrefix, skipCaptionTitle, uncheckedHazardTypes})", context);

// The shapes /api/models and /api/config send (server/main.py, server/contracts.py).
const ALL = ["휘도 플래시", "교집합", "빠른 장면 전환", "적색 플래시", "휘도 연장", "적색 연장", "정적 공간 패턴", "동적 공간 패턴"];
const CONFIG = {hazard_types: ALL, lumi_hazard_types: {"lumi-partial-b2": ALL.slice(0, -1), "lumi-partial-1-1": ALL}};
const LUMI10 = {id: "lumi-partial-b2", name: "루미 1.0", format: "b2", builtin: true};
const LUMI11 = {id: "lumi-partial-1-1", name: "루미 1.1", format: "b2", builtin: true};
const ROI = {id: "lumi-spectral-roi-1-2", name: "루미 부분 감광 · ROI 1.2", format: "roi", builtin: true};
const UPLOAD = {id: "f00d", name: "내 모델", format: "onnx", size: 2048};

const detected = (model, extra = {}) => ({
  kind: "analysis", status: "completed", model_id: model.id, analysis_mode: "detect",
  result: {kind: "detection", danger_segments: [], verified_strengths: []}, ...extra,
});
const plain = value => JSON.parse(JSON.stringify(value));  // values made in the vm context compare as plain data

const tests = {
  "job list names the engine version and the mode"() {
    assert.equal(label.jobTitle({kind: "analysis"}, LUMI10), "루미 1.0 · 보정 검증");
    assert.equal(label.jobTitle({kind: "analysis", analysis_mode: "detect"}, LUMI11), "루미 1.1 · 원본 검사");
    assert.equal(label.jobTitle({kind: "subtitles"}, undefined), "자막");
    assert.equal(label.jobTitle({kind: "analysis"}, undefined), "영상 분석");
  },

  "V05: experimental models are labelled as such everywhere"() {
    for (const model of [ROI, UPLOAD]) {
      assert.equal(label.engineLabel(model), "실험 모델 결과");
      assert.equal(label.jobTitle({kind: "analysis"}, model), model.name + " · 실험 모델 결과");
      assert.equal(label.skipCaptionTitle(model), "실험 모델 결과");
      assert.equal(label.dangerViewPrefix(model), "");
      assert.deepEqual(plain(label.uncheckedHazardTypes(model, CONFIG)), []);
    }
    const regions = label.resultStatus({kind: "analysis", result: {kind: "regions", regions: []}}, ROI, CONFIG);
    assert.equal(regions.text, "실험 모델 결과");
    assert.match(regions.title, /판정 권한이 없는 실험 모델/);
    const video = label.resultStatus({kind: "analysis", result: {kind: "video", url: "/x.mp4"}}, UPLOAD, CONFIG);
    assert.equal(video.text, "실험 모델 결과");
  },

  "V02: a 1.0 result says 동적 공간 패턴 was not checked, never that it was not detected"() {
    const status = label.resultStatus(detected(LUMI10), LUMI10, CONFIG);
    assert.equal(status.text, "루미 1.0 · 원본 검사 완료 · 동적 공간 패턴 검사하지 않음");
    assert.equal(status.title, "검사한 유형: " + ALL.slice(0, -1).join(" · ") +
      "\n루미 1.0은 동적 공간 패턴 유형을 검사하지 않아요.");
    const clean = label.resultStatus({
      kind: "analysis", result: {kind: "video", url: "/r.mp4", danger_segments: [],
        verified_strengths: [{reduction_percent: 0, url: "/s.mp4"}]},
    }, LUMI10, CONFIG);
    assert.equal(clean.text, "루미 1.0 · 원본에서 위험 미검출 · 감광 0% · 동적 공간 패턴 검사하지 않음");
    for (const text of [status.text, status.title, clean.text, clean.title]) {
      assert.doesNotMatch(text, /동적 공간 패턴[^·\n]*(미검출|검출 안 됨|없음)/);
    }
  },

  "a 1.1 result checks all eight types; a selection is named by its scope"() {
    const status = label.resultStatus(detected(LUMI11), LUMI11, CONFIG);
    assert.equal(status.text, "루미 1.1 · 원본 검사 완료");
    assert.equal(status.title, "검사한 유형: " + ALL.join(" · "));
    const chosen = ["휘도 플래시", "동적 공간 패턴"];
    const selected = label.resultStatus(
      {kind: "analysis", hazard_types: chosen, result: {kind: "video", url: "/r.mp4"}}, LUMI11, CONFIG);
    assert.equal(selected.text, "루미 1.1 · 선택 2유형 · 재검사 통과");
    assert.equal(selected.title, "검사한 유형: 휘도 플래시 · 동적 공간 패턴");
    const one = label.resultStatus(detected(LUMI10, {hazard_types: ["적색 플래시"]}), LUMI10, CONFIG);
    assert.equal(one.text, "루미 1.0 · 적색 플래시 · 원본 검사 완료 · 동적 공간 패턴 검사하지 않음");
    const failed = label.resultStatus(detected(LUMI11, {analysis_mode: "verify"}), LUMI11, CONFIG);
    assert.equal(failed.text, "루미 1.1 · 재검사를 통과한 보정본 없음");
  },

  "timeline labels and the skip caption tooltip carry the engine version"() {
    assert.equal(label.dangerViewPrefix(LUMI10), "루미 1.0 ");
    assert.equal(label.dangerViewPrefix(LUMI11), "루미 1.1 ");
    assert.equal(label.skipCaptionTitle(LUMI10), "루미 1.0 분석 결과");
    assert.equal(label.skipCaptionTitle(LUMI11), "루미 1.1 분석 결과");
    assert.equal(label.skipCaptionTitle(undefined), "");
  },

  "nothing is claimed without a result or without the type lists"() {
    assert.deepEqual(plain(label.resultStatus(undefined, LUMI10, CONFIG)), {text: "", title: ""});
    assert.deepEqual(plain(label.resultStatus({kind: "analysis", status: "running"}, LUMI10, CONFIG)),
      {text: "", title: ""});
    // The standalone preview has no type lists: the engine is still named, no type is called unchecked.
    const preview = label.resultStatus(detected(LUMI10), LUMI10, {});
    assert.deepEqual(plain(preview), {text: "루미 1.0 · 원본 검사 완료", title: ""});
  },
};

for (const [name, test] of Object.entries(tests)) {
  test();
  console.log("ok -", name);
}
console.log("Engine labels: " + Object.keys(tests).length + " tests OK");
