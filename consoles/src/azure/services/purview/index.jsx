import Purview from "./Purview.jsx";

export default {
  routes: [
    { pattern: "/purview", component: Purview },
    { pattern: "/purview/:rg/:name", component: Purview, crumbs: (p) => [{ text: p.name, href: `#/purview/${encodeURIComponent(p.rg)}/${encodeURIComponent(p.name)}` }] },
  ],
};
