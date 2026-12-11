import { CertificateAuthorities, CertificateDetail, Certificates, Dashboard, Settings } from "./Pages.jsx";

const c = (...xs) => () => xs.map(([text, href]) => ({ text, href }));
export default {
  nav: [
    { type: "link", text: "Dashboard", href: "#/acm/dashboard" },
    { type: "link", text: "Certificates", href: "#/acm/certificates" },
    { type: "link", text: "Private CAs", href: "#/acm/private-cas" },
    { type: "link", text: "Settings", href: "#/acm/settings" },
  ],
  routes: [
    { pattern: "/acm", component: Dashboard, crumbs: c(["Dashboard", "#/acm/dashboard"]) },
    { pattern: "/acm/dashboard", component: Dashboard, crumbs: c(["Dashboard", "#/acm/dashboard"]) },
    { pattern: "/acm/certificates", component: Certificates, crumbs: c(["Certificates", "#/acm/certificates"]) },
    { pattern: "/acm/certificates/view", component: CertificateDetail, crumbs: c(["Certificates", "#/acm/certificates"]) },
    { pattern: "/acm/private-cas", component: CertificateAuthorities, crumbs: c(["Private CAs", "#/acm/private-cas"]) },
    { pattern: "/acm/settings", component: Settings, crumbs: c(["Settings", "#/acm/settings"]) },
  ],
};
