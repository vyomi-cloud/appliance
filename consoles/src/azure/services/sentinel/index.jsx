import { SentinelHome } from "./Sentinel.jsx";

export default {
  routes: [
    { pattern: "/sentinel", component: SentinelHome },
    { pattern: "/sentinel/:rg/:ws", component: SentinelHome, crumbs: (p) => [{ text: p.ws, href: `#/sentinel/${encodeURIComponent(p.rg)}/${encodeURIComponent(p.ws)}` }] },
  ],
};
