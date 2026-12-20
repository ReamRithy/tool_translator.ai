/* Run with: node --test tests/test_gemini_extension.js */
const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");
const folder = path.join(__dirname, "..", "browser_extensions", "gemini_subtitles");

function fixture() {
  const editor = {tagName: "DIV", innerText: "", textContent: "", focused: 0, caretAtEnd: false,
                  focus() { this.focused++; }, dispatchEvent() {},
                  getClientRects: () => [1], closest: () => null};
  const button = {disabled: false, clicked: 0, getClientRects: () => [1],
                  getAttribute: () => null, click() { this.clicked++; }};
  const document = {
    querySelectorAll: selector => selector.includes("button") ? [button] : [editor],
    getSelection: () => ({removeAllRanges() {}, addRange() {}}),
    createRange: () => ({selectNodeContents() {}, collapse(toStart) { editor.caretAtEnd = !toStart; }}),
    execCommand: (command, unused, text) => { editor.innerText = text; return true; }
  };
  const context = vm.createContext({InputEvent: class {}, Event: class {}});
  vm.runInContext(fs.readFileSync(path.join(folder, "gemini-dom.js"), "utf8"), context);
  return {dom: context.KhmerGeminiDOM, document, editor, button, context};
}

test("the editor receives a large, complete multiline Chinese prompt without URL truncation", () => {
  const env = fixture();
  const prompt = "你好，朋友！\n".repeat(10000);
  env.dom.fill(env.document, env.editor, prompt);
  assert.equal(env.dom.text(env.editor), prompt.trim());
});

test("an existing Gemini draft is kept and never overwritten", () => {
  const env = fixture();
  env.editor.innerText = "My existing draft";
  assert.throws(() => env.dom.fill(env.document, env.editor, "New prompt"), /already has a draft/);
  assert.equal(env.editor.innerText, "My existing draft");
});

test("a partial insertion cannot be submitted as a complete transcript", () => {
  const env = fixture();
  env.document.execCommand = () => { env.editor.innerText = "partial"; };
  assert.throws(() => env.dom.fill(env.document, env.editor, "Complete prompt"), /did not accept all/);
  assert.equal(env.button.clicked, 0);
});

test("browser paragraph gaps are accepted without masking changed subtitle characters", () => {
  const env = fixture();
  const prompt = 'Translate all rows\n\nSUBTITLE DATA:\n{"source_text":"你好  朋友\\n再见"}';
  env.editor.innerText = prompt.replace('\n\n', '\n\n\n');
  assert.equal(env.dom.matchesPrompt(env.editor, prompt), true);
  env.editor.innerText = env.editor.innerText.replace('你好  朋友', '你好 朋友');
  assert.equal(env.dom.matchesPrompt(env.editor, prompt), false);
});

test("a textarea is focused at the end so the user can press Enter", () => {
  const env = fixture();
  const editor = {tagName: "TEXTAREA", value: "all subtitle rows", focused: false,
    focus() { this.focused = true; }, setSelectionRange(start, end) { this.selection = [start, end]; }};
  env.dom.focusEnd(env.document, editor);
  assert.equal(editor.focused, true);
  assert.deepEqual(editor.selection, [editor.value.length, editor.value.length]);
});

test("the response reader finds matching model JSON without reading or changing the clipboard", () => {
  const env = fixture();
  const body = {request_id: "batch-2", translations: [{id: 1, khmer_text: "សួស្តី"}]};
  const model = {innerText: "Gemini response", closest: () => null,
    querySelectorAll: () => [{innerText: "```json\n" + JSON.stringify(body) + "\n```"}]};
  const queried = [];
  env.document.querySelectorAll = selector => {
    queried.push(selector);
    return selector.includes("button") ? [] : [model];
  };
  const reply = env.dom.response(env.document, "batch-2");
  assert.equal(reply.kind, "response");
  assert.equal(reply.generating, false);
  assert.deepEqual(JSON.parse(reply.text), body);
  assert.ok(queried.some(selector => selector.includes("model-response")));
  assert.equal(env.editor.innerText, "");
});

test("partial JSON and responses for another batch are ignored", () => {
  const env = fixture();
  const model = {innerText: '{"request_id":"batch-2","translations":[', closest: () => null,
    querySelectorAll: () => []};
  env.document.querySelectorAll = selector => selector.includes("button") ? [] : [model];
  assert.equal(env.dom.response(env.document, "batch-2").kind, "waiting");
  model.innerText = '{"request_id":"batch-1","translations":[]}';
  assert.equal(env.dom.response(env.document, "batch-2").kind, "waiting");
});

test("the response reader reports active generation and preserves raw JSON for strict validation", () => {
  const env = fixture();
  const raw = '{"request_id":"batch-2","translations":[{"id":1,"id":2}]}';
  const model = {innerText: raw, closest: () => null, querySelectorAll: () => []};
  env.document.querySelectorAll = selector => selector.includes("button") ? [env.button] : [model];
  const reply = env.dom.response(env.document, "batch-2");
  assert.equal(reply.generating, true);
  assert.equal(reply.text, raw);
});

test("matching JSON in a user message is never imported as a model response", () => {
  const env = fixture();
  const user = {innerText: '{"request_id":"batch-2","translations":[]}',
    closest: () => ({}), querySelectorAll: () => []};
  env.document.querySelectorAll = selector => selector.includes("button") ? [] : [user];
  assert.equal(env.dom.response(env.document, "batch-2").kind, "waiting");
});

async function contentFlow({draft = ""} = {}) {
  const env = fixture();
  env.editor.innerText = draft;
  const states = [];
  const job = {connected: true, request_id: "request", prompt: "你好\n所有字幕", state: "waiting"};
  const banners = [];
  const box = {dataset: {}, style: {}, set textContent(text) { banners.push(text); }};
  Object.assign(env.document, {
    body: {appendChild() {}}, querySelector: () => box, createElement: () => box
  });
  const messages = [];
  env.context.document = env.document;
  env.context.location = {hash: "#khmer_studio_port=12345&khmer_studio_token=" + "a".repeat(64), pathname: "/app", search: ""};
  env.context.history = {replaceState() {}};
  env.context.URLSearchParams = URLSearchParams;
  env.context.setTimeout = callback => setImmediate(callback);
  env.context.chrome = {runtime: {sendMessage: async message => {
    messages.push(message);
    if (message.type === "studio-job") return job;
    if (message.type === "studio-state") {
      states.push(message.state);
    }
    return {ok: true};
  }}};
  vm.runInContext(fs.readFileSync(path.join(folder, "content.js"), "utf8"), env.context);
  for (let i = 0; i < 15; i++) await new Promise(resolve => setImmediate(resolve));
  return {...env, states, banners, messages};
}

test("all rows are filled and focused for Enter without automatic submission", async () => {
  const env = await contentFlow();
  assert.equal(env.editor.innerText, "你好\n所有字幕");
  assert.equal(env.button.clicked, 0);
  assert.deepEqual(env.states, ["claimed", "inserted"]);
  assert.equal(env.editor.caretAtEnd, true);
  assert.ok(env.editor.focused > 0);
  assert.match(env.banners.at(-1), /Press Enter to translate them into Khmer/);
  assert.match(env.banners.at(-1), /click Copy/);
});

test("an existing draft is preserved when opening the subtitle request", async () => {
  const env = await contentFlow({draft: "keep my draft"});
  assert.equal(env.editor.innerText, "keep my draft");
  assert.equal(env.button.clicked, 0);
  assert.equal(env.states.at(-1), "error");
});

test("the extension worker accepts only Gemini tabs and authenticates loopback requests", async () => {
  let listener;
  const stored = {};
  const calls = [];
  const context = vm.createContext({URL, AbortSignal, fetch: async (url, options) => {
    calls.push({url, options});
    return {ok: true, json: async () => ({prompt: "all rows"})};
  }, chrome: {
    runtime: {onMessage: {addListener(fn) { listener = fn; }}},
    tabs: {onRemoved: {addListener() {}}},
    storage: {session: {
      set: async values => Object.assign(stored, values),
      get: async key => ({[key]: stored[key]}), remove() {}
    }}
  }});
  vm.runInContext(fs.readFileSync(path.join(folder, "background.js"), "utf8"), context);
  const sender = {url: "https://gemini.google.com/app", tab: {id: 1}};
  const send = (message, from = sender) => new Promise(resolve => listener(message, from, resolve));
  const ignored = listener({type: "studio-job"}, {url: "https://example.com/", tab: {id: 1}}, () => assert.fail());
  assert.equal(ignored, undefined);
  assert.equal((await send({type: "studio-job"})).connected, false);
  assert.equal((await send({type: "studio-connect", port: "https://bad.example", token: "a".repeat(64)})).error.length > 0, true);
  await send({type: "studio-connect", port: 12345, token: "a".repeat(64)});
  assert.equal((await send({type: "studio-job"})).prompt, "all rows");
  assert.equal(calls[0].url, "http://127.0.0.1:12345/job");
  assert.equal(calls[0].options.headers["X-Studio-Token"], "a".repeat(64));
  assert.equal(calls.length, 1);
});
