// POST + Server-Sent Events reader. EventSource only supports GET, so we read the
// response body stream ourselves and split it into "event:/data:" blocks.
const BASE = import.meta.env.VITE_API_URL || "http://127.0.0.1:8000";

export async function streamChat(body, { onMeta, onToken, onDone, onError, signal }) {
  let res;
  try {
    res = await fetch(`${BASE}/chat/stream`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal,
    });
  } catch (err) {
    if (err.name !== "AbortError") onError?.("Could not reach the server.");
    return;
  }
  if (!res.ok) {
    let detail = "Error getting response.";
    try {
      const data = await res.json();
      if (typeof data.detail === "string") detail = data.detail;
    } catch {
      /* not JSON */
    }
    onError?.(detail);
    return;
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let sep;
      while ((sep = buffer.indexOf("\n\n")) !== -1) {
        const block = buffer.slice(0, sep);
        buffer = buffer.slice(sep + 2);
        let event = "message";
        let data = "";
        for (const line of block.split("\n")) {
          if (line.startsWith("event: ")) event = line.slice(7);
          else if (line.startsWith("data: ")) data += line.slice(6);
        }
        const payload = data ? JSON.parse(data) : {};
        if (event === "meta") onMeta?.(payload);
        else if (event === "token") onToken?.(payload.t);
        else if (event === "done") onDone?.(payload);
        else if (event === "error") onError?.(payload.detail);
      }
    }
  } catch (err) {
    if (err.name !== "AbortError") onError?.("The connection was interrupted.");
  }
}
