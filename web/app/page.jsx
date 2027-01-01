"use client";
import { useEffect, useState } from "react";
import {
  ArrowRight,
  Eye,
  EyeOff,
  LockKeyhole,
  UserRound,
  LogOut,
  PenLine,
  MessagesSquare,
  FolderOpen,
  Bell,
  Network,
  Brain,
  ClipboardCheck,
  Plus,
  ShieldCheck,
  X,
} from "lucide-react";
import { api, Field, values, useAction, Notice } from "./ui";
import { Brand, Art } from "./art";
import Chat from "./chat";
import Documents from "./documents";
import Graph from "./graph";
import Reminders from "./reminders";
import { Memory, Review } from "./records";
const views = {
  Chat: [MessagesSquare, Chat],
  Documents: [FolderOpen, Documents],
  Reminders: [Bell, Reminders],
  Graph: [Network, Graph],
  Memory: [Brain, Memory],
  Review: [ClipboardCheck, Review],
};
function Auth({ user, finish }) {
  const [create, mode] = useState(false),
    [show, reveal] = useState(false),
    { busy, error, run } = useAction();
  function submit(e) {
    const f = values(e);
    run(async () => {
      if (user) {
        await api("auth/me", "PATCH", { display_name: f.name.trim() });
      } else {
        if (create && f.password !== f.confirm)
          throw Error("Passwords do not match.");
        await api(create ? "auth/register" : "auth/login", "POST", {
          username: f.username.trim(),
          password: f.password,
        });
      }
      finish(await api("auth/me"), create && !user);
    });
  }
  return (
    <main className="auth">
      <section className="visual">
        <Brand />
        <Art />
        <div className="tagline">
          <h1>
            Your second <em>brain.</em>
          </h1>
          <p>Capture ideas. Connect knowledge. Remember more.</p>
        </div>
      </section>
      <section className="access">
        <form className="stack" onSubmit={submit} key={String(create) + !!user}>
          <div className="mobileBrand">
            <Brand />
          </div>
          <div>
            <h1>
              {user
                ? "What should we call you"
                : create
                  ? "Create account"
                  : "Welcome back"}
              <em>{user ? "?" : "."}</em>
            </h1>
            <p>
              {user
                ? "We’ll use this name for new personal notes."
                : create
                  ? "Start your private knowledge workspace."
                  : "Sign in to your Memora workspace."}
            </p>
          </div>
          {user ? (
            <Field
              label="Preferred name"
              name="name"
              required
              maxLength={100}
              defaultValue={user.display_name || ""}
            />
          ) : (
            <>
              <label>
                Username
                <div className="inputIcon">
                  <UserRound />
                  <input
                    name="username"
                    required
                    minLength={3}
                    maxLength={40}
                    autoComplete="username"
                    placeholder="Enter your username"
                  />
                </div>
              </label>
              <label>
                Password
                <div className="inputIcon">
                  <LockKeyhole />
                  <input
                    type={show ? "text" : "password"}
                    name="password"
                    autoComplete={create ? "new-password" : "current-password"}
                    required
                    minLength={create ? 8 : 1}
                    maxLength={256}
                    placeholder="Enter your password"
                  />
                  <button
                    type="button"
                    aria-label="Toggle password visibility"
                    onClick={() => reveal(!show)}
                  >
                    {show ? <EyeOff /> : <Eye />}
                  </button>
                </div>
              </label>
              {create && (
                <>
                  <Field
                    label="Confirm password"
                    name="confirm"
                    type="password"
                    required
                    autoComplete="new-password"
                  />
                  <p>
                    Use 3–40 letters, numbers, dots, underscores or hyphens for
                    your username and at least 8 characters for your password.
                  </p>
                </>
              )}
            </>
          )}
          <Notice error={error} />
          <button className="primary" disabled={busy}>
            {busy
              ? "Please wait…"
              : user
                ? "Continue"
                : create
                  ? "Create account"
                  : "Sign in"}
            <ArrowRight />
          </button>
          <div className="text-center">
            {user ? (
              <button
                type="button"
                className="link"
                onClick={() => finish(user)}
              >
                {user.display_name ? "Cancel" : "Skip for now"}
              </button>
            ) : process.env.NEXT_PUBLIC_DISABLE_REGISTRATION === "1" ? null : (
              <p>
                {create ? "Already have an account?" : "Don’t have an account?"}{" "}
                <button
                  className="link"
                  type="button"
                  onClick={() => {
                    mode(!create);
                    reveal(false);
                  }}
                >
                  {create ? "Sign in" : "Create account"}
                </button>
              </p>
            )}
          </div>
        </form>
        <small>
          <ShieldCheck />
          Private knowledge assistant
        </small>
      </section>
    </main>
  );
}
export default function App() {
  const [user, set] = useState(),
    [edit, editing] = useState(false),
    [page, go] = useState("Chat"),
    [profile, toggle] = useState(false),
    [capture, add] = useState(false),
    [failure, fail] = useState("");
  useEffect(() => {
    api("auth/me")
      .then(set)
      .catch((e) => {
        if (!e.message.includes("Sign in")) fail(e.message);
        set(null);
      });
  }, []);
  function finish(u, e = false) {
    editing(e);
    set(u);
  }
  if (user === undefined)
    return (
      <div className="grid min-h-screen place-items-center">
        <Brand />
      </div>
    );
  if (!user || edit)
    return (
      <>
        {failure && <Notice error={failure} />}
        <Auth user={user} finish={finish} />
      </>
    );
  const name = user.display_name || user.username;
  const Current = views[page][1];
  function nav(p, c = false) {
    toggle(false);
    go(p);
    add(c);
    window.scrollTo(0, 0);
  }
  return (
    <div className="shell">
      <aside>
        <Brand />
        <button
          className="primary capture"
          onClick={() => nav("Documents", true)}
        >
          <Plus />
          Add note
        </button>
        <nav>
          {Object.entries(views).map(([k, [Icon]]) => (
            <button
              key={k}
              onClick={() => nav(k)}
              aria-current={page === k ? "page" : undefined}
            >
              <Icon />
              {k}
            </button>
          ))}
        </nav>
        <button
          className="person"
          aria-label="Account"
          onClick={() => toggle(!profile)}
        >
          <b>{name[0].toUpperCase()}</b>
          <span>
            {name}
            <small>@{user.username}</small>
          </span>
        </button>
      </aside>
      {profile && (
        <div className="profile card stack">
          <div className="row justify-between">
            @{user.username}
            <button onClick={() => toggle(false)}>
              <X />
            </button>
          </div>
          <button
            onClick={() => {
              toggle(false);
              editing(true);
            }}
          >
            <PenLine />
            Edit name
          </button>
          <button
            onClick={async () => {
              try {
                await api("auth/logout", "POST");
                location.replace("/");
              } catch (e) {
                alert(e.message);
              }
            }}
          >
            <LogOut />
            Sign out
          </button>
        </div>
      )}
      <main className="workspace">
        <header>
          <h2>
            {{
              Graph: "Knowledge graph",
              Memory: "Long-term memory",
              Review: "Relation review",
            }[page] || page}
          </h2>
          <button
            className="mobileAdd primary"
            onClick={() => nav("Documents", true)}
          >
            <Plus />
            Add note
          </button>
        </header>
        <div className="content">
          <div hidden={page !== "Chat"}>
            <Chat active={page === "Chat"} user={user} nav={nav} />
          </div>
          {page !== "Chat" && (
            <Current user={user} nav={nav} capture={capture} add={add} />
          )}
        </div>
      </main>
    </div>
  );
}
