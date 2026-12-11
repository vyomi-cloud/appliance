import { Attacks, Overview, ProtectedResources } from "./Pages.jsx";

const c = (...xs) => () => xs.map(([text, href]) => ({ text, href }));
export default {
  nav: [
    { type: "link", text: "Overview", href: "#/shield/overview" },
    { type: "link", text: "Protected resources", href: "#/shield/protections" },
    { type: "link", text: "Events", href: "#/shield/attacks" },
  ],
  routes: [
    { pattern: "/shield", component: Overview, crumbs: c(["Overview", "#/shield/overview"]) },
    { pattern: "/shield/overview", component: Overview, crumbs: c(["Overview", "#/shield/overview"]) },
    { pattern: "/shield/protections", component: ProtectedResources, crumbs: c(["Protected resources", "#/shield/protections"]) },
    { pattern: "/shield/attacks", component: Attacks, crumbs: c(["Events", "#/shield/attacks"]) },
  ],
};
