import { AlertDetail, Alerts, Compliance, DefenderPlans, Environment, Inventory, Overview, Posture, RecommendationDetail, Recommendations } from "./Pages.jsx";
import { AttackPaths, CloudSecurityExplorer } from "./AttackPaths.jsx";
import { Jit, SecuritySettings } from "./Wave3.jsx";
import Automation from "./Automation.jsx";
import { DefenderPanel } from "./DevSimplified.jsx";
import { LABEL } from "./DefenderShell.jsx";

const crumb = (text, href) => [{ text, href }];

export default {
  routes: [
    { pattern: "/defender", component: Overview },
    { pattern: "/defender/overview", component: Overview },
    { pattern: "/defender/recommendations", component: Recommendations, crumbs: () => crumb("Recommendations", "#/defender/recommendations") },
    { pattern: "/defender/recommendations/:name", component: RecommendationDetail,
      crumbs: (p) => [{ text: "Recommendations", href: "#/defender/recommendations" }, { text: "Recommendation details", href: `#/defender/recommendations/${p.name}` }] },
    { pattern: "/defender/alerts", component: Alerts, crumbs: () => crumb("Security alerts", "#/defender/alerts") },
    { pattern: "/defender/alerts/:name", component: AlertDetail,
      crumbs: (p) => [{ text: "Security alerts", href: "#/defender/alerts" }, { text: "Alert details", href: `#/defender/alerts/${p.name}` }] },
    { pattern: "/defender/inventory", component: Inventory, crumbs: () => crumb("Inventory", "#/defender/inventory") },
    { pattern: "/defender/posture", component: Posture, crumbs: () => crumb("Security posture", "#/defender/posture") },
    { pattern: "/defender/compliance", component: Compliance, crumbs: () => crumb("Regulatory compliance", "#/defender/compliance") },
    { pattern: "/defender/environment", component: Environment, crumbs: () => crumb("Environment settings", "#/defender/environment") },
    { pattern: "/defender/environment/:sub", component: DefenderPlans,
      crumbs: (p) => [{ text: "Environment settings", href: "#/defender/environment" }, { text: "Defender plans", href: `#/defender/environment/${p.sub}` }] },
    { pattern: "/defender/attackpath", component: AttackPaths, crumbs: () => crumb("Attack path analysis", "#/defender/attackpath") },
    { pattern: "/defender/explorer", component: CloudSecurityExplorer, crumbs: () => crumb("Cloud Security Explorer", "#/defender/explorer") },
    { pattern: "/defender/automation", component: Automation, crumbs: () => crumb("Workflow automation", "#/defender/automation") },
    { pattern: "/defender/jit", component: Jit, crumbs: () => crumb("Just-in-time VM access", "#/defender/jit") },
    { pattern: "/defender/securitysettings", component: SecuritySettings, crumbs: () => crumb("Auto-provisioning and contacts", "#/defender/securitysettings") },
    { pattern: "/defender/:panel", component: DefenderPanel, crumbs: (p) => crumb(LABEL[p.panel] || p.panel, `#/defender/${p.panel}`) },
  ],
};
