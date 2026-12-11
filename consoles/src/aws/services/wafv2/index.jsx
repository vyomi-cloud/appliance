import { ApiKeys, AclDetail, ManagedGroups, SimpleSets, WebAcls } from "./Pages.jsx";

const root = { text: "AWS WAF", href: "#/wafv2/webacls" };
const c = (...xs) => () => [root, ...xs.map(([text, href]) => ({ text, href }))];
export default {
  nav: [
    { type: "link", text: "Web ACLs", href: "#/wafv2/webacls" },
    { type: "link", text: "IP sets", href: "#/wafv2/ipsets" },
    { type: "link", text: "Regex pattern sets", href: "#/wafv2/regexsets" },
    { type: "link", text: "Rule groups", href: "#/wafv2/rulegroups" },
    { type: "link", text: "AWS managed rule groups", href: "#/wafv2/managed" },
    { type: "link", text: "Application integration", href: "#/wafv2/apikeys" },
  ],
  routes: [
    { pattern: "/wafv2", component: WebAcls, crumbs: c(["Web ACLs", "#/wafv2/webacls"]) },
    { pattern: "/wafv2/webacls", component: WebAcls, crumbs: c(["Web ACLs", "#/wafv2/webacls"]) },
    { pattern: "/wafv2/webacl/:scope/:name/:id", component: AclDetail, crumbs: (p) => [root, { text: "Web ACLs", href: "#/wafv2/webacls" }, { text: p.name, href: `#/wafv2/webacl/${p.scope}/${p.name}/${p.id}` }] },
    { pattern: "/wafv2/ipsets", component: () => <SimpleSets kind="ipset" />, crumbs: c(["IP sets", "#/wafv2/ipsets"]) },
    { pattern: "/wafv2/regexsets", component: () => <SimpleSets kind="regex" />, crumbs: c(["Regex pattern sets", "#/wafv2/regexsets"]) },
    { pattern: "/wafv2/rulegroups", component: () => <SimpleSets kind="group" />, crumbs: c(["Rule groups", "#/wafv2/rulegroups"]) },
    { pattern: "/wafv2/managed", component: ManagedGroups, crumbs: c(["AWS managed rule groups", "#/wafv2/managed"]) },
    { pattern: "/wafv2/apikeys", component: ApiKeys, crumbs: c(["Application integration", "#/wafv2/apikeys"]) },
  ],
};
