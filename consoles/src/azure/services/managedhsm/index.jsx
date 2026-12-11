import ManagedHsm from "./ManagedHsm.jsx";

export default {
  routes: [
    { pattern: "/managedhsm", component: ManagedHsm },
    { pattern: "/managedhsm/:rg/:name", component: ManagedHsm, crumbs: (p) => [{ text: p.name, href: `#/managedhsm/${encodeURIComponent(p.rg)}/${encodeURIComponent(p.name)}` }] },
  ],
};
