/* Side-nav tier pills: a small superscript pill at the right of a nav item that needs a paid plan.
 *   Pro  = a Pro feature   (available on Pro for one cloud, and on Max for all clouds)
 *   Mesh = needs a Mesh    (Pro for one cloud, Max for all clouds)
 * Which routes carry which pill lives in nav-tiers.json (the gated features themselves: core/capabilities/_tiers.json). */
import MAP from "./nav-tiers.json";

const TITLE = {
  Pro: "Pro feature: available on Pro (one cloud) and Max (all clouds)",
  Mesh: "Needs a Mesh: available on Pro (one cloud) and Max (all clouds)",
};
const STYLE = {
  Pro: { background: "#fff4d6", color: "#8a5a00", borderColor: "#f0c776" },
  Mesh: { background: "#e0f2fe", color: "#075985", borderColor: "#93c5fd" },
};

/** "Pro" | "Mesh" | null for a nav href. AWS / GCP: the hash route (exact or "prefix/*"). Azure: "<service>/<panel>" or "<service>/*". */
export function pillForHref(cloud, href) {
  const m = MAP[cloud];
  if (!m || !href) return null;
  const h = String(href).split("?")[0].replace(/\/+$/, "");
  if (cloud === "azure") {
    const seg = h.replace(/^#\//, "").split("/");
    return m[`${seg[0]}/${seg[seg.length - 1]}`] || m[`${seg[0]}/*`] || null;
  }
  if (m[h]) return m[h];
  for (const k of Object.keys(m)) if (k.endsWith("/*") && h.startsWith(k.slice(0, -1))) return m[k];
  return null;
}

/** "Pro" | "Mesh" | null for a whole service (its id, or a "#/<id>/..." href) in the services menus / All services lists. */
export function pillForService(cloud, idOrHref) {
  const m = MAP.services && MAP.services[cloud];
  if (!m || !idOrHref) return null;
  const id = String(idOrHref).replace(/^#\//, "").split("/")[0];
  return m[id] || null;
}

/** The pill itself: superscript, small, at the right edge of its row. */
export function TierPill({ pill, style }) {
  if (!pill) return null;
  return (
    <sup data-testid={`tier-pill-${pill.toLowerCase()}`} title={TITLE[pill]}
      style={{ position: "relative", top: "-0.2em", marginLeft: 8, flex: "none", fontSize: 9, lineHeight: 1, fontWeight: 700, letterSpacing: ".04em", textTransform: "uppercase",
        padding: "2px 5px", borderRadius: 8, border: "1px solid", verticalAlign: "super", whiteSpace: "nowrap", ...STYLE[pill], ...style }}>{pill}</sup>
  );
}
