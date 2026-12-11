import { Dashboard, Assessments, CreateAssessment, AssessmentDetail, Frameworks, FrameworkDetail, Controls, Reports } from "./Pages.jsx";

const root = { text: "AWS Audit Manager", href: "#/auditmanager" };
const c = (...xs) => () => [root, ...xs.map(([text, href]) => ({ text, href }))];
export default {
  nav: [
    { type: "link", text: "Dashboard", href: "#/auditmanager" },
    { type: "link", text: "Assessments", href: "#/auditmanager/assessments" },
    { type: "link", text: "Framework library", href: "#/auditmanager/frameworks" },
    { type: "link", text: "Control library", href: "#/auditmanager/controls" },
    { type: "link", text: "Assessment reports", href: "#/auditmanager/reports" },
  ],
  routes: [
    { pattern: "/auditmanager", component: Dashboard, crumbs: c() },
    { pattern: "/auditmanager/assessments", component: Assessments, crumbs: c(["Assessments", "#/auditmanager/assessments"]) },
    { pattern: "/auditmanager/assessments/create", component: CreateAssessment, crumbs: c(["Assessments", "#/auditmanager/assessments"], ["Create assessment", "#/auditmanager/assessments/create"]) },
    { pattern: "/auditmanager/assessments/view", component: AssessmentDetail, crumbs: c(["Assessments", "#/auditmanager/assessments"]) },
    { pattern: "/auditmanager/frameworks", component: Frameworks, crumbs: c(["Framework library", "#/auditmanager/frameworks"]) },
    { pattern: "/auditmanager/frameworks/view", component: FrameworkDetail, crumbs: c(["Framework library", "#/auditmanager/frameworks"]) },
    { pattern: "/auditmanager/controls", component: Controls, crumbs: c(["Control library", "#/auditmanager/controls"]) },
    { pattern: "/auditmanager/reports", component: Reports, crumbs: c(["Assessment reports", "#/auditmanager/reports"]) },
  ],
};
