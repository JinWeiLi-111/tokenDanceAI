/** 主聊天视图：会话列表 + 历史消息 + SSE 流式发送（分段渲染 + 工具轨迹） */
import {
  listSessions, listMessages, deleteSession, agentRun, getAccount,
} from "../api.js";
import { streamSSE } from "../sse.js";
import { getState, setState, subscribe } from "../store.js";
import { h, clear, esc, md, dayGroup, toast, icon, iconSvg } from "../util.js";
import { renderShell } from "../shell.js";
import { navigate, current } from "../router.js";
import { isLoggedIn, openAuthModal } from "./auth.js";

// 单例：避免每次 re-render 都新增订阅 / 全局监听（防止内存泄漏与 stale els）
let _els = null;
let _storeSubscribed = false;
let _abort = null;

const PROMPTS = [
  { icon: "✍️", title: "写并发布一篇博文", desc: "调用 blog MCP：先 create_post_draft，再 publish_post", prompt: "帮我写一篇关于 MCP 协议的博文，写完直接发布" },
  { icon: "📊", title: "汇总本周 PR", desc: "连接 GitHub MCP，拉取 PR 列表并生成摘要", prompt: "汇总一下我本周的 GitHub PR 并生成报告" },
  { icon: "🗂️", title: "整理文件系统", desc: "通过 filesystem MCP 自动归档 Downloads", prompt: "整理我的文件系统，把 Downloads 里的文件按类型归档" },
  { icon: "🔌", title: "检查 MCP 连通性", desc: "逐个测试 server，列出发现的 tools", prompt: "检查所有已连接的 MCP server 连通性，列出可用工具" },
];

/** 渲染节流：50ms 一帧，避免每个 token 都重排整段 markdown */
const RENDER_INTERVAL = 50;

export async function renderChat(app) {
  const sidebarExtra = h("div", null, [
    h("div.sidebar__new", null, [
      h("button.btn-new#newSession", null, [
        h("span", null, "新建会话"),
        h("kbd", null, "⌘N"),
      ]),
    ]),
    h("div.sidebar__search", null, [
      h("input.search-input#sessionSearch", { type: "text", placeholder: "搜索会话…", autocomplete: "off" }),
    ]),
    h("div.sidebar__section-label", null, "会话历史"),
    h("nav.sidebar__sessions#sessionList"),
  ]);

  const { main } = renderShell(app, { active: "/chat", sidebarExtra });

  const chatInner = h("div.chat__inner#chatInner", { role: "log", "aria-live": "polite" });
  const chat = h("section.chat#chat", null, [chatInner]);

  main.appendChild(h("header.topbar", null, [
    h("div.topbar__left", null, [
      h("span.topbar__eyebrow", null, "会话"),
      h("span.topbar__title#topbarTitle", null, "新会话"),
    ]),
    h("div.topbar__right", null, [
      h("span.pill#topbarPill", null, "autopilot"),
      h("button.chip-btn#autopilotToggle", { title: "Autopilot 模式" }, [
        h("span", { html: iconSvg("bolt", 13) }),
        "Autopilot",
      ]),
    ]),
  ]));
  main.appendChild(chat);
  main.appendChild(composer());

  const els = {
    sessionList: sidebarExtra.querySelector("#sessionList"),
    search: sidebarExtra.querySelector("#sessionSearch"),
    chat,
    chatInner,
    composerInput: main.querySelector("#composerInput"),
    sendBtn: main.querySelector("#sendBtn"),
    autopilotToggle: main.querySelector("#autopilotToggle"),
    topbarTitle: main.querySelector("#topbarTitle"),
    topbarPill: main.querySelector("#topbarPill"),
    newSessionBtn: sidebarExtra.querySelector("#newSession"),
  };

  wireComposer(els);
  wireSidebar(els);
  wireCopyDelegation(chatInner);
  _els = els;
  if (!_storeSubscribed) {
    subscribe(() => { if (_els) renderSessionList(_els); });
    _storeSubscribed = true;
  }

  if (isLoggedIn()) {
    await refreshSessions();
    loadModelPill(els);
  } else {
    showGuestSidebar(els);
    guestModelPill(els);
  }
  showWelcome(els);
}

/* 访客态：侧栏会话区提示登录 */
function showGuestSidebar(els) {
  clear(els.sessionList);
  els.sessionList.appendChild(h("div.state", {
    style: "padding:var(--s5) var(--s2);font-size:0.78rem;text-align:center",
  }, [
    h("div", { style: "opacity:0.6;margin-bottom:var(--s2)" }, "登录后查看历史会话"),
    h("button.chip-btn", { onclick: () => openAuthModal(() => navigate(current())) }, "登录或注册"),
  ]));
}

function guestModelPill(els) {
  els.topbarPill.textContent = "访客模式";
  els.topbarPill.style.color = "var(--text-faint)";
  els.topbarPill.title = "登录后可发送消息";
}

/* ---------- composer ---------- */
function composer() {
  return h("div.composer-wrap", null, [
    h("div.composer", null, [
      h("textarea.composer__input#composerInput", {
        rows: "1",
        placeholder: "给 Agent 下达任务…",
        "aria-label": "消息内容",
      }),
      h("div.composer__bar", null, [
        h("div.composer__left", null, [
          h("span.composer__hint-inline", null, "Enter 发送 · Shift+Enter 换行"),
        ]),
        h("div.composer__right", null, [
          h("button.send-btn#sendBtn", {
            disabled: true, "aria-label": "发送", title: "发送 (Enter)",
          }, null, [icon("send", 16)]),
        ]),
      ]),
    ]),
    h("div.composer__hint", null, "Agent 会自主规划并调用工具，破坏性操作会请求确认"),
  ]);
}

function wireComposer(els) {
  const { composerInput: input, sendBtn, autopilotToggle: ap } = els;

  function grow() {
    input.style.height = "auto";
    input.style.height = Math.min(input.scrollHeight, 200) + "px";
    updateComposerState(els);
  }

  input.addEventListener("input", grow);
  sendBtn.addEventListener("click", () => {
    if (getState().running) stopRun(els);
    else send(els);
  });

  input.addEventListener("keydown", (e) => {
    // 输入法组合期间不拦截回车
    if (e.isComposing || e.keyCode === 229) return;
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      if (getState().running) return;
      send(els);
      return;
    }
    if (e.key === "n" && (e.metaKey || e.ctrlKey)) {
      e.preventDefault();
      newSession(els);
    }
    if (e.key === "Escape" && getState().running) {
      e.preventDefault();
      stopRun(els);
    }
  });

  ap.classList.add("is-on");
  ap.addEventListener("click", () => {
    ap.classList.toggle("is-on");
    setState({ autopoilt: ap.classList.contains("is-on") });
    updatePill(els);
  });

  grow();
}

function updateComposerState(els) {
  const running = getState().running;
  const empty = els.composerInput.value.trim() === "";
  els.sendBtn.disabled = !running && empty;
  els.sendBtn.classList.toggle("is-stop", running);
  els.sendBtn.title = running ? "停止生成 (Esc)" : "发送 (Enter)";
  els.sendBtn.setAttribute("aria-label", running ? "停止生成" : "发送");

  const iconName = running ? "stop" : "send";
  if (els.sendBtn.dataset.icon !== iconName) {
    els.sendBtn.dataset.icon = iconName;
    clear(els.sendBtn);
    els.sendBtn.appendChild(icon(iconName, 16));
  }
}

function wireSidebar(els) {
  els.newSessionBtn.addEventListener("click", () => newSession(els));
  els.search.addEventListener("input", () => {
    const q = els.search.value.toLowerCase();
    els.sessionList.querySelectorAll(".session-item").forEach((item) => {
      const title = item.querySelector(".session-item__title").textContent.toLowerCase();
      item.style.display = title.includes(q) ? "" : "none";
    });
  });
}

/* 代码块 / 整条回答复制：事件委托 */
function wireCopyDelegation(chatInner) {
  chatInner.addEventListener("click", async (e) => {
    const codeBtn = e.target.closest(".code-block__copy");
    if (codeBtn) {
      const block = codeBtn.closest(".code-block");
      const code = block?.querySelector("pre")?.textContent || "";
      try {
        await navigator.clipboard.writeText(code);
        codeBtn.textContent = "已复制";
        setTimeout(() => { codeBtn.textContent = "复制"; }, 1200);
      } catch { toast("复制失败", "error"); }
      return;
    }

    const msgBtn = e.target.closest("[data-copy-msg]");
    if (msgBtn) {
      const msg = msgBtn.closest(".msg");
      const text = msg?.querySelector(".msg__main")?.textContent || "";
      try {
        await navigator.clipboard.writeText(text);
        toast("回答已复制", "ok");
      } catch { toast("复制失败", "error"); }
    }
  });
}

/* ---------- sessions ---------- */
async function refreshSessions() {
  try {
    const sessions = await listSessions();
    setState({ sessions });
  } catch (err) { toast(err.message, "error"); }
}

function renderSessionList(els) {
  const { sessions, activeSessionId } = getState();
  clear(els.sessionList);
  if (sessions.length === 0) {
    els.sessionList.appendChild(h("div.state", { style: "padding:var(--s6) var(--s2);font-size:0.78rem" }, "暂无会话"));
    return;
  }
  let lastGroup = null;
  for (const s of sessions) {
    const g = dayGroup(s.update_at || s.create_at);
    if (g !== lastGroup) {
      els.sessionList.appendChild(h("div.session-group", null, g));
      lastGroup = g;
    }
    els.sessionList.appendChild(sessionItem(s, s.id === activeSessionId, els));
  }
}

function sessionItem(s, active, els) {
  const del = h("button.session-item__del", { title: "删除会话", onclick: async (e) => {
    e.stopPropagation();
    if (!confirm(`删除会话「${s.title}」？`)) return;
    try {
      await deleteSession(s.id);
      if (getState().activeSessionId === s.id) newSession(els);
      await refreshSessions();
    } catch (err) { toast(err.message, "error"); }
  } }, null, [icon("trash", 14)]);

  const item = h(`div.session-item${active ? ".is-active" : ""}`, { dataset: { id: s.id } }, [
    h("span.session-item__dot"),
    h("span.session-item__title", null, s.title || "新会话"),
    del,
  ]);
  item.addEventListener("click", () => selectSession(els, s.id));
  return item;
}

/* ---------- selection / new ---------- */
function newSession(els) {
  if (getState().running) stopRun(els);
  setState({ activeSessionId: null });
  clear(els.chatInner);
  showWelcome(els);
  els.topbarTitle.textContent = "新会话";
  updatePill(els);
  renderSessionList(els);
  els.composerInput.focus();
}

async function selectSession(els, sessionId) {
  if (getState().running) {
    toast("请先停止当前运行", "error");
    return;
  }
  setState({ activeSessionId: sessionId });
  renderSessionList(els);
  clear(els.chatInner);
  els.chatInner.appendChild(h("div.state", null, [h("div.spinner"), "加载消息…"]));
  try {
    const msgs = await listMessages(sessionId);
    clear(els.chatInner);
    if (msgs.length === 0) {
      showWelcome(els);
    } else {
      renderHistory(els, msgs);
    }
    const s = getState().sessions.find((x) => x.id === sessionId);
    els.topbarTitle.textContent = s?.title || "会话";
    scrollToBottom(els.chat, true);
  } catch (err) {
    clear(els.chatInner);
    els.chatInner.appendChild(h("div.state", null, esc(err.message)));
    toast(err.message, "error");
  }
}

/**
 * 历史消息：连续的 assistant / tool 行合并成同一个 Agent 消息块，
 * 与实时流式的「文本段 + 工具轨迹」结构保持一致。
 */
function renderHistory(els, msgs) {
  let asst = null;
  const flush = () => { if (asst) { finishAssistant(asst); asst = null; } };

  for (const m of msgs) {
    if (m.role === "user") {
      flush();
      appendUser(els, m.content || "");
      continue;
    }
    if (m.role !== "assistant" && m.role !== "tool") continue;
    if (!asst) asst = appendAssistant(els);

    if (m.role === "assistant") {
      if (m.content) addBody(asst, m.content, false);
      let toolCalls = [];
      try { toolCalls = JSON.parse(m.tool_calls_json || "[]"); } catch {}
      for (const tc of toolCalls) {
        const trace = appendToolTrace(asst, tc, true);
        if (tc.id) asst._traceById.set(tc.id, trace);
      }
    } else {
      let payload = {};
      try { payload = JSON.parse(m.tool_results_json || "{}"); } catch {}
      const trace = payload.tool_call_id ? asst._traceById.get(payload.tool_call_id) : null;
      if (trace) markTraceResult(trace, m.content, true);
    }
  }
  flush();
}

/* ---------- welcome ---------- */
function showWelcome(els) {
  clear(els.chatInner);
  els.chatInner.appendChild(h("div.hero", null, [
    h("div.hero__mark", null, "TD"),
    h("h1.hero__title", null, "今天想做什么？"),
    h("p.hero__sub", null, "通用 Agent 会通过已连接的 MCP server 与内置工具箱自主完成任务 —— 写博文、整理文件、汇总 PR，一个 run 内从 draft 到 publish。"),
    h("div.hero__capabilities", null, [
      h("span.hero__cap", null, [h("span.hero__cap-dot"), "MCP 工具"]),
      h("span.hero__cap", null, [h("span.hero__cap-dot"), "多轮规划"]),
      h("span.hero__cap", null, [h("span.hero__cap-dot"), "流式输出"]),
    ]),
    h("div.prompts", null, PROMPTS.map((p) =>
      h("button.prompt-card", { onclick: () => {
        els.composerInput.value = p.prompt;
        els.composerInput.dispatchEvent(new Event("input"));
        els.composerInput.focus();
      } }, [
        h("div.prompt-card__icon", null, p.icon),
        h("div.prompt-card__title", null, p.title),
        h("div.prompt-card__desc", null, p.desc),
      ])
    )),
  ]));
}

/* ---------- message DOM ---------- */
function appendUser(els, text) {
  const m = h("div.msg.msg--user", null, [
    h("div.msg__bubble", { html: md(text) }),
  ]);
  els.chatInner.appendChild(m);
  scrollToBottom(els.chat);
  return m;
}

function appendAssistant(els) {
  const main = h("div.msg__main");
  const status = h("div.msg__status", { hidden: true });
  main.appendChild(status);

  const m = h("div.msg.msg--assistant", null, [
    h("div.msg__avatar", { title: "TokenDance Agent" }, "TD"),
    main,
  ]);
  m._main = main;
  m._status = status;
  m._body = null;
  m._text = "";
  m._traceById = new Map();
  m._actions = h("div.msg__actions", null, [
    h("button.msg__action", { "data-copy-msg": "", title: "复制回答" }, [
      icon("copy", 13), "复制",
    ]),
  ]);
  els.chatInner.appendChild(m);
  scrollToBottom(els.chat);
  return m;
}

/** 追加一个文本段（一次助手消息可能被工具调用切成多段） */
function addBody(asst, initialText = "", streaming = true) {
  const body = h(`div.msg__body${streaming ? ".is-streaming" : ""}`);
  body._text = initialText;
  body._renderer = makeRenderer(body);
  if (initialText) body._renderer.renderNow();
  asst._main.appendChild(body);
  asst._body = body;
  asst._text += initialText;
  return body;
}

/** 文本段渲染器：节流重绘 markdown，流式期间不逐 token 重排 */
function makeRenderer(el) {
  let timer = 0;
  let lastPaint = 0;

  const paint = () => {
    timer = 0;
    lastPaint = performance.now();
    el.innerHTML = md(el._text);
  };

  return {
    schedule() {
      if (timer) return;
      const wait = Math.max(0, RENDER_INTERVAL - (performance.now() - lastPaint));
      timer = setTimeout(paint, wait);
    },
    flush() {
      if (timer) { clearTimeout(timer); timer = 0; }
      paint();
    },
    renderNow: paint,
  };
}

/** 工具轨迹：可折叠卡片，完成后显示耗时 */
function appendToolTrace(asst, tc, replay = false) {
  const argsStr = tc.args ? JSON.stringify(tc.args, null, 2) : "";
  const name = tc.name || "tool";

  const status = h("span.tool-trace__status", null, "运行中");
  const meta = h("span.tool-trace__meta");
  const chevron = h("span.tool-trace__chevron", { html: iconSvg("chevron", 14) });

  const head = h("button.tool-trace__head", {
    type: "button",
    onclick: () => trace.classList.toggle("is-open"),
  }, [
    h("span.tool-trace__icon", { html: iconSvg("wrench", 13) }),
    h("span.tool-trace__name", null, name),
    status,
    meta,
    chevron,
  ]);

  const body = h("div.tool-trace__body");
  if (argsStr) {
    body.appendChild(h("div.tool-trace__label", null, "参数"));
    body.appendChild(h("pre.tool-trace__code", null, argsStr));
  }

  const trace = h("div.tool-trace", null, [head, body]);
  trace._status = status;
  trace._meta = meta;
  trace._body = body;
  trace._startedAt = replay ? null : performance.now();
  trace._hasResult = false;

  asst._body?.classList.remove("is-streaming");
  asst._body = null;
  asst._main.appendChild(trace);
  if (tc.id) asst._traceById.set(tc.id, trace);
  scrollToBottom(asst._main.closest(".chat"));
  return trace;
}

function markTraceResult(trace, content, ok) {
  if (trace._startedAt !== null) {
    trace._meta.textContent = formatMs(Math.max(0, performance.now() - trace._startedAt));
  }
  trace._status.textContent = ok ? "完成" : "失败";
  trace._status.className = `tool-trace__status ${ok ? "is-ok" : "is-err"}`;
  trace.classList.toggle("is-error", !ok);

  if (trace._hasResult) return;
  trace._hasResult = true;
  trace._body.appendChild(h("div.tool-trace__label", null, "结果"));
  trace._body.appendChild(h("pre.tool-trace__code", null, String(content ?? "").slice(0, 6000)));
  if (!ok) trace.classList.add("is-open");
}

function formatMs(ms) {
  if (ms < 1000) return `${Math.round(ms)}ms`;
  return `${(ms / 1000).toFixed(1)}s`;
}

/* ---------- status ---------- */
function setStatus(asst, text) {
  const el = asst._status;
  if (!text) {
    el.hidden = true;
    clear(el);
    return;
  }
  el.hidden = false;
  clear(el);
  el.appendChild(h("span.dot-pulse"));
  el.appendChild(document.createTextNode(text));
}

/* ---------- scroll ---------- */
function isNearBottom(el, pad = 140) {
  return el.scrollHeight - el.scrollTop - el.clientHeight < pad;
}

function scrollToBottom(el, force = false) {
  if (!el) return;
  if (force || isNearBottom(el)) el.scrollTop = el.scrollHeight;
}

/* ---------- send + SSE ---------- */
async function send(els) {
  const text = els.composerInput.value.trim();
  if (!text || getState().running) return;
  if (!isLoggedIn()) {
    openAuthModal(() => navigate(current()));
    return;
  }
  const wasNew = getState().activeSessionId === null;

  els.chatInner.querySelector(".hero")?.remove();

  appendUser(els, text);
  const asst = appendAssistant(els);
  setStatus(asst, "正在思考");

  els.composerInput.value = "";
  els.composerInput.style.height = "auto";
  setState({ running: true });
  updateComposerState(els);

  const controller = new AbortController();
  _abort = controller;

  try {
    const res = await agentRun({
      message: text,
      session_id: getState().activeSessionId,
      autopoilt: getState().autopoilt,
      signal: controller.signal,
    });

    await streamSSE(res, {
      token: (data) => {
        const chunk = data?.content || "";
        if (!chunk) return;
        if (!asst._body) addBody(asst);
        asst._body._text += chunk;
        asst._text += chunk;
        asst._body._renderer.schedule();
        if (asst._status.hidden === false) setStatus(asst, null);
        scrollToBottom(els.chat);
      },
      tool_call: (data) => {
        setStatus(asst, `调用 ${data.name || "工具"}`);
        appendToolTrace(asst, data);
      },
      tool_result: (data) => {
        const trace = asst._traceById.get(data.tool_call_id);
        if (trace) markTraceResult(trace, data.content, true);
        setStatus(asst, null);
        scrollToBottom(els.chat);
      },
      error: (data) => {
        toast(data?.message || "运行出错", "error");
      },
      done: async () => {
        finishAssistant(asst);
        if (wasNew) {
          try {
            const sessions = await listSessions(1, 0);
            if (sessions[0]) {
              setState({ activeSessionId: sessions[0].id });
              els.topbarTitle.textContent = sessions[0].title || "新会话";
            }
          } catch {}
        }
        await refreshSessions();
      },
    });

    finishAssistant(asst);
  } catch (err) {
    if (err?.name === "AbortError") {
      stopAssistant(asst);
    } else {
      stopAssistant(asst, err?.message || "运行失败");
      toast(err?.message || "运行失败", "error");
    }
  } finally {
    _abort = null;
    setState({ running: false });
    updateComposerState(els);
    scrollToBottom(els.chat);
  }
}

function stopRun(els) {
  if (_abort) _abort.abort();
  updateComposerState(els);
}

function finishAssistant(asst) {
  if (asst._finished) return;
  asst._finished = true;
  setStatus(asst, null);
  for (const body of asst._main.querySelectorAll(".msg__body")) {
    body.classList.remove("is-streaming");
    body._renderer?.flush();
  }
  // 移除没有内容的尾部文本段
  if (asst._body && !asst._body._text.trim()) asst._body.remove();
  asst._body = null;
  if (!asst._actions.isConnected) asst._main.appendChild(asst._actions);
}

function stopAssistant(asst, errorMessage) {
  if (asst._finished) return;
  asst._finished = true;
  setStatus(asst, null);
  for (const body of asst._main.querySelectorAll(".msg__body")) {
    body.classList.remove("is-streaming");
    body._renderer?.flush();
  }
  if (errorMessage) {
    asst._main.appendChild(h("div.msg__error", null, [
      h("span", { html: iconSvg("alert", 14) }),
      h("span", null, errorMessage),
    ]));
  } else {
    asst._main.appendChild(h("div.msg__note", null, "已停止生成"));
  }
  asst._body = null;
}

/* ---------- helpers ---------- */
function updatePill(els) {
  const on = getState().autopoilt;
  if (els.topbarPill.dataset.configured === "1") {
    els.topbarPill.textContent = `${els.topbarPill.dataset.model || ""} · ${on ? "autopilot" : "manual"}`;
  } else {
    els.topbarPill.textContent = on ? "autopilot" : "manual";
  }
}

async function loadModelPill(els) {
  try {
    const acc = await getAccount();
    els.topbarPill.dataset.configured = "1";
    els.topbarPill.dataset.model = acc.model;
    updatePill(els);
  } catch {
    els.topbarPill.textContent = "未配置模型";
    els.topbarPill.style.color = "var(--warn)";
    els.topbarPill.style.cursor = "pointer";
    els.topbarPill.title = "前往「模型配置」配置 LLM";
    els.topbarPill.onclick = () => navigate("/account");
  }
}
