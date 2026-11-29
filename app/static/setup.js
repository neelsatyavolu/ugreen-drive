/**
 * First-run setup for NAS administrators: name the drive, turn on remote access
 * with a Cloudflare Tunnel token (the drive runs cloudflared itself), and say how
 * other people get in. Opens on its own until it is finished or skipped; Settings
 * can open it again. Everything is saved through /api/admin/settings.
 */
import * as api from "./api.js?v=20261129-review";
import { ApiError } from "./api.js?v=20261129-review";
import { el, icon } from "./dom.js?v=20261129-review";

const STEPS = ["Name", "Away from home", "People", "Done"];
const TUNNEL_WAIT_MS = 30000;

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const message = (e, fallback) => (e instanceof ApiError ? e.message : fallback);

function labeled(label, input, hint) {
  return el("label", { class: "setup__field" }, [
    el("span", { class: "setup__label", text: label }),
    input,
    hint ? el("span", { class: "setup__hint", text: hint }) : null,
  ]);
}

function input(name, value = "", attrs = {}) {
  return el("input", { class: "field", name, value, autocomplete: "off", spellcheck: "false", autocapitalize: "off", ...attrs });
}

function link(href, text) {
  return el("a", { href, text, target: "_blank", rel: "noopener noreferrer" });
}

function addressRow(label, value) {
  return el("div", { class: "setup__row" }, [
    el("span", { class: "setup__row-label", text: label }),
    el("code", { class: "setup__row-value", text: value || "Not set" }),
  ]);
}

function tunnelLine(t) {
  if (!t.configured) return "Tunnel: not set up";
  if (!t.installed) return "Tunnel: cloudflared isn't in this image";
  if (t.connected) return "Tunnel: connected";
  if (t.running) return "Tunnel: connecting…";
  return `Tunnel: stopped${t.error ? ` · ${t.error}` : ""}`;
}

/**
 * Open the setup screen. `ui` = { toast, onDone(name) }.
 * Resolves once the screen is closed.
 */
export async function openSetup(ui) {
  let status;
  try {
    status = await api.getSetup();
  } catch (e) {
    ui.toast(message(e, "Couldn't load setup."), "error");
    return;
  }

  let step = 0;
  let remote = Boolean(status.tunnel.configured || status.public_base_url.startsWith("https://"));
  const name = input("drive_name", status.drive_name === "Drive" ? "" : status.drive_name, { placeholder: "Drive", maxlength: "40" });
  const token = input("tunnel_token", "", {
    type: "password",
    placeholder: status.tunnel.configured ? "Saved (paste a new one to replace it)" : "cloudflared service install eyJh…",
  });
  const publicUrl = input("public_base_url", status.public_base_url.startsWith("https://") ? status.public_base_url : "", { placeholder: "https://drive.example.com", inputmode: "url" });

  const stepList = el("ol", { class: "setup__steps" });
  const panel = el("div", { class: "setup__panel" });
  const error = el("p", { class: "setup__error", role: "alert", hidden: true });
  const back = el("button", { type: "button", class: "btn", text: "Back" });
  const next = el("button", { type: "button", class: "btn btn--primary" });
  const skip = el("button", { type: "button", class: "setup__skip", text: "Skip setup" });
  const root = el("div", { class: "setup", role: "dialog", "aria-modal": "true", "aria-labelledby": "setup-title" }, [
    el("aside", { class: "setup__aside" }, [
      el("div", { class: "wordmark" }, [
        el("span", { class: "wordmark__mark", "aria-hidden": "true" }),
        el("span", { class: "wordmark__name", text: "Set up your drive" }),
      ]),
      stepList,
      skip,
    ]),
    el("main", { class: "setup__main" }, [panel, error, el("div", { class: "setup__actions" }, [back, next])]),
  ]);

  let closeResolve;
  const closed = new Promise((resolve) => (closeResolve = resolve));

  function showError(text) {
    error.textContent = text || "";
    error.hidden = !text;
  }

  async function save(values) {
    return api.saveAdminSettings({ values });
  }

  async function finish() {
    next.disabled = true;
    try {
      await save({ setup_done: "1" });
    } catch (e) {
      showError(message(e, "Couldn't save."));
      next.disabled = false;
      return;
    }
    root.remove();
    document.body.classList.remove("has-setup");
    ui.onDone?.(name.value.trim() || "Drive");
    closeResolve();
  }

  // Step bodies --------------------------------------------------------------

  function nameStep() {
    return [
      el("h1", { id: "setup-title", text: "What should this drive be called?" }),
      el("p", { class: "setup__lede", text: "People see the name on the sign-in page, in the browser tab and in emails. You can change it later in Settings." }),
      labeled("Name", name),
    ];
  }

  function choice(value, title, text) {
    const radio = el("input", { type: "radio", name: "remote", value, checked: remote === (value === "yes") });
    radio.addEventListener("change", () => {
      remote = value === "yes";
      render();
    });
    return el("label", { class: "setup__choice" }, [radio, el("span", {}, [el("strong", { text: title }), el("span", { text })])]);
  }

  const tunnelState = el("p", { class: "setup__status", "aria-live": "polite" });

  function remoteStep() {
    tunnelState.textContent = tunnelLine(status.tunnel);
    const body = [
      el("h1", { id: "setup-title", text: "Do you want to open it away from home?" }),
      el("p", { class: "setup__lede", text: `At home the drive is already at ${status.lan_origin || `port ${status.web_port} on your NAS`}. To reach it from anywhere, connect a free Cloudflare Tunnel. Nothing on your router changes.` }),
      el("div", { class: "setup__choices" }, [
        choice("no", "Only at home", "Phones and computers on your home network."),
        choice("yes", "From anywhere", "A web address like https://drive.example.com, through Cloudflare."),
      ]),
    ];
    if (!remote) return body;
    return body.concat([
      el("ol", { class: "setup__howto" }, [
        el("li", {}, ["You need a domain on Cloudflare (the free plan is fine). ", link("https://dash.cloudflare.com/sign-up", "Make an account")]),
        el("li", {}, ["In ", link("https://one.dash.cloudflare.com/", "Cloudflare Zero Trust"), ", open Networks → Tunnels → Create a tunnel → Cloudflared, and give it a name."]),
        el("li", { text: "Copy any of the install commands it shows and paste it below. The drive keeps only the token." }),
        el("li", {}, ["Under Public hostname, pick a name such as ", el("code", { text: "drive" }), " on your domain, set Service to ", el("code", { text: "HTTP" }), " and URL to ", el("code", { text: `localhost:${status.web_port}` }), ", then save."]),
      ]),
      labeled("Install command or token", token, "Stored on the NAS in the drive's config folder, never shown again."),
      labeled("Public address", publicUrl, "The hostname from step 4, with https:// in front."),
      tunnelState,
    ]);
  }

  function peopleStep() {
    return [
      el("h1", { id: "setup-title", text: "Who else will use it?" }),
      el("p", { class: "setup__lede", text: "Everyone signs in with their own UGOS account and sees exactly the folders UGOS lets them see. There is nothing to set up here for that." }),
      el("ol", { class: "setup__howto" }, [
        el("li", { text: "To add someone, create an account for them in UGOS → Control Panel → User, and give it access to the shared folders they need." }),
        el("li", { text: "Send them the drive’s address from the next page. They sign in with that UGOS username and password." }),
        el("li", { text: "Want Google sign-in or email codes instead of passwords? Turn them on later in Settings → Sign-in methods and link each email to an account." }),
      ]),
    ];
  }

  function doneStep() {
    const away = remote && publicUrl.value.trim() ? publicUrl.value.trim() : "";
    return [
      el("h1", { id: "setup-title", text: "Your drive is ready" }),
      el("div", { class: "setup__rows" }, [
        addressRow("At home", status.lan_origin),
        addressRow("Anywhere", away || "Only at home"),
      ]),
      el("p", { class: "setup__lede", text: "On a Mac, Connect in Finder in the sidebar has a one-line install for the menu-bar app, which keeps the drive in Finder and can back up a folder. You can open this setup again from Settings." }),
    ];
  }

  // Navigation ---------------------------------------------------------------

  /** "saved" when done, "invalid" when a field needs fixing, "unverified" when saved but not reachable yet. */
  async function saveRemote() {
    if (!remote) {
      // Home only: drop the tunnel and the public address, so links and emails use the LAN address.
      await save({ public_base_url: "", clear: status.tunnel.configured ? ["tunnel_token"] : [] });
      publicUrl.value = "";
      return "saved";
    }
    const values = { public_base_url: publicUrl.value.trim() };
    if (token.value.trim()) values.tunnel_token = token.value.trim();
    if (!values.public_base_url.startsWith("https://")) {
      showError("Add the public address, starting with https://");
      return "invalid";
    }
    if (!values.tunnel_token && !status.tunnel.configured) {
      showError("Paste the install command or token from Cloudflare.");
      return "invalid";
    }
    await save(values);
    token.value = "";
    return (await waitForTunnel()) ? "saved" : "unverified";
  }

  async function waitForTunnel() {
    const until = Date.now() + TUNNEL_WAIT_MS;
    tunnelState.textContent = "Tunnel: connecting…";
    while (Date.now() < until) {
      status = await api.getSetup();
      tunnelState.textContent = tunnelLine(status.tunnel);
      if (status.tunnel.connected) break;
      if (status.tunnel.error && !status.tunnel.running) break;
      await sleep(1500);
    }
    if (!status.tunnel.connected) {
      showError(status.tunnel.error
        ? `The tunnel didn't connect: ${status.tunnel.error}`
        : "The tunnel hasn't connected yet. Check the token, or go on and look again later in Settings.");
      return false;
    }
    tunnelState.textContent = "Tunnel: connected · checking the public address…";
    const check = await api.checkSetup();
    tunnelState.textContent = check.reachable ? `Tunnel: connected · ${check.detail}` : "Tunnel: connected";
    if (!check.reachable) {
      showError(check.detail);
      return false;
    }
    return true;
  }

  async function onNext() {
    showError("");
    next.disabled = true;
    try {
      if (step === 0) await save({ drive_name: name.value.trim() });
      if (step === 1) {
        const result = await saveRemote();
        if (result === "invalid") return;
        if (result === "unverified") {
          // Saved, but not reachable yet: let people carry on with a tunnel that is still coming up.
          next.textContent = "Continue anyway";
          next.onclick = () => go(2);
          return;
        }
      }
      if (step === STEPS.length - 1) return finish();
      go(step + 1);
    } catch (e) {
      showError(message(e, "Couldn't save."));
    } finally {
      next.disabled = false;
    }
  }

  function go(to) {
    step = to;
    showError("");
    render();
    panel.querySelector("input:not([type=radio]), h1")?.focus?.();
  }

  function render() {
    stepList.replaceChildren(
      ...STEPS.map((title, i) =>
        el("li", { class: `setup__step${i === step ? " is-current" : ""}${i < step ? " is-done" : ""}`, "aria-current": i === step ? "step" : null }, [
          el("span", { class: "setup__step-num", text: String(i + 1) }),
          el("span", { text: title }),
          i < step ? icon("#i-check", 13) : null,
        ]),
      ),
    );
    const bodies = [nameStep, remoteStep, peopleStep, doneStep];
    panel.replaceChildren(...bodies[step]());
    back.hidden = step === 0;
    next.textContent = step === STEPS.length - 1 ? "Open the drive" : step === 1 && remote ? "Save and check" : "Continue";
    next.onclick = onNext;
  }

  // Editing the remote fields after a failed check goes back to "Save and check".
  for (const field of [token, publicUrl]) {
    field.addEventListener("input", () => {
      next.textContent = "Save and check";
      next.onclick = onNext;
    });
  }
  back.addEventListener("click", () => go(Math.max(0, step - 1)));

  skip.addEventListener("click", finish);
  root.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && event.target instanceof HTMLInputElement && event.target.type !== "radio") {
      event.preventDefault();
      next.click();
    }
  });

  document.body.classList.add("has-setup");
  document.body.append(root);
  render();
  name.focus();
  return closed;
}
