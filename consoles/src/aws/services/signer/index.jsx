import { Profiles, CreateProfile, ProfileDetail, Jobs, StartJob, JobDetail } from "./Pages.jsx";

const root = { text: "AWS Signer", href: "#/signer" };
const c = (...xs) => () => [root, ...xs.map(([text, href]) => ({ text, href }))];
export default {
  nav: [
    { type: "link", text: "Signing profiles", href: "#/signer" },
    { type: "link", text: "Signing jobs", href: "#/signer/jobs" },
  ],
  routes: [
    { pattern: "/signer", component: Profiles, crumbs: c(["Signing profiles", "#/signer"]) },
    { pattern: "/signer/create-profile", component: CreateProfile, crumbs: c(["Signing profiles", "#/signer"], ["Create signing profile", "#/signer/create-profile"]) },
    { pattern: "/signer/profiles/view", component: ProfileDetail, crumbs: c(["Signing profiles", "#/signer"]) },
    { pattern: "/signer/jobs", component: Jobs, crumbs: c(["Signing jobs", "#/signer/jobs"]) },
    { pattern: "/signer/jobs/start", component: StartJob, crumbs: c(["Signing jobs", "#/signer/jobs"], ["Start signing job", "#/signer/jobs/start"]) },
    { pattern: "/signer/jobs/view", component: JobDetail, crumbs: c(["Signing jobs", "#/signer/jobs"]) },
  ],
};
