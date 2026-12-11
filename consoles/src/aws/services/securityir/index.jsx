import { CaseDetail, Cases, Overview, Settings } from "./Pages.jsx";

const root = { text: "Security Incident Response", href: "#/securityir/overview" };
export default {
  nav: [
    { type: "link", text: "Overview", href: "#/securityir/overview" },
    { type: "link", text: "Cases", href: "#/securityir/cases" },
    { type: "link", text: "Membership settings", href: "#/securityir/settings" },
  ],
  routes: [
    { pattern: "/securityir", component: Overview, crumbs: () => [root] },
    { pattern: "/securityir/overview", component: Overview, crumbs: () => [root] },
    { pattern: "/securityir/cases", component: Cases, crumbs: () => [root, { text: "Cases", href: "#/securityir/cases" }] },
    { pattern: "/securityir/case/:id", component: CaseDetail, crumbs: (p) => [root, { text: "Cases", href: "#/securityir/cases" }, { text: p.id, href: `#/securityir/case/${p.id}` }] },
    { pattern: "/securityir/settings", component: Settings, crumbs: () => [root, { text: "Membership settings", href: "#/securityir/settings" }] },
  ],
};
