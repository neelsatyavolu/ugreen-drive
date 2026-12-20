/**
 * When the public site should look for the Drive on the home network.
 * Pure, so the boot path's rules can be tested without a browser.
 */

/**
 * What boot should do about the LAN address.
 *   "stay"  — don't probe; keep using this host.
 *   "probe" — probe the LAN address, hand off if it answers.
 *   "go"    — open the LAN address without probing (?lan=1).
 *
 * A signed-out visitor is never handed off (the OAuth callback must land on the
 * public host), so probing for them only delayed the sign-in screen: up to the
 * probe's whole timeout off the home network, or while Chrome's local-network
 * permission is undecided.
 */
export function lanBootPlan(me, { forceLan = false, onLanHost = false } = {}) {
  const lanOrigin = (me?.lan_origin || "").replace(/\/$/, "");
  if (!me?.lan_prefer || !lanOrigin) return "stay";
  if (onLanHost || me.via_lan) return "stay";
  if (forceLan) return "go";
  if (!me.authenticated) return "stay";
  return "probe";
}
