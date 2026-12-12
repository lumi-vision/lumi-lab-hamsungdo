// V2.5 M8 (spec 05 §4.1, A01): what one chatbot answer shows. Sources are visible (a link only for web pages),
// missing evidence is listed as "확인하기 어려운 항목", a fallback says why, and errors keep the rest of the player
// working. Run: node tests/test_chat_reply.cjs
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const context = vm.createContext({URL});
const chat = vm.runInContext(
  fs.readFileSync(path.join(__dirname, "../web/chat-reply.js"), "utf8") +
  "\n;({chatReplyView, chatSafeHref, CHAT_SCOPE_LABELS})", context);

// The shape server/hazard_chat.py `chat_response` returns (docs/frontend_integration.md §3.6).
function answer(values = {}) {
  return {
    text: "0.03–0.1초 · 휘도 플래시\n판정 · 루미 1.1 규칙 엔진(LUMI)", mode: "retrieved", scope: "segment",
    topic: "휘도 플래시", engine: "루미 1.1",
    segment: {segment_id: "0123456789ab-s001", start: 0.033, end: 0.1, risk: "휘도 플래시"},
    notices: [], sources: [], unavailable: [], generation_error: null, agent_steps: [], error: null, ...values,
  };
}

const tests = {
  "the heading names the engine and what the answer is about"() {
    assert.equal(chat.chatReplyView(answer()).heading, "루미 1.1 · 이 구간");
    assert.equal(chat.chatReplyView(answer({scope: "video", engine: "루미 1.0"})).heading, "루미 1.0 · 영상 전체");
    assert.equal(chat.chatReplyView(answer({scope: "type", engine: null})).heading, "위험 유형 설명");
  },

  "the heading names the analysis result the answer is built on"() {
    const result = {job_id: "job-1", analysis_mode: "verify", label: "보정 검증 결과"};
    assert.equal(chat.chatReplyView(answer({scope: "video", engine: "루미 1.0", result})).heading,
      "루미 1.0 · 보정 검증 결과 · 영상 전체");
    assert.equal(chat.chatReplyView(answer({result: {label: "원본 검사 결과(선택한 2개 유형)"}})).heading,
      "루미 1.1 · 원본 검사 결과(선택한 2개 유형) · 이 구간");
    // No result shown on the screen: the fixed answer says so; a broken result value is left out.
    assert.equal(chat.chatReplyView(answer({scope: "no_result", engine: "루미 1.0", result: null})).heading,
      "루미 1.0 · 분석 결과 미선택");
    assert.equal(chat.chatReplyView(answer({result: "보정"})).heading, "루미 1.1 · 이 구간");
  },

  "sources are shown; only http(s) addresses become links"() {
    const view = chat.chatReplyView(answer({sources: [
      {title: "R1 · 휘도 플래시 구현 기준", url: "https://www.itu.int/rec/R-REC-BT.1702"},
      {title: "C01 · 근거 카드", url: null},
      {title: "가이드 PDF · PDF 3쪽", url: "javascript:alert(1)"},
      {url: "https://example.com/no-title"},
    ]}));
    assert.deepEqual(JSON.parse(JSON.stringify(view.sources)), [
      {title: "R1 · 휘도 플래시 구현 기준", href: "https://www.itu.int/rec/R-REC-BT.1702"},
      {title: "C01 · 근거 카드", href: null},
      {title: "가이드 PDF · PDF 3쪽", href: null},
    ]);
    assert.equal(chat.chatSafeHref("config/cards/C01.md"), null);
  },

  "missing evidence is listed, never filled in"() {
    const view = chat.chatReplyView(answer({unavailable: [
      {item: "장면 설명", reason: "가짜 VLM 실패"}, {item: "앞뒤 장면"}, null,
    ]}));
    assert.deepEqual([...view.unavailable], ["장면 설명: 가짜 VLM 실패"]);
  },

  "a fallback answer says why no AI answer was made"() {
    const limit = "오늘 사용할 수 있는 OpenAI 요청 한도(30회)를 모두 썼습니다.";
    assert.equal(chat.chatReplyView(answer({mode: "fallback", generation_error: limit})).fallback,
      "AI 답변을 만들지 못해 검색한 근거로만 정리했어요 (" + limit + ").");
    assert.equal(chat.chatReplyView(answer({mode: "fallback"})).fallback, "AI 답변을 만들지 못해 검색한 근거로만 정리했어요.");
    // No key: the root answers from evidence cards ("retrieved") and still says why.
    assert.match(chat.chatReplyView(answer({generation_error: "OpenAI API 키가 없습니다."})).fallback, /키가 없습니다/);
    assert.equal(chat.chatReplyView(answer({mode: "generated"})).fallback, null);
  },

  "notices (no detection is not safety) come with the answer"() {
    const notice = "1.5초 위치에는 루미 1.1이(가) 검출한 위험 구간이 없어요. 검출되지 않았다고 해서 안전이 보장되지는 않아요.";
    const view = chat.chatReplyView(answer({scope: "type", notices: [notice, "", 3]}));
    assert.deepEqual([...view.notices], [notice]);
  },

  "errors show only the message, with no heading, sources or fallback"() {
    const error = answer({mode: "error", text: "챗봇 서버(루트 MCP)에 연결하지 못했어요. 재생·건너뛰기·자막은 그대로 쓸 수 있어요.",
                          error: {code: "unreachable", message: "챗봇 서버(루트 MCP)에 연결하지 못했어요."},
                          generation_error: "무시"});
    const view = chat.chatReplyView(error);
    assert.equal(view.error, true);
    assert.equal(view.heading, "");
    assert.equal(view.fallback, null);
    assert.match(view.text, /재생·건너뛰기·자막은 그대로/);
    // The browser could not reach the web server at all (app.js catch path).
    assert.equal(chat.chatReplyView({text: "Failed to fetch", mode: "error"}).error, true);
  },

  "a broken response still shows something"() {
    for (const value of [null, undefined, "text", {}, {text: "  ", sources: "x", unavailable: {}}]) {
      const view = chat.chatReplyView(value);
      assert.equal(view.text, "답을 받지 못했어요.");
      assert.deepEqual([...view.sources], []);
      assert.deepEqual([...view.unavailable], []);
    }
  },
};

for (const [name, test] of Object.entries(tests)) {
  test();
  console.log("ok -", name);
}
console.log("Chat reply: " + Object.keys(tests).length + " tests OK");
