/**
 * SSE over fetch —— EventSource 不支持自定义请求头，而 /api/agent/run 需要
 * Bearer token，所以用 fetch + ReadableStream 手动解析 text/event-stream。
 *
 * 协议（对齐 agents/runner.py 的 _sse_*）：
 *   event: token        data: {"content": "..."}
 *   event: tool_call    data: {"name","args","id"}
 *   event: tool_result  data: {"tool_call_id","name","content"}
 *   event: done         data: {}
 *
 * handler 是一个对象：{ token, tool_call, tool_result, done }，每个 (data) => void
 */
export async function streamSSE(response, handler) {
  if (!response.ok || !response.body) {
    let detail = `HTTP ${response.status}`;
    try {
      const text = await response.text();
      if (text) {
        try { detail = JSON.parse(text).detail ?? detail; }
        catch { detail = text; }
      }
    } catch { /* ignore */ }
    throw new Error(detail);
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let eventName = "message";
  let dataLines = [];

  const dispatch = () => {
    if (dataLines.length === 0) {
      eventName = "message";
      return;
    }
    const raw = dataLines.join("\n");
    let data = raw;
    if (raw) {
      try { data = JSON.parse(raw); } catch { /* 保留字符串 */ }
    }
    const fn = handler[eventName];
    if (typeof fn === "function") fn(data);
    eventName = "message";
    dataLines = [];
  };

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    let nl;
    while ((nl = buffer.indexOf("\n")) !== -1) {
      let line = buffer.slice(0, nl);
      buffer = buffer.slice(nl + 1);
      if (line.endsWith("\r")) line = line.slice(0, -1);

      // 空行 = 一个事件结束
      if (line === "") { dispatch(); continue; }
      if (line.startsWith(":")) continue; // 注释 / 心跳

      const colon = line.indexOf(":");
      const field = colon === -1 ? line : line.slice(0, colon);
      let payload = colon === -1 ? "" : line.slice(colon + 1);
      if (payload.startsWith(" ")) payload = payload.slice(1);

      if (field === "event") eventName = payload;
      else if (field === "data") dataLines.push(payload);
      // id / retry 本协议暂不使用
    }
  }

  // 服务端最后一条事件若没有以空行结尾，也要派发
  dispatch();
}
