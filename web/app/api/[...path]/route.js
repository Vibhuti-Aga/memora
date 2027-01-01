import { NextResponse } from "next/server";
async function proxy(req, { params }) {
  const { path } = await params;
  if (
    !path.every((p) => /^[\w.-]+$/.test(p) && !p.startsWith(".")) ||
    ![
      "auth",
      "documents",
      "reminders",
      "graph",
      "chat",
      "calendar",
      "memory",
      "ontology",
      "voice",
    ].includes(path[0])
  )
    return new Response(null, { status: 404 });
  if (
    req.headers.get("x-memora") !== "web" ||
    (req.headers.has("origin") &&
      !["https://", "http://"].some(
        (protocol) =>
          req.headers.get("origin") === protocol + req.headers.get("host"),
      ))
  )
    return new Response(null, { status: 403 });
  const endpoint = path.join("/");
  const headers = {};
  const token = req.cookies.get("memora")?.value;
  if (token) headers.authorization = "Bearer " + token;
  if (req.headers.has("content-type"))
    headers["content-type"] = req.headers.get("content-type");
  const base = process.env.MEMORA_API || "http://127.0.0.1:8000";
  let upstream;
  try {
    upstream = await fetch(base + "/" + endpoint + req.nextUrl.search, {
      method: req.method,
      headers,
      body: req.body,
      duplex: "half",
      cache: "no-store",
      redirect: "error",
    });
  } catch {
    return NextResponse.json(
      { detail: "Cannot reach Memora. Check the API service." },
      { status: 502 },
    );
  }
  const login =
    upstream.ok && ["auth/login", "auth/register"].includes(endpoint);
  const response = login
    ? NextResponse.json({ ok: true })
    : new NextResponse(upstream.body, {
        status: upstream.status,
        headers: {
          "Content-Type": upstream.headers.get("content-type") || "application/json",
          ...(upstream.headers.has("content-disposition")
            ? { "Content-Disposition": upstream.headers.get("content-disposition") }
            : {}),
          "X-Content-Type-Options": "nosniff",
        },
      });
  response.headers.set("Cache-Control", "private, no-store");
  if (login)
    response.cookies.set("memora", (await upstream.json()).token, {
      httpOnly: true,
      sameSite: "strict",
      secure: req.nextUrl.protocol === "https:",
      path: "/",
    });
  if (endpoint === "auth/logout" || upstream.status === 401)
    response.cookies.delete("memora");
  return response;
}
export { proxy as GET, proxy as POST, proxy as PATCH, proxy as DELETE };
