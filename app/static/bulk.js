/**
 * A second browser connection for large transfers.
 *
 * Every same-origin request with cookies shares one HTTP/2 connection, and
 * through Cloudflare one connection tops out well below a fast line (measured
 * in Chrome: ~450 Mbps down on one vs ~730 on two; uploads 200–290 vs ~310,
 * the line). Requests sent with `credentials: "omit"` get their own
 * connection, so half of a big transfer's pieces go that way, authenticated by
 * a short-lived transfer token (server: transfer_tokens.py) instead of the
 * cookie. If no token can be had, every piece just uses the cookie connection.
 *
 * Each transfer mints its own token under the cookie session it starts in and
 * never shares it with another transfer, so a tab that outlives a sign-out
 * and a different sign-in can't mix two accounts' bytes in one file.
 */

const TOKEN_PREFIX = "ift_";
const REFRESH_MARGIN_MS = 60 * 1000;
const MINT_TIMEOUT_MS = 10 * 1000;

function abortError() {
  return new DOMException("Aborted", "AbortError");
}

/** `promise`, but rejecting as soon as `signal` aborts. */
function untilAborted(promise, signal) {
  if (!signal) return promise;
  if (signal.aborted) return Promise.reject(abortError());
  return new Promise((resolve, reject) => {
    const onAbort = () => reject(abortError());
    signal.addEventListener("abort", onAbort, { once: true });
    promise.then(resolve, reject).finally(() => signal.removeEventListener("abort", onAbort));
  });
}

/** { token, expiresAt } from the Drive, or null (no token: use the cookie). */
async function mintTransferToken() {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), MINT_TIMEOUT_MS);
  try {
    const res = await fetch("/api/transfer-token", {
      method: "POST",
      credentials: "same-origin",
      cache: "no-store",
      signal: controller.signal,
    });
    if (!res.ok) return null;
    const body = await res.json();
    const token = body?.token;
    if (typeof token !== "string" || !token.startsWith(TOKEN_PREFIX)) return null;
    const ttlMs = Math.max(0, Number(body.expires_in) || 0) * 1000;
    return { token, expiresAt: Date.now() + ttlMs };
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}

/**
 * One large transfer's pieces. `transfer.fetch(url, init, second)` sends a
 * piece; `second` puts it on the cookie-less connection. A refused token
 * (expired mid-transfer) is minted again once, and a piece that still can't
 * get one falls back to the cookie connection.
 */
export function newTransfer() {
  let current = null; // { token, expiresAt }
  let minting = null;
  let unavailable = false; // a mint failed: the rest of this transfer uses the cookie

  function token() {
    if (unavailable) return Promise.resolve(null);
    if (current && current.expiresAt - Date.now() > REFRESH_MARGIN_MS) return Promise.resolve(current.token);
    if (!minting) {
      minting = mintTransferToken().then((minted) => {
        current = minted;
        minting = null;
        if (!minted) unavailable = true;
        return minted?.token || null;
      });
    }
    return minting;
  }

  async function send(url, init = {}, second = false) {
    const cookieInit = { credentials: "same-origin", ...init };
    if (!second) return fetch(url, cookieInit);
    for (let attempt = 0; attempt < 2; attempt += 1) {
      const value = await untilAborted(token(), init.signal);
      if (!value) break;
      const headers = new Headers(init.headers || {});
      headers.set("Authorization", `Bearer ${value}`);
      const res = await fetch(url, { ...init, credentials: "omit", headers });
      if (res.status !== 401) return res;
      if (current?.token === value) current = null;
      try {
        await res.body?.cancel();
      } catch {
        /* ignore */
      }
    }
    return fetch(url, cookieInit);
  }

  return { fetch: send };
}

/**
 * Streams of a transfer that use the second connection: every other one, and only
 * over https. The split exists for Cloudflare's single HTTP/2 connection; on the
 * home network (plain http, HTTP/1.1) the browser already opens several
 * connections, and the second one only adds a piece that can hang unseen.
 */
export function usesSecondConnection(streamIndex, secure = globalThis.location?.protocol === "https:") {
  return secure && streamIndex % 2 === 1;
}
