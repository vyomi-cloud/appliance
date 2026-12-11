import { Summary, Investigations, InvestigationDetail, FindingGroups, Members } from "./Pages.jsx";

const root = { text: "Amazon Detective", href: "#/detective" };
const c = (...xs) => () => [root, ...xs.map(([text, href]) => ({ text, href }))];
export default {
  nav: [
    { type: "link", text: "Summary", href: "#/detective" },
    { type: "link", text: "Investigations", href: "#/detective/investigations" },
    { type: "link", text: "Finding groups", href: "#/detective/finding-groups" },
    { type: "link", text: "Accounts", href: "#/detective/members" },
  ],
  routes: [
    { pattern: "/detective", component: Summary, crumbs: c() },
    { pattern: "/detective/investigations", component: Investigations, crumbs: c(["Investigations", "#/detective/investigations"]) },
    { pattern: "/detective/investigations/view", component: InvestigationDetail, crumbs: c(["Investigations", "#/detective/investigations"]) },
    { pattern: "/detective/finding-groups", component: FindingGroups, crumbs: c(["Finding groups", "#/detective/finding-groups"]) },
    { pattern: "/detective/members", component: Members, crumbs: c(["Accounts", "#/detective/members"]) },
  ],
};
