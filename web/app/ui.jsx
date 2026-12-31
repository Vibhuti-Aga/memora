import { useState, useEffect, useCallback } from "react";
import { RefreshCw } from "lucide-react";
export async function api(path, method = "GET", body) {
  const form = body instanceof FormData;
  const r = await fetch("/api/" + path, {
    method,
    headers: {
      "x-memora": "web",
      ...(!form && body ? { "Content-Type": "application/json" } : {}),
    },
    body: form ? body : JSON.stringify(body),
    cache: "no-store",
  });
  if (r.status === 204) return null;
  if (r.status === 401 && !path.startsWith("auth/")) location.reload();
  const data = await r
    .json()
    .catch(() => ({ detail: "Unexpected server response" }));
  if (!r.ok)
    throw Error(
      Array.isArray(data.detail)
        ? data.detail.map((e) => e.msg).join(", ")
        : data.detail || "Request failed",
    );
  return data;
}
export function useData(path, interval = 0) {
  const [state, set] = useState({}),
    [v, refresh] = useState(0);
  const reload = useCallback(() => refresh((x) => x + 1), []);
  useEffect(() => {
    if (!path) return;
    let live = true,
      timer;
    async function load() {
      try {
        const data = await api(path);
        if (live) set({ path, data });
      } catch (e) {
        if (live) set({ path, error: e.message });
      }
      if (live && interval) timer = setTimeout(load, interval);
    }
    load();
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [path, v, interval]);
  return [
    state.path === path ? state.data : undefined,
    reload,
    state.path === path ? state.error : null,
  ];
}
export function useAction() {
  const [busy, set] = useState(false),
    [error, fail] = useState("");
  async function run(fn) {
    if (busy) return;
    fail("");
    set(true);
    try {
      await fn();
    } catch (e) {
      fail(e.message);
    } finally {
      set(false);
    }
  }
  return { busy, run, error };
}
export function Notice({ error }) {
  return error ? (
    <p role="alert" className="error">
      {error}
    </p>
  ) : null;
}
export function Refresh({ onClick, label = "Refresh" }) {
  return (
    <button onClick={onClick} title={label}>
      <RefreshCw />
      {label}
    </button>
  );
}
export function Tabs({ items, value, set }) {
  return (
    <div className="tabs">
      {items.map((i) => (
        <button
          key={i}
          aria-pressed={value === i}
          onClick={() => set(i)}
          type="button"
        >
          {i}
        </button>
      ))}
    </div>
  );
}
export function Json({ data, label }) {
  return (
    <details>
      <summary>{label}</summary>
      <pre>{JSON.stringify(data, null, 2)}</pre>
    </details>
  );
}
export function Field({ label, ...props }) {
  return (
    <label>
      {label}
      <input {...props} />
    </label>
  );
}
export function Select({ label, options, ...props }) {
  return (
    <label>
      {label}
      <select {...props}>
        {options.map((o) =>
          Array.isArray(o) ? (
            <option key={o[0]} value={o[0]}>
              {o[1]}
            </option>
          ) : (
            <option key={o}>{o}</option>
          ),
        )}
      </select>
    </label>
  );
}
export function Empty({ children }) {
  return <div className="empty">{children}</div>;
}
export function values(e) {
  e.preventDefault();
  return Object.fromEntries(new FormData(e.currentTarget));
}
export function Source({ item, prefix }) {
  return (
    <details>
      <summary>
        {prefix}
        {item.title} · {item.page || item.heading || item.original_filename}
      </summary>
      <p className="whitespace-pre-wrap">{item.text}</p>
    </details>
  );
}
