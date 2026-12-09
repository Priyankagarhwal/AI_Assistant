import { useCallback, useEffect, useRef, useState } from "react";
import { MessageSquare, Pencil, Plus, Send, Square, Trash2 } from "lucide-react";
import api, { errorMessage } from "../api/axios";
import { streamChat } from "../api/stream";
import Message from "../components/chat/Message";

const STARTERS = [
  "Summarise the key points of these documents",
  "What are the important dates and deadlines?",
  "List the rules I must follow, with page numbers",
  "Explain the main topic as if I am new to it",
];

export default function Chat() {
  const [workspaces, setWorkspaces] = useState([]);
  const [workspaceId, setWorkspaceId] = useState(() => localStorageGet("kh.workspace") || "");
  const [conversations, setConversations] = useState([]);
  const [conversationId, setConversationId] = useState(null);
  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState(null);
  const abortRef = useRef(null);
  const bottomRef = useRef(null);

  useEffect(() => {
    api.get("/workspace/").then((r) => setWorkspaces(r.data));
  }, []);

  const loadConversations = useCallback(async (ws) => {
    if (!ws) return;
    const r = await api.get("/conversations/", { params: { workspace_id: ws } });
    setConversations(r.data);
  }, []);

  useEffect(() => {
    if (!workspaceId) return;
    let cancelled = false; // ignore a response for a workspace that is no longer selected
    api.get("/conversations/", { params: { workspace_id: workspaceId } }).then((r) => {
      if (!cancelled) setConversations(r.data);
    });
    return () => { cancelled = true; };
  }, [workspaceId]);

  const selectWorkspace = (ws) => {
    if (busy) return;
    localStorageSet("kh.workspace", ws);
    setWorkspaceId(ws);
    setConversations([]);
    setConversationId(null);
    setMessages([]);
  };

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages]);

  const openConversation = async (id) => {
    if (busy) return;
    const r = await api.get(`/conversations/${id}`);
    setConversationId(id);
    setMessages(r.data.messages);
  };

  const newChat = () => {
    if (busy) return;
    setConversationId(null);
    setMessages([]);
  };

  const removeConversation = async (id) => {
    await api.delete(`/conversations/${id}`);
    if (id === conversationId) newChat();
    loadConversations(workspaceId);
  };

  const rename = async (id, title) => {
    setEditing(null);
    if (!title.trim()) return;
    await api.patch(`/conversations/${id}`, { title: title.trim() });
    loadConversations(workspaceId);
  };

  const send = async (question, { regenerate = false } = {}) => {
    const q = question.trim();
    if (!workspaceId || !q || busy) return;
    setInput("");
    setBusy(true);
    const controller = new AbortController();
    abortRef.current = controller;

    setMessages((prev) => {
      const base = regenerate ? prev.slice(0, -2) : prev;
      return [...base, { role: "user", content: q }, { role: "assistant", content: "", streaming: true }];
    });
    const patchLast = (fn) =>
      setMessages((prev) => [...prev.slice(0, -1), { ...prev[prev.length - 1], ...fn(prev[prev.length - 1]) }]);

    let newId = conversationId;
    await streamChat(
      { workspace_id: workspaceId, question: q, conversation_id: conversationId, regenerate },
      {
        signal: controller.signal,
        onMeta: (meta) => {
          newId = meta.conversation_id;
          setConversationId(meta.conversation_id);
        },
        onToken: (t) => patchLast((m) => ({ content: m.content + t })),
        onDone: (d) =>
          patchLast(() => ({
            streaming: false,
            content: d.answer,
            sources: d.sources,
            grounded: d.grounded,
            cached: d.cached,
            message_id: d.message_id,
            latency_ms: d.timings?.total_ms,
          })),
        onError: (detail) => patchLast(() => ({ streaming: false, error: true, content: detail })),
      },
    );

    if (controller.signal.aborted) {
      // Server keeps the partial answer; reload so ids and sources are in sync.
      patchLast((m) => ({ streaming: false, content: m.content + " _(stopped)_" }));
      if (newId) setTimeout(() => openConversation(newId), 400);
    }
    abortRef.current = null;
    setBusy(false);
    loadConversations(workspaceId);
  };

  const feedback = async (m, value, comment = null) => {
    try {
      await api.post(`/messages/${m.message_id}/feedback`, { value, comment });
      setMessages((prev) =>
        prev.map((x) => (x.message_id === m.message_id ? { ...x, feedback: value || null } : x)),
      );
    } catch (err) {
      alertError(errorMessage(err));
    }
  };

  const lastUser = [...messages].reverse().find((m) => m.role === "user");

  return (
    <div className="flex h-[calc(100vh-8.5rem)] gap-4">
      {/* Conversation list */}
      <aside className="flex w-64 shrink-0 flex-col rounded-xl bg-white p-3 shadow">
        <select
          className="w-full rounded-lg border p-2 text-sm focus:outline-none focus:ring-2 focus:ring-slate-300"
          value={workspaceId}
          onChange={(e) => selectWorkspace(e.target.value)}
        >
          <option value="">Select workspace</option>
          {workspaces.map((ws) => (
            <option key={ws.workspace_id} value={ws.workspace_id}>{ws.name}</option>
          ))}
        </select>
        <button
          onClick={newChat}
          disabled={!workspaceId}
          className="mt-3 flex items-center justify-center gap-2 rounded-lg border border-dashed py-2 text-sm text-slate-600 hover:bg-slate-50 disabled:opacity-40"
        >
          <Plus size={16} /> New chat
        </button>
        <div className="mt-3 flex-1 space-y-1 overflow-y-auto">
          {conversations.map((c) => (
            <div
              key={c.conversation_id}
              className={`group flex items-center gap-2 rounded-lg px-2 py-2 text-sm cursor-pointer ${
                c.conversation_id === conversationId ? "bg-slate-100 font-medium" : "hover:bg-slate-50"
              }`}
              onClick={() => openConversation(c.conversation_id)}
            >
              <MessageSquare size={14} className="shrink-0 text-slate-400" />
              {editing === c.conversation_id ? (
                <input
                  autoFocus
                  defaultValue={c.title}
                  onClick={(e) => e.stopPropagation()}
                  onBlur={(e) => rename(c.conversation_id, e.target.value)}
                  onKeyDown={(e) => e.key === "Enter" && e.currentTarget.blur()}
                  className="min-w-0 flex-1 rounded border px-1 text-sm"
                />
              ) : (
                <span className="min-w-0 flex-1 truncate">{c.title}</span>
              )}
              <button
                onClick={(e) => { e.stopPropagation(); setEditing(c.conversation_id); }}
                className="hidden text-slate-400 hover:text-slate-700 group-hover:block"
                title="Rename"
              >
                <Pencil size={13} />
              </button>
              <button
                onClick={(e) => { e.stopPropagation(); removeConversation(c.conversation_id); }}
                className="hidden text-slate-400 hover:text-red-600 group-hover:block"
                title="Delete"
              >
                <Trash2 size={13} />
              </button>
            </div>
          ))}
          {workspaceId && conversations.length === 0 && (
            <p className="px-2 pt-4 text-xs text-slate-400">No chats yet.</p>
          )}
        </div>
      </aside>

      {/* Chat panel */}
      <section className="flex min-w-0 flex-1 flex-col rounded-xl bg-slate-50 shadow">
        <div className="flex-1 space-y-5 overflow-y-auto p-6">
          {messages.length === 0 && (
            <div className="mx-auto mt-16 max-w-xl text-center">
              <h2 className="text-2xl font-semibold text-slate-800">Ask your documents anything</h2>
              <p className="mt-2 text-sm text-slate-500">
                Answers come only from the PDFs in this workspace, with page-level citations.
              </p>
              {workspaceId && (
                <div className="mt-6 grid grid-cols-2 gap-2">
                  {STARTERS.map((s) => (
                    <button
                      key={s}
                      onClick={() => send(s)}
                      className="rounded-xl border bg-white p-3 text-left text-xs text-slate-600 hover:bg-slate-100"
                    >
                      {s}
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}
          {messages.map((m, i) => (
            <Message
              key={m.message_id || i}
              m={m}
              busy={busy}
              isLast={i === messages.length - 1}
              onFeedback={feedback}
              onRegenerate={() => lastUser && send(lastUser.content, { regenerate: true })}
            />
          ))}
          <div ref={bottomRef} />
        </div>

        <form
          className="flex items-end gap-2 border-t bg-white p-3 rounded-b-xl"
          onSubmit={(e) => { e.preventDefault(); send(input); }}
        >
          <textarea
            rows={1}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(input); }
            }}
            placeholder={workspaceId ? "Ask a question... (Shift+Enter for a new line)" : "Select a workspace first"}
            disabled={!workspaceId}
            className="max-h-40 flex-1 resize-none rounded-lg border p-3 text-sm focus:outline-none focus:ring-2 focus:ring-slate-300"
          />
          {busy ? (
            <button
              type="button"
              onClick={() => abortRef.current?.abort()}
              className="flex h-11 w-11 items-center justify-center rounded-lg bg-slate-200 text-slate-700 hover:bg-slate-300"
              title="Stop"
            >
              <Square size={16} />
            </button>
          ) : (
            <button
              type="submit"
              disabled={!workspaceId || !input.trim()}
              className="flex h-11 w-11 items-center justify-center rounded-lg bg-slate-900 text-white hover:bg-slate-700 disabled:opacity-40"
              title="Send"
            >
              <Send size={16} />
            </button>
          )}
        </form>
      </section>
    </div>
  );
}

function localStorageGet(key) {
  try { return localStorage.getItem(key); } catch { return null; }
}

function localStorageSet(key, value) {
  try { localStorage.setItem(key, value || ""); } catch { /* storage unavailable */ }
}

function alertError(msg) {
  console.error(msg);
}
