import { Summary, Buckets, Jobs, CreateJob, JobDetail, Findings, FindingDetail, Filters, Discovery, Cdis, Settings } from "./Pages.jsx";

const root = { text: "Amazon Macie", href: "#/macie" };
const c = (...xs) => () => [root, ...xs.map(([text, href]) => ({ text, href }))];
export default {
  nav: [
    { type: "link", text: "Summary", href: "#/macie" },
    { type: "link", text: "S3 buckets", href: "#/macie/buckets" },
    { type: "link", text: "Jobs", href: "#/macie/jobs" },
    { type: "link", text: "Findings", href: "#/macie/findings" },
    { type: "link", text: "Findings filters", href: "#/macie/filters" },
    { type: "link", text: "Automated discovery", href: "#/macie/discovery" },
    { type: "link", text: "Custom data identifiers", href: "#/macie/custom-data-identifiers" },
    { type: "link", text: "Settings", href: "#/macie/settings" },
  ],
  routes: [
    { pattern: "/macie", component: Summary, crumbs: c() },
    { pattern: "/macie/buckets", component: Buckets, crumbs: c(["S3 buckets", "#/macie/buckets"]) },
    { pattern: "/macie/jobs", component: Jobs, crumbs: c(["Jobs", "#/macie/jobs"]) },
    { pattern: "/macie/jobs/create", component: CreateJob, crumbs: c(["Jobs", "#/macie/jobs"], ["Create job", "#/macie/jobs/create"]) },
    { pattern: "/macie/jobs/view", component: JobDetail, crumbs: c(["Jobs", "#/macie/jobs"]) },
    { pattern: "/macie/findings", component: Findings, crumbs: c(["Findings", "#/macie/findings"]) },
    { pattern: "/macie/findings/view", component: FindingDetail, crumbs: c(["Findings", "#/macie/findings"]) },
    { pattern: "/macie/filters", component: Filters, crumbs: c(["Findings filters", "#/macie/filters"]) },
    { pattern: "/macie/discovery", component: Discovery, crumbs: c(["Automated discovery", "#/macie/discovery"]) },
    { pattern: "/macie/custom-data-identifiers", component: Cdis, crumbs: c(["Custom data identifiers", "#/macie/custom-data-identifiers"]) },
    { pattern: "/macie/settings", component: Settings, crumbs: c(["Settings", "#/macie/settings"]) },
  ],
};
