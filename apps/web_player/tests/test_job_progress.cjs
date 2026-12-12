// V2.5 M6 (spec 04 §2.2, W04): the job list shows the LUMI run and the scene explanation separately, a job is
// playable once the LUMI run finished, and a missing explanation never hides that. Run: node tests/test_job_progress.cjs
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const context = vm.createContext({});
const progress = vm.runInContext(
  fs.readFileSync(path.join(__dirname, "../web/job-progress.js"), "utf8") +
  "\n;({jobProgressSummary, jobProgressTitle, jobIsActive})", context);

// The shape server/job_progress.py `job_phases` reports.
function job({status = "running", mode = "verify", lumi = {}, explanation = {}, playable} = {}) {
  return {
    status, stage: "루미 1.1 · 감광 30% 후보 재검사 중",
    phases: {
      playable: playable ?? status === "completed",
      lumi: {mode, state: status, percent: 70, stage: "루미 1.1 · 감광 30% 후보 재검사 중", ...lumi},
      explanation: {state: "running", percent: 40, stage: "evidence", error: null, ...explanation},
    },
  };
}

const tests = {
  "W04: both tracks are shown separately while the LUMI run works"() {
    assert.equal(progress.jobProgressSummary(job()), "보정 70% · 장면 설명 40%");
    assert.equal(progress.jobProgressSummary(job({explanation: {state: "completed", percent: 100, stage: null}})),
      "보정 70% · 장면 설명 완료");  // the explanation finished first; the correction keeps going
    assert.equal(progress.jobProgressSummary(job({lumi: {percent: null}, explanation: {percent: null}})),
      "보정 중 · 장면 설명 중");
    assert.equal(progress.jobProgressSummary(job({status: "queued", lumi: {percent: 0},
      explanation: {state: "waiting", percent: null, stage: null}})), "보정 대기 · 장면 설명 대기");
  },

  "W04: a finished LUMI run is playable before the explanation ends"() {
    const playing = job({status: "completed", lumi: {percent: 100, stage: "완료 · 미검출 후보 1개"}});
    assert.equal(progress.jobProgressSummary(playing), "재생 가능 · 장면 설명 40%");
    assert.equal(progress.jobIsActive(playing), true);  // keep refreshing until the explanation is done
    const done = job({status: "completed", explanation: {state: "completed", percent: 100, stage: null}});
    assert.equal(progress.jobProgressSummary(done), "재생 가능 · 장면 설명 완료");
    assert.equal(progress.jobIsActive(done), false);
  },

  "a failed, cancelled or unconnected explanation reads 장면 설명 없음 and leaves the LUMI track alone"() {
    for (const explanation of [
      {state: "failed", percent: null, stage: null, error: "장면 설명 서버에 연결하지 못했어요."},
      {state: "cancelled", percent: null, stage: null},
      {state: "off", percent: null, stage: null},
    ]) {
      assert.equal(progress.jobProgressSummary(job({explanation})), "보정 70% · 장면 설명 없음");
      assert.equal(progress.jobProgressSummary(job({status: "completed", explanation})), "재생 가능 · 장면 설명 없음");
      assert.equal(progress.jobIsActive(job({status: "completed", explanation})), false);
    }
    const title = progress.jobProgressTitle(job({explanation: {state: "failed", error: "장면 설명 서버에 연결하지 못했어요."}}));
    assert.equal(title, "보정: 루미 1.1 · 감광 30% 후보 재검사 중\n" +
      "장면 설명: 없음 · 건너뛴 뒤에는 위험 유형만 보여요 (장면 설명 서버에 연결하지 못했어요.)");
  },

  "a detect-only job never shows a correction progress"() {
    const detect = job({mode: "detect", lumi: {percent: 30, stage: "루미 1.0 · 원본 검사 중"}});
    assert.equal(progress.jobProgressSummary(detect), "원본 검사 30% · 장면 설명 40%");
    assert.doesNotMatch(progress.jobProgressSummary(detect) + progress.jobProgressTitle(detect), /보정/);
    assert.equal(progress.jobProgressTitle(detect),
      "원본 검사: 루미 1.0 · 원본 검사 중\n장면 설명: 근거 수집 중 · 건너뛴 뒤에는 위험 유형만 먼저 보여요");
  },

  "failed or cancelled jobs, subtitles and experimental models get no progress line"() {
    assert.equal(progress.jobProgressSummary(job({status: "failed"})), "");
    assert.equal(progress.jobProgressSummary(job({status: "cancelled"})), "");
    assert.equal(progress.jobProgressSummary({status: "running", stage: "자막 생성 중", phases: null}), "");
    assert.equal(progress.jobProgressSummary({status: "completed", stage: "완료"}), "");  // older server, preview
    assert.equal(progress.jobIsActive({status: "running", phases: null}), true);
    assert.equal(progress.jobIsActive({status: "completed", phases: null}), false);
    assert.equal(progress.jobProgressTitle({status: "completed"}), "");
  },

  "unknown explanation steps are not named"() {
    const title = progress.jobProgressTitle(job({explanation: {stage: "subtitles"}}));
    assert.match(title, /장면 설명: 준비 중/);
  },
};

for (const [name, test] of Object.entries(tests)) {
  test();
  console.log("ok -", name);
}
console.log("Job progress: " + Object.keys(tests).length + " tests OK");
