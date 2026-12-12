// Shown hazard names in the browser (2026-12-08): segments, analysis options and the result status use the table
// from /api/config (root config/hazard_display.json). Run: node tests/test_hazard_display.cjs
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const display = require("../web/hazard-display.js");
const root = JSON.parse(fs.readFileSync(path.join(__dirname, "../../../config/hazard_display.json"), "utf8"));
const table = root.default;
const LUMI10 = {id: "lumi-partial-b2", name: "루미 1.0", format: "b2"};
const config = {
  hazard_display: {[LUMI10.id]: table},
  hazard_types: ["휘도 플래시", "교집합", "빠른 장면 전환", "적색 플래시", "휘도 연장", "적색 연장", "정적 공간 패턴", "동적 공간 패턴"],
  lumi_hazard_types: {[LUMI10.id]: ["휘도 플래시", "교집합", "빠른 장면 전환", "적색 플래시", "휘도 연장", "적색 연장", "정적 공간 패턴"]},
};
let count = 0;
function check(name, test) { test(); count += 1; console.log("ok - " + name); }

check("each shown type is listed once", () => {
  assert.deepEqual(display.displayHazardTypes(["교집합", "휘도 플래시", "정적 공간 패턴", "동적 공간 패턴"], table),
                   ["휘도 플래시", "빠른 장면 전환", "공간 패턴"]);
  assert.equal(display.explainHazardType("동적 공간 패턴", table), "공간 패턴(움직이는 무늬)");
  assert.equal(display.explainHazardType("적색 플래시", table), "적색 플래시");
});

check("segments split into shown types, never named 교집합", () => {
  const shown = display.displayDangerSegments([{start: 1, end: 2, risk: "교집합"},
                                               {start: 1, end: 2, risk: "정적 공간 패턴"},
                                               {start: 1.5, end: 3, risk: "동적 공간 패턴"}], table);
  assert.deepEqual(shown.map(segment => segment.risk), ["휘도 플래시", "빠른 장면 전환", "공간 패턴", "공간 패턴"]);
  assert.ok(!JSON.stringify(shown).includes("교집합"));
  assert.equal(display.displayDangerSegments(null, table), null);
});

check("analysis options: one per shown type, requests keep engine types", () => {
  const groups = display.hazardOptionGroups(config.lumi_hazard_types[LUMI10.id], table);
  assert.deepEqual(groups.map(group => group.label),
                   ["휘도 플래시", "빠른 장면 전환", "적색 플래시", "휘도 연장", "적색 연장", "공간 패턴"]);
  const flash = groups[0];
  assert.deepEqual(flash.types, ["휘도 플래시", "교집합"]);   // 교집합 frames are taken out of 휘도 플래시
  assert.deepEqual(flash.own, ["휘도 플래시"]);
  assert.deepEqual(groups[5].types, ["정적 공간 패턴"]);
});

check("without a table every type keeps its name", () => {
  assert.deepEqual(display.displayHazardTypes(["교집합"], {}), ["교집합"]);
  assert.deepEqual(display.hazardDisplayTable({}, LUMI10), {});
});

check("result status uses shown names", () => {
  const context = vm.createContext({});
  const status = vm.runInContext(
    fs.readFileSync(path.join(__dirname, "../web/hazard-display.js"), "utf8").replace(/if \(typeof module[\s\S]*$/, "") +
    fs.readFileSync(path.join(__dirname, "../web/engine-label.js"), "utf8") + "\n;resultStatus", context);
  const job = {hazard_types: ["정적 공간 패턴"], analysis_mode: "detect", result: {kind: "detection"}};
  assert.equal(status(job, LUMI10, config).text,
               "루미 1.0 · 공간 패턴 · 원본 검사 완료 · 공간 패턴(움직이는 무늬) 검사하지 않음");
  const {title} = status({...job, hazard_types: []}, LUMI10, config);
  assert.ok(title.startsWith("검사한 유형: 휘도 플래시 · 빠른 장면 전환 · 적색 플래시"), title);
  assert.ok(!title.includes("교집합") && !title.includes("정적 공간 패턴"));
});

console.log(`Hazard display: ${count} tests OK`);
