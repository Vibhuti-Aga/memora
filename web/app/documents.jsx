import { useState, useRef, useEffect } from "react";
import { Mic, Square, Plus, FileText, Trash2 } from "lucide-react";
import {
  api,
  useAction,
  useData,
  values,
  Refresh,
  Tabs,
  Notice,
  Field,
  Json,
  Empty,
} from "./ui";
function Voice({ text, set, run, busy }) {
  const [file, choose] = useState(),
    [url, preview] = useState(),
    [recording, record] = useState(false),
    rec = useRef();
  useEffect(
    () => () => rec.current?.stream.getTracks().forEach((t) => t.stop()),
    [],
  );
  useEffect(() => {
    if (file) {
      const u = URL.createObjectURL(file);
      preview(u);
      return () => URL.revokeObjectURL(u);
    }
  }, [file]);
  async function start() {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    try {
      const r = (rec.current = new MediaRecorder(stream)),
        chunks = [];
      r.ondataavailable = (e) => chunks.push(e.data);
      r.onstop = () => {
        stream.getTracks().forEach((t) => t.stop());
        choose(
          new File(
            chunks,
            "recording." +
              (r.mimeType.includes("mp4")
                ? "mp4"
                : r.mimeType.includes("ogg")
                  ? "ogg"
                  : "webm"),
            { type: r.mimeType },
          ),
        );
        record(false);
      };
      r.start();
      record(true);
    } catch (e) {
      stream.getTracks().forEach((t) => t.stop());
      throw e;
    }
  }
  return (
    <>
      <p>
        Groq Whisper transcribes your audio. Only approved text is saved. Up to
        10 MiB.
      </p>
      <button
        type="button"
        onClick={() => (recording ? rec.current.stop() : run(start))}
      >
        {recording ? (
          <>
            <Square />
            Stop recording
          </>
        ) : (
          <>
            <Mic />
            Record your note
          </>
        )}
      </button>
      <Field
        label="Or upload audio"
        type="file"
        disabled={recording}
        accept=".wav,.mp3,.m4a,.ogg,.flac,.webm,.mp4,.mpeg,.mpga"
        onChange={(e) => choose(e.target.files[0])}
      />
      {file && <audio controls className="w-full" src={url} />}
      <button
        type="button"
        disabled={!file || busy || recording}
        onClick={() =>
          run(async () => {
            const fd = new FormData();
            fd.set("file", file);
            set((await api("voice/transcribe", "POST", fd)).text);
          })
        }
      >
        Transcribe
      </button>
      {text !== null && (
        <>
          <label>
            Review and edit transcript
            <textarea
              rows={6}
              value={text}
              required
              onChange={(e) => set(e.target.value)}
            />
          </label>
          <button type="button" onClick={() => set(null)}>
            Discard transcript
          </button>
        </>
      )}
    </>
  );
}
function Capture({ user, onSave, mode }) {
  const [tab, select] = useState(mode === "Voice note" ? mode : "Text note"),
    [draft, set] = useState(null),
    { busy, error, run } = useAction();
  const upload = tab === "Upload file",
    voice = tab === "Voice note";
  function submit(e) {
    const v = values(e),
      tags = v.tags
        .split(",")
        .map((x) => x.trim())
        .filter(Boolean);
    run(async () => {
      let result;
      if (upload) {
        const data = new FormData();
        for (const [k, value] of Object.entries(v))
          if (k !== "tags" && value) data.append(k, value);
        tags.forEach((t) => data.append("tags", t));
        result = await api("documents", "POST", data);
      } else
        result = await api("documents/text", "POST", {
          ...v,
          text: voice ? draft : v.text,
          doc_type: v.doc_type || "notes",
          tags: voice ? ["voice", ...tags] : tags,
          document_date: v.document_date || null,
          narrator: v.narrator || null,
        });
      onSave(result);
    });
  }
  return (
    <form className="card stack" onSubmit={submit}>
      <Tabs
        items={["Text note", "Upload file", "Voice note"]}
        value={tab}
        set={select}
      />
      <Field
        label="Narrator (optional)"
        name="narrator"
        placeholder={user.display_name || user.username}
      />
      <div key={tab} className="stack">
        {voice && <Voice text={draft} set={set} run={run} busy={busy} />}
        {upload && (
          <Field
            label="Markdown, text or PDF"
            name="file"
            required
            type="file"
            accept=".md,.txt,.pdf"
          />
        )}
        {(!voice || draft !== null) && (
          <>
            <Field
              label="Title"
              name="title"
              defaultValue={voice ? "Voice note" : ""}
            />
            {!upload && !voice && (
              <label>
                Document text
                <textarea
                  rows={6}
                  name="text"
                  placeholder="Write or paste your note…"
                  required
                />
              </label>
            )}
            <div className="pair">
              {!voice && (
                <Field
                  label="Document type"
                  name="doc_type"
                  defaultValue="notes"
                  required
                />
              )}
              <Field
                label="Document date (optional)"
                name="document_date"
                type="date"
              />
            </div>
            <Field label="Tags, comma separated" name="tags" />
            <button className="primary" disabled={busy}>
              {voice
                ? "Save voice note"
                : upload
                  ? "Ingest file"
                  : "Ingest text"}
            </button>
          </>
        )}
      </div>
      {busy && <p>Processing…</p>}
      <Notice error={error} />
    </form>
  );
}
function Scan({ doc }) {
  const [poll, set] = useState(4000),
    [data, , err] = useData("reminders", poll);
  const scan = data?.scans.find((s) => s.id === doc.id);
  useEffect(() => {
    if (data && !scan) set(0);
  }, [data, scan]);
  if (err) return <Notice error={err} />;
  if (!data || scan)
    return (
      <p>
        {scan?.reminder_scan === "failed"
          ? "Scan failed. Retry in Reminders."
          : "Checking for tasks…"}
      </p>
    );
  const tasks = data.tasks.filter((t) =>
    t.history.some((h) => h.document === doc.id),
  );
  return (
    <div>
      {tasks.length ? "Review in Reminders" : "No task updates"}
      {tasks.map((t) => (
        <p key={t.id}>
          {t.title} · {t.status} · {t.due || "No deadline"}
        </p>
      ))}
    </div>
  );
}
export default function Documents({ user, capture, add }) {
  const [docs = [], reload, err] = useData("documents", 12000),
    [saved, save] = useState(),
    { run, busy, error } = useAction();
  return (
    <div className="stack">
      <div className="row justify-between">
        <Refresh onClick={reload} label="Refresh document status" />
        <button onClick={() => add(!capture)}>
          {capture ? (
            "Close"
          ) : (
            <>
              <Plus />
              Add note
            </>
          )}
        </button>
      </div>
      {capture && (
        <Capture
          key={String(capture)}
          mode={capture}
          user={user}
          onSave={(d) => {
            save(d);
            add(false);
            reload();
          }}
        />
      )}
      {saved && (
        <div className="card stack">
          {saved.duplicate
            ? "Already stored. Use Re-sync to assign a narrator."
            : saved.title + " saved · Graph " + saved.graph_sync_status}
          {saved.graph_sync_error && <Notice error={saved.graph_sync_error} />}
          {saved.extraction_stats && (
            <Json label="Extraction stats" data={saved.extraction_stats} />
          )}
          {!saved.duplicate &&
            ["notes", "note", "journal", "diary"].includes(
              saved.doc_type.toLowerCase(),
            ) && <Scan doc={saved} key={saved.id} />}
        </div>
      )}
      <Notice error={error || err} />
      {!docs.length && !capture && (
        <Empty>Add a note, file or voice recording to get started.</Empty>
      )}
      {docs.map((d) => {
        const m = d.metadata || {},
          name = m.narrator_fallback ? "" : m.narrator;
        return (
          <form
            className="card stack"
            key={d.id}
            onSubmit={(e) => {
              const f = values(e);
              run(async () => {
                await api("documents/" + d.id + "/retry-sync", "POST", {
                  narrator: name || f.narrator || null,
                });
                reload();
              });
            }}
          >
            <div className="row">
              <FileText />
              <h3>{d.title}</h3>
              <span className="badge">{d.graph_sync_status}</span>
            </div>
            <p>
              {d.original_filename} · {d.doc_type} · {m.tags?.join(", ")}
            </p>
            <Notice
              error={
                d.graph_sync_error ||
                (m.graph_extraction?.memory_failed &&
                  "Memory consolidation failed. Re-sync to retry.")
              }
            />
            <Field
              key={name || "unset"}
              label="Narrator"
              name="narrator"
              disabled={!!name}
              defaultValue={name || ""}
              placeholder={m.narrator || user.username}
            />
            {m.graph_extraction && (
              <Json
                label="Extraction and memory counts"
                data={m.graph_extraction}
              />
            )}
            <div className="row">
              <button disabled={busy}>Re-sync</button>
              <button
                className="danger"
                type="button"
                disabled={busy}
                onClick={() =>
                  confirm(
                    "Delete document? Tasks and calendar events will remain.",
                  ) &&
                  run(async () => {
                    await api("documents/" + d.id, "DELETE");
                    reload();
                    save(null);
                  })
                }
              >
                <Trash2 />
                Delete
              </button>
            </div>
          </form>
        );
      })}
    </div>
  );
}
