import { useState } from "react";
import { CalendarDays, Check } from "lucide-react";
import {
  api,
  useData,
  useAction,
  values,
  Notice,
  Refresh,
  Tabs,
  Select,
  Field,
  Empty,
} from "./ui";
const labels = {
  pending: "Pending",
  in_progress: "In progress",
  completed: "Completed",
  cancelled: "Dismissed",
};
function Task({ t, connected, reload }) {
  const { busy, error, run } = useAction(),
    path = "reminders/" + t.id,
    done = t.status === "completed",
    active = !done && t.status !== "cancelled";
  const when = t.due || t.scheduled || "",
    date = when.slice(0, 10),
    clock = when.slice(11, 16) || "09:00";
  const days = Math.round(
    (Date.parse(date) -
      Date.parse(new Date(Date.now() + 19800000).toISOString().slice(0, 10))) /
      86400000,
  );
  function status(s) {
    run(async () => {
      await api(path, "PATCH", { status: s });
      reload();
    });
  }
  function publish(e) {
    const f = values(e);
    run(async () => {
      await api(path + "/calendar", "POST", {
        start: f.day + "T" + f.clock + ":00+05:30",
      });
      reload();
    });
  }
  return (
    <div className="card stack">
      <div className="row justify-between">
        <label className="row flex-1">
          <input
            type="checkbox"
            disabled={busy}
            checked={done}
            onChange={() => status(done ? "pending" : "completed")}
          />
          <h3 className={done ? "line-through text-zinc-400" : ""}>
            {t.title}
          </h3>
        </label>
        <Select
          label=""
          aria-label="Task status"
          disabled={busy}
          value={t.status}
          options={Object.entries(labels)}
          onChange={(e) => status(e.target.value)}
        />
      </div>
      <p>
        {t.due ? "Due " + t.due.replace("T", " ") : "No deadline"}
        {active &&
          t.due &&
          " · " +
            (days < 0
              ? "Overdue"
              : days === 0
                ? "Today"
                : "in " + days + " days")}
      </p>
      {t.scheduled && (
        <div className="row">
          <CalendarDays />
          {t.scheduled.slice(0, 16).replace("T", " ")} IST
          {!active && <p>The alert is still scheduled.</p>}
          {connected && (
            <button
              className="danger"
              disabled={busy}
              onClick={() =>
                confirm("Remove this Google Calendar event?") &&
                run(async () => {
                  await api(path + "/calendar", "POST");
                  reload();
                })
              }
            >
              Remove Calendar event
            </button>
          )}
        </div>
      )}
      {active && connected && (
        <details>
          <summary>
            {t.scheduled ? "Reschedule event" : "Add to Google Calendar"}
          </summary>
          <form className="stack" onSubmit={publish}>
            <p>
              Private 15-minute event with a popup 10 minutes before. All times
              in IST.
            </p>
            <div className="pair">
              <Field
                label="Date"
                type="date"
                name="day"
                defaultValue={date}
                required
              />
              <Field
                label="Time"
                name="clock"
                type="time"
                defaultValue={clock}
                required
              />
            </div>
            <button className="primary" disabled={busy}>
              {t.scheduled ? "Confirm and update" : "Confirm and create"}
            </button>
          </form>
        </details>
      )}
      <details>
        <summary>Activity and source notes</summary>
        {t.history
          .slice()
          .reverse()
          .map((h, i) => (
            <blockquote key={i}>
              <p>
                {h.at.slice(0, 16).replace("T", " ")} · {labels[h.status]}
              </p>
              {h.evidence ? (
                <>
                  {h.note} · {h.reference.slice(0, 10)}
                  <p>{h.evidence}</p>
                </>
              ) : h.calendar ? (
                "Calendar · " + h.calendar
              ) : (
                "Updated manually"
              )}
            </blockquote>
          ))}
      </details>
      <Notice error={error} />
    </div>
  );
}
export default function Reminders() {
  const [view, set] = useState("Overview"),
    [url, link] = useState(""),
    [data, refresh, a] = useData("reminders", 15000),
    [cal, check, b] = useData("calendar"),
    { busy, error, run } = useAction();
  const tasks = data?.tasks || [],
    done = tasks.filter((t) => t.status === "completed").length,
    total = tasks.filter((t) => t.status !== "cancelled").length;
  function reload() {
    refresh();
    check();
  }
  return (
    <div className="stack">
      <div className="row justify-between">
        <Refresh onClick={reload} label="Refresh reminders" />
        {cal?.connected ? (
          <button
            disabled={busy}
            onClick={() =>
              confirm("Disconnect Calendar? Existing events will remain.") &&
              run(async () => {
                await api("calendar", "DELETE");
                link("");
                reload();
              })
            }
          >
            <Check />
            Disconnect Calendar
          </button>
        ) : cal?.configured ? (
          <button
            disabled={busy}
            onClick={() =>
              run(async () => link((await api("calendar/connect", "POST")).url))
            }
          >
            <CalendarDays />
            Connect Google Calendar
          </button>
        ) : (
          cal && <p>Calendar setup incomplete</p>
        )}
      </div>
      {!cal?.connected && url && (
        <div className="card">
          <a href={url} className="link" target="_blank" rel="noreferrer">
            Continue to Google ↗
          </a>
          <p>After approval return here and refresh reminders.</p>
        </div>
      )}
      <Notice error={error || a || b} />
      {!!total && (
        <div className="card stack">
          <h3>
            {done} of {total} tasks completed ·{" "}
            {Math.round((done / total) * 100)}%
          </h3>
          <progress value={done} max={total} />
        </div>
      )}
      {data?.scans.map((s) => (
        <div className="row" key={s.id}>
          {s.reminder_scan === "failed" ? "Scan failed" : "Scanning"} ·{" "}
          {s.title}
          <button
            disabled={busy}
            onClick={() =>
              run(async () => {
                await api("reminders/scan/" + s.id, "POST");
                reload();
              })
            }
          >
            {s.reminder_scan === "failed" ? "Retry" : "Resume if interrupted"}
          </button>
        </div>
      ))}
      <Tabs
        items={["Overview", "Open", "Completed", "Dismissed"]}
        value={view}
        set={set}
      />
      {!tasks.length && <Empty>Save a note to discover reminders.</Empty>}
      {tasks
        .filter((t) =>
          view === "Overview"
            ? t.status !== "cancelled"
            : view === "Open"
              ? ["pending", "in_progress"].includes(t.status)
              : labels[t.status] === view,
        )
        .map((t) => (
          <Task
            key={t.id + t.history.length}
            t={t}
            connected={cal?.connected}
            reload={refresh}
          />
        ))}
    </div>
  );
}
