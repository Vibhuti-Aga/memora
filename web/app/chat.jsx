import { useState, useEffect, useRef } from "react";
import Markdown from "react-markdown";
import gfm from "remark-gfm";
import {
  ArrowUp,
  SlidersHorizontal,
  SquarePen,
  Mic,
  FileText,
  Network,
} from "lucide-react";
import { Art } from "./art";
import { api, useAction, useData, Source, Notice, Json, Field } from "./ui";
function Filter({ label, options, selected, set }) {
  return (
    <details>
      <summary>
        {label} · {selected.length}
      </summary>
      {options.map(([id, name]) => (
        <label className="row" key={id}>
          <input
            type="checkbox"
            checked={selected.includes(id)}
            onChange={(e) =>
              set(
                e.target.checked
                  ? [...selected, id]
                  : selected.filter((x) => x !== id),
              )
            }
          />
          {name}
        </label>
      ))}
      {!options.length && <p>No options yet</p>}
    </details>
  );
}
export default function Chat({ user, nav, active }) {
  const [docs = [], _, err] = useData(active ? "documents" : null),
    [messages, update] = useState([]),
    [query, write] = useState(""),
    [filters, set] = useState({ doc_types: [], tags: [], document_ids: [] }),
    [open, toggle] = useState(false),
    [dates, enable] = useState(false);
  const { run, busy, error } = useAction(),
    end = useRef(null),
    thread = useRef(null);
  function change(id) {
    thread.current = id;
    history.replaceState(null, "", id ? "/?thread=" + id : "/");
  }
  useEffect(() => {
    const id = new URLSearchParams(location.search).get("thread");
    if (id && /^[a-f0-9-]+$/i.test(id))
      run(async () => {
        const r = await api("chat/" + id);
        thread.current = r.thread_id;
        update(r.messages || []);
      });
  }, []);
  useEffect(() => {
    if (messages.length) end.current?.scrollIntoView({ block: "nearest" });
  }, [messages]);
  function ask(e) {
    e.preventDefault();
    if (!query.trim()) return;
    run(async () => {
      const result = await api("chat", "POST", {
        query,
        filters: {
          ...filters,
          ...(!dates && { date_from: null, date_to: null }),
        },
        ...(thread.current && { thread_id: thread.current }),
      });
      change(result.thread_id);
      update([
        ...messages,
        { role: "user", content: query },
        { ...result, role: "assistant", content: result.answer },
      ]);
      write("");
    });
  }
  const unique = (a) => [...new Set(a)].sort().map((t) => [t, t]);
  return (
    <div className="chat stack">
      <div className="row justify-between">
        <button
          disabled={busy}
          onClick={() => {
            change(null);
            update([]);
            write("");
          }}
        >
          <SquarePen />
          New conversation
        </button>
        <button onClick={() => toggle(!open)} aria-pressed={open}>
          <SlidersHorizontal />
          Filters
        </button>
      </div>
      {open && (
        <div className="card stack">
          {[
            [
              "doc_types",
              "Document types",
              unique(docs.map((d) => d.doc_type)),
            ],
            [
              "tags",
              "Tags (any)",
              unique(docs.flatMap((d) => d.metadata.tags || [])),
            ],
            ["document_ids", "Documents", docs.map((d) => [d.id, d.title])],
          ].map(([k, label, opts]) => (
            <Filter
              key={k}
              label={label}
              options={opts}
              selected={filters[k]}
              set={(v) => set({ ...filters, [k]: v })}
            />
          ))}
          <label className="row">
            <input
              type="checkbox"
              checked={dates}
              onChange={(e) => enable(e.target.checked)}
            />
            Filter by document date
          </label>
          {dates && (
            <div className="pair">
              {["date_from", "date_to"].map((k) => (
                <Field
                  key={k}
                  label={k === "date_from" ? "From" : "To"}
                  type="date"
                  value={filters[k] || ""}
                  onChange={(e) =>
                    set({ ...filters, [k]: e.target.value || null })
                  }
                />
              ))}
            </div>
          )}
        </div>
      )}
      {!messages.length && !open && (
        <div className="hero">
          <Art />
          <h1>
            Hello, <em>{user.display_name || user.username}</em>
          </h1>
          <p>What would you like to remember?</p>
        </div>
      )}
      {messages.map((m, i) => (
        <div className={"message " + m.role} key={i}>
          <strong>{m.role === "user" ? "You" : "Memora"}</strong>
          <Markdown remarkPlugins={[gfm]} disallowedElements={["img"]}>
            {m.content}
          </Markdown>
          {m.role === "assistant" && (
            <>
              {m.insufficient_context && (
                <p>
                  {m.citations?.length
                    ? "Partial answer. Some details may be missing."
                    : "No source passages were cited."}
                </p>
              )}
              {m.citations?.map((c, j) => (
                <Source item={c} key={j} prefix={"[" + (j + 1) + "] "} />
              ))}
              <Json label="Critique trace" data={m.critique_trace || []} />
            </>
          )}
        </div>
      ))}
      <Notice error={error || err} />
      <form onSubmit={ask} className="composer row">
        <textarea
          aria-label="Ask a question"
          rows={2}
          disabled={busy}
          value={query}
          onChange={(e) => write(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing)
              ask(e);
          }}
          placeholder={
            busy
              ? "Looking through your notes…"
              : "Ask Memora about your documents…"
          }
        />
        <button
          className="primary"
          disabled={busy || !query.trim()}
          aria-label="Ask"
        >
          <ArrowUp />
        </button>
      </form>
      {!messages.length && (
        <div className="row justify-center">
          <button onClick={() => nav("Documents", true)}>
            <FileText />
            New note
          </button>
          <button onClick={() => nav("Documents", "Voice note")}>
            <Mic />
            Voice note
          </button>
          <button onClick={() => nav("Graph")}>
            <Network />
            Explore graph
          </button>
        </div>
      )}
      <div ref={end} />
    </div>
  );
}
