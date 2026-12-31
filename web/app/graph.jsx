import { useEffect, useRef, useState } from "react";
import {
  api,
  useData,
  useAction,
  Select,
  Field,
  Source,
  Tabs,
  Notice,
  Empty,
  values,
} from "./ui";
function edgeText(e) {
  const p = e.properties || {};
  return (
    e.type +
    (p.evidence_count > 1 ? " (" + p.evidence_count + " evidence)" : "") +
    (p.valid_from || p.valid_to
      ? " " +
        (p.valid_from || "…") +
        " → " +
        (p.valid_to ||
          { future: "planned", historical: "ended", uncertain: "needs review" }[
            p.temporal_status
          ] ||
          "current")
      : "")
  );
}
function edgeQuote(e) {
  return e.properties?.quotes?.join("\n\n") || e.properties?.quote || "";
}
function MapView({ data, select }) {
  const host = useRef(),
    net = useRef();
  useEffect(() => {
    let live = true;
    import("vis-network/standalone").then(({ Network }) => {
      if (!live) return;
      const counts = new Map();
      const nodes = data.nodes.map((n) => ({
        id: n.id,
        label: n.name + "\n" + n.type,
      }));
      const edges = data.edges.map((e) => {
        const title = document.createElement("span");
        title.textContent = edgeQuote(e);
        const key = e.source + "|" + e.target,
          i = counts.get(key) || 0;
        counts.set(key, i + 1);
        return {
          from: e.source,
          to: e.target,
          label: edgeText(e),
          title,
          smooth: {
            enabled: true,
            type: i % 2 ? "curvedCCW" : "curvedCW",
            roundness: 0.16 + 0.12 * Math.floor(i / 2),
          },
        };
      });
      net.current = new Network(
        host.current,
        { nodes, edges },
        {
          interaction: { hover: true },
          nodes: {
            shape: "box",
            margin: 15,
            color: {
              background: "#212820",
              border: "#9ff54d",
              highlight: { background: "#32432a", border: "#d6ff9f" },
            },
            font: { color: "white", size: 16 },
          },
          edges: {
            arrows: "to",
            color: "#79946a",
            font: { color: "#e5f6d7", strokeColor: "#141618", strokeWidth: 5 },
          },
          physics: {
            solver: "repulsion",
            repulsion: { nodeDistance: 275, springLength: 240 },
          },
        },
      );
      net.current.on("selectNode", ({ nodes }) => select(nodes[0]));
    });
    return () => {
      live = false;
      net.current?.destroy();
    };
  }, [data, select]);
  return (
    <div className="graph">
      <div ref={host} className="h-full" />
      <div className="row absolute bottom-3 right-3">
        {[1.25, 0.8, 0].map((z) => (
          <button
            key={z}
            onClick={() => {
              const n = net.current;
              if (n) z ? n.moveTo({ scale: n.getScale() * z }) : n.fit();
            }}
          >
            {z === 0 ? "Fit" : z > 1 ? "+" : "−"}
          </button>
        ))}
      </div>
    </div>
  );
}
function Editor({ entity, nodes, edges, ontology, reload }) {
  const [tab, set] = useState("Edit entity"),
    { busy, error, run } = useAction();
  const edit = tab === "Edit entity",
    add = tab === "Add relationship";
  const opts = nodes.map((n) => [
    n.id,
    n.name + " (" + n.type + ") · " + n.id.slice(0, 8),
  ]);
  function submit(e) {
    const f = values(e);
    run(async () => {
      if (edit) await api("graph/entities/" + entity.id, "PATCH", f);
      else if (add) await api("graph/relations", "POST", f);
      else {
        const r = edges[f.index];
        if (
          !confirm(
            "Remove all matching relationships? Source documents stay unchanged.",
          )
        )
          return;
        await api("graph/relations", "DELETE", {
          source_entity_id: r.source,
          target_entity_id: r.target,
          relation_type: r.type,
        });
      }
      reload();
    });
  }
  return (
    <form className="card stack" onSubmit={submit}>
      <Tabs
        value={tab}
        set={set}
        items={["Edit entity", "Add relationship", "Remove relationship"]}
      />
      {edit ? (
        <>
          <Field
            label="Entity name"
            name="name"
            defaultValue={entity.name}
            required
          />
          <Select
            label="Entity type"
            name="entity_type"
            defaultValue={entity.type}
            options={[...new Set([...ontology.entity_types, entity.type])]}
          />
        </>
      ) : add ? (
        <>
          <Select
            label="From"
            name="source_entity_id"
            options={opts}
            defaultValue={entity.id}
          />
          <Select
            label="To"
            name="target_entity_id"
            options={opts}
            defaultValue={nodes.find((n) => n.id !== entity.id)?.id}
          />
          <Select
            label="Relationship"
            name="relation_type"
            options={ontology.relation_types}
          />
          <label>
            Evidence or note (optional)
            <textarea name="quote" />
          </label>
        </>
      ) : edges.length ? (
        <Select
          name="index"
          label="Relationship to remove"
          options={edges.map((e, i) => [
            i,
            nodes.find((n) => n.id === e.source)?.name +
              " → " +
              e.type +
              " → " +
              nodes.find((n) => n.id === e.target)?.name,
          ])}
        />
      ) : (
        <p>No relationships to remove</p>
      )}
      <Notice error={error} />
      <button
        className={edit || add ? "primary" : "danger"}
        disabled={busy || (!edit && !add && !edges.length)}
      >
        {edit ? "Save entity" : tab}
      </button>
    </form>
  );
}
export default function Graph() {
  const [docs = [], , a] = useData("documents"),
    [ontology, , b] = useData("ontology"),
    [type, filter] = useState(""),
    [doc, choose] = useState(""),
    [selected, select] = useState(""),
    [view, set] = useState("Graph");
  const params = new URLSearchParams();
  if (type) params.set("entity_type", type);
  if (doc) params.set("document_id", doc);
  const [data, reload, error] = useData("graph?" + params);
  const entity = data?.nodes.find((n) => n.id === selected) || data?.nodes[0];
  return (
    <div className="stack">
      <div className="pair">
        <Select
          label="Entity type"
          options={[["", "All types"], ...(ontology?.entity_types || [])]}
          value={type}
          onChange={(e) => filter(e.target.value)}
        />
        <Select
          label="Document"
          value={doc}
          onChange={(e) => choose(e.target.value)}
          options={[
            ["", "All documents"],
            ...docs.map((d) => [d.id, d.title + " · " + d.id.slice(0, 8)]),
          ]}
        />
      </div>
      <Notice error={a || b || error} />
      {data && (
        <>
          <div className="row justify-between">
            <p>
              {data.nodes.length} nodes · {data.edges.length} edges
            </p>
            <Tabs items={["Graph", "List"]} set={set} value={view} />
          </div>
          {!entity ? (
            <Empty>No entities for this selection</Empty>
          ) : (
            <>
              {view === "Graph" ? (
                <MapView data={data} select={select} />
              ) : (
                data.edges.map((e, i) => (
                  <div key={i} className="card">
                    {data.nodes.find((n) => n.id === e.source)?.name} →{" "}
                    <em>{edgeText(e)}</em> →{" "}
                    {data.nodes.find((n) => n.id === e.target)?.name}
                    <p>{edgeQuote(e)}</p>
                  </div>
                ))
              )}
              <Select
                label="Inspect entity"
                value={entity.id}
                options={data.nodes.map((n) => [n.id, n.name + " · " + n.type])}
                onChange={(e) => select(e.target.value)}
              />
              {entity.sources.map((s, i) => (
                <Source key={i} item={s} />
              ))}
              {ontology && (
                <Editor
                  key={entity.id + entity.name + entity.type}
                  entity={entity}
                  {...data}
                  ontology={ontology}
                  reload={reload}
                />
              )}
            </>
          )}
        </>
      )}
    </div>
  );
}
