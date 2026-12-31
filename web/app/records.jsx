import { useState } from "react";
import {
  api,
  useData,
  useAction,
  Notice,
  Field,
  Select,
  Empty,
  Json,
  values,
} from "./ui";
export function Memory() {
  const [items = [], reload, err] = useData("memory"),
    [ontology, , issue] = useData("ontology"),
    [report, set] = useState(),
    [saved, save] = useState(""),
    { run, busy, error } = useAction();
  return (
    <div className="stack">
      <button
        className="primary self-start"
        disabled={busy}
        onClick={() =>
          run(async () => {
            set(await api("memory/consolidate", "POST", {}));
            reload();
          })
        }
      >
        {busy ? "Working…" : "Consolidate from documents"}
      </button>
      <Notice error={error || err || issue} />
      {report && <Json data={report} label="Consolidation report" />}
      {!items.length && <Empty>No memories yet</Empty>}
      {items.map((m) => (
        <details className="card" key={m.id}>
          <summary>{m.content}</summary>
          <form
            className="stack"
            onSubmit={(e) => {
              const f = values(e);
              run(async () => {
                await api("memory/" + m.id, "PATCH", {
                  ...f,
                  is_active: !!f.is_active,
                });
                save(m.id);
                reload();
              });
            }}
          >
            <label>
              Content
              <textarea required name="content" defaultValue={m.content} />
            </label>
            <Select
              label="Category"
              options={ontology?.memory_categories || [m.category]}
              defaultValue={m.category}
              name="category"
              key={!!ontology}
            />
            <label className="row">
              <input
                type="checkbox"
                name="is_active"
                defaultChecked={m.is_active}
              />
              Active
            </label>
            <p>Sources · {m.source_chunk_ids.join(", ")}</p>
            <div className="row">
              <button disabled={busy}>Save</button>
              <button
                className="danger"
                type="button"
                disabled={busy}
                onClick={() =>
                  confirm("Delete this memory?") &&
                  run(async () => {
                    await api("memory/" + m.id, "DELETE");
                    reload();
                  })
                }
              >
                Delete
              </button>
              {saved === m.id && "Saved"}
            </div>
          </form>
        </details>
      ))}
    </div>
  );
}
function Proposal({ m, reload }) {
  const [status, set] = useState(
      ["future", "historical"].includes(m.temporal_status)
        ? m.temporal_status
        : "current",
    ),
    { busy, error, run } = useAction();
  return (
    <form
      className="stack card"
      onSubmit={(e) => {
        const f = values(e);
        run(async () => {
          await api("graph/reviews/" + m.id, "PATCH", {
            status,
            valid_from: f.start || null,
            valid_to: f.end || null,
          });
          reload();
        });
      }}
    >
      <h3>
        {m.source_entity_id} → <em>{m.relation_type}</em> → {m.target_entity_id}
      </h3>
      <blockquote>{m.quote}</blockquote>
      <p>
        Document {m.document_id} · chunk {m.chunk_id}
      </p>
      {m.proposal && (
        <p>
          Proposed {m.proposal.operation} · {m.proposal.assertion_type} ·
          Confidence {m.proposal.confidence}
        </p>
      )}
      <Select
        label="Status"
        options={Object.entries({
          current: "Ongoing",
          historical: "Ended",
          future: "Planned",
          rejected: "Reject",
        })}
        value={status}
        onChange={(e) => set(e.target.value)}
      />
      <Field
        type="date"
        label="Valid from"
        name="start"
        defaultValue={m.valid_from || ""}
      />
      {status === "historical" && (
        <Field
          type="date"
          label="Valid to"
          name="end"
          required
          defaultValue={m.valid_to || ""}
        />
      )}
      <Notice error={error} />
      <button className="primary" disabled={busy}>
        Save review
      </button>
    </form>
  );
}
export function Review() {
  const [items, reload, error] = useData("graph/reviews");
  return (
    <div className="stack">
      <Notice error={error} />
      {items?.length === 0 && <Empty>No pending relation reviews</Empty>}
      {items?.map((m) => (
        <Proposal key={m.id} m={m} reload={reload} />
      ))}
    </div>
  );
}
