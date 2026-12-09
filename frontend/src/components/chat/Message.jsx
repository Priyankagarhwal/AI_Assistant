import { useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import rehypeKatex from "rehype-katex";
import "katex/dist/katex.min.css";
import { AlertTriangle, Check, Copy, RotateCcw, ThumbsDown, ThumbsUp, Zap } from "lucide-react";

// "[1][2]" in the answer -> markdown links "#cite-1" that render as clickable chips.
// Prepare model output for rendering:
//  * \[...\] and \(...\) LaTeX delimiters -> $$...$$ / $...$ (what remark-math reads)
//  * 【1】 (some models' citation style) -> [1]
//  * [1] -> link "#cite-1", rendered as a clickable chip
function prepare(text) {
  return (text || "")
    .replace(/\\\[([\s\S]+?)\\\]/g, (_, m) => `\n$$${m}$$\n`)
    .replace(/\\\(([\s\S]+?)\\\)/g, (_, m) => `$${m}$`)
    .replace(/【\s*(\d+)[^】]*】/g, "[$1]")
    .replace(/\[(\d+)\](?!\()/g, "[$1](#cite-$1)");
}

function SourceCard({ s, active }) {
  return (
    <div
      id={`src-${s.id}`}
      className={`rounded-lg border p-3 text-xs transition ${
        active ? "border-indigo-400 bg-indigo-50" : "border-slate-200 bg-white"
      } ${s.cited ? "" : "opacity-60"}`}
    >
      <div className="flex items-center justify-between gap-2">
        <span className="font-semibold text-slate-700">
          [{s.id}] {s.filename} · p. {s.page}
        </span>
        <span className="text-slate-400 whitespace-nowrap">
          {s.rerank_score != null && `rerank ${s.rerank_score}`}
          {s.rerank_score == null && s.dense_score != null && `cos ${s.dense_score}`}
          {s.bm25_rank != null && ` · bm25 #${s.bm25_rank}`}
        </span>
      </div>
      <p className="mt-1 text-slate-600 line-clamp-4">{s.snippet}</p>
    </div>
  );
}

export default function Message({ m, isLast, busy, onFeedback, onRegenerate }) {
  const [activeSource, setActiveSource] = useState(null);
  const [showAll, setShowAll] = useState(false);
  const [copied, setCopied] = useState(false);
  const [askComment, setAskComment] = useState(false);
  const [comment, setComment] = useState("");

  if (m.role === "user") {
    return (
      <div className="flex justify-end">
        <div className="max-w-2xl rounded-2xl rounded-br-sm bg-slate-900 px-4 py-3 text-sm text-white whitespace-pre-wrap">
          {m.content}
        </div>
      </div>
    );
  }

  const sources = m.sources || [];
  const cited = sources.filter((s) => s.cited);
  const visible = showAll ? sources : cited;

  const copy = async () => {
    await navigator.clipboard.writeText(m.content.replace(/\[(\d+)\]/g, ""));
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };

  return (
    <div className="flex justify-start">
      <div className="w-full max-w-3xl">
        <div
          className={`rounded-2xl rounded-bl-sm px-4 py-3 text-sm ${
            m.error ? "bg-red-50 text-red-700" : "bg-white text-slate-800 shadow-sm"
          }`}
        >
          {m.error ? (
            m.content
          ) : (
            <div className="prose prose-sm max-w-none prose-slate">
              <ReactMarkdown
                remarkPlugins={[remarkGfm, remarkMath]}
                rehypePlugins={[rehypeKatex]}
                components={{
                  a({ href, children }) {
                    if (href?.startsWith("#cite-")) {
                      const id = Number(href.slice(6));
                      return (
                        <button
                          type="button"
                          onClick={() => setActiveSource(activeSource === id ? null : id)}
                          className="mx-0.5 inline-flex h-5 min-w-5 items-center justify-center rounded bg-indigo-100 px-1 text-[11px] font-semibold text-indigo-700 align-super hover:bg-indigo-200"
                        >
                          {id}
                        </button>
                      );
                    }
                    return <a href={href} target="_blank" rel="noreferrer">{children}</a>;
                  },
                }}
              >
                {prepare(m.content) + (m.streaming ? " ▍" : "")}
              </ReactMarkdown>
            </div>
          )}
        </div>

        {!m.streaming && !m.error && (
          <>
            <div className="mt-1.5 flex flex-wrap items-center gap-2 px-1 text-xs text-slate-400">
              {m.cached && (
                <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 text-emerald-700">
                  <Zap size={12} /> Verified answer
                </span>
              )}
              {m.grounded === false && (
                <span className="inline-flex items-center gap-1 rounded-full bg-amber-50 px-2 py-0.5 text-amber-700">
                  <AlertTriangle size={12} /> No citations, verify this answer
                </span>
              )}
              {m.latency_ms != null && <span>{(m.latency_ms / 1000).toFixed(1)}s</span>}
              {m.message_id && (
                <>
                  <button onClick={copy} className="hover:text-slate-700" title="Copy">
                    {copied ? <Check size={14} /> : <Copy size={14} />}
                  </button>
                  <button
                    onClick={() => onFeedback(m, m.feedback === 1 ? 0 : 1)}
                    className={m.feedback === 1 ? "text-emerald-600" : "hover:text-slate-700"}
                    title="Helpful: reuse this answer for similar questions"
                  >
                    <ThumbsUp size={14} />
                  </button>
                  <button
                    onClick={() => (m.feedback === -1 ? onFeedback(m, 0) : setAskComment(true))}
                    className={m.feedback === -1 ? "text-red-600" : "hover:text-slate-700"}
                    title="Not helpful"
                  >
                    <ThumbsDown size={14} />
                  </button>
                  {isLast && (
                    <button onClick={onRegenerate} disabled={busy} className="hover:text-slate-700 disabled:opacity-40" title="Regenerate">
                      <RotateCcw size={14} />
                    </button>
                  )}
                </>
              )}
            </div>

            {askComment && (
              <form
                className="mt-2 flex gap-2 px-1"
                onSubmit={(e) => {
                  e.preventDefault();
                  onFeedback(m, -1, comment.trim() || null);
                  setAskComment(false);
                  setComment("");
                }}
              >
                <input
                  autoFocus
                  value={comment}
                  onChange={(e) => setComment(e.target.value)}
                  placeholder="What was wrong? (optional)"
                  className="flex-1 rounded-lg border px-3 py-1.5 text-xs focus:outline-none focus:ring-2 focus:ring-slate-300"
                />
                <button className="rounded-lg bg-slate-900 px-3 text-xs text-white">Send</button>
                <button type="button" onClick={() => setAskComment(false)} className="text-xs text-slate-500">
                  Cancel
                </button>
              </form>
            )}

            {sources.length > 0 && (
              <div className="mt-2 space-y-2 px-1">
                <div className="flex items-center gap-3 text-xs text-slate-500">
                  <span>{cited.length} cited source{cited.length === 1 ? "" : "s"}</span>
                  {sources.length > cited.length && (
                    <button onClick={() => setShowAll(!showAll)} className="underline hover:text-slate-700">
                      {showAll ? "Hide" : "Show"} all {sources.length} retrieved
                    </button>
                  )}
                </div>
                {visible.length > 0 && (
                  <div className="grid gap-2 md:grid-cols-2">
                    {visible.map((s) => (
                      <SourceCard key={s.id} s={s} active={activeSource === s.id} />
                    ))}
                  </div>
                )}
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
}
