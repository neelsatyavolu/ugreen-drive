// Consent page for the Claude connector. Allow/Deny is a plain form POST and
// the drive answers with a 303 to Claude, so page script never sees the code.

const $ = (id) => document.getElementById(id);
const requestId = new URLSearchParams(location.search).get("request") || "";
const LOOPBACK = new Set(["localhost", "127.0.0.1"]);

function applyTheme() {
  // Saved "light"/"dark" wins; otherwise follow prefers-color-scheme.
  let mode = null;
  try {
    mode = localStorage.getItem("ifd-theme");
  } catch {
    mode = null;
  }
  const light = mode === "light" || mode === "dark"
    ? mode === "light"
    : Boolean(window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches);
  document.documentElement.classList.toggle("light", light);
}

function show(id) {
  for (const section of ["mcp-loading", "mcp-signin", "mcp-consent", "mcp-error"]) {
    $(section).hidden = section !== id;
  }
}

function fail(message) {
  $("mcp-error-text").textContent = message;
  show("mcp-error");
}

async function refresh() {
  let me;
  let request;
  try {
    const [meRes, requestRes] = await Promise.all([
      fetch("/api/me", { credentials: "same-origin" }),
      fetch(`/api/mcp/request?request=${encodeURIComponent(requestId)}`, { credentials: "same-origin" }),
    ]);
    if (requestRes.status === 404) {
      fail("This request expired. Go back to Claude and connect again.");
      return;
    }
    if (!meRes.ok || !requestRes.ok) throw new Error("unavailable");
    [me, request] = await Promise.all([meRes.json(), requestRes.json()]);
  } catch {
    fail("Couldn't reach the drive. Check your connection and reload this page.");
    return;
  }
  if (!me.authenticated) {
    show("mcp-signin");
    return;
  }
  $("mcp-user").textContent = me.nas_username;
  $("mcp-host").textContent = request.host;
  $("mcp-local").hidden = !LOOPBACK.has(request.host);
  $("mcp-change").hidden = !request.can_change;
  $("mcp-request").value = requestId;
  show("mcp-consent");
}

applyTheme();
$("mcp-consent").addEventListener("submit", () => {
  // Prevent double submits; the browser still sends the clicked button's value.
  setTimeout(() => {
    for (const button of $("mcp-consent").querySelectorAll("button")) button.disabled = true;
  });
});
// Signing in may happen in another tab; re-check when this one is shown again.
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && !$("mcp-signin").hidden) refresh();
});
refresh();
