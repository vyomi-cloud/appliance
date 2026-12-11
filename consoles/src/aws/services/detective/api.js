/* Amazon Detective over its native REST-JSON wire (SigV4 scope `detective`) -> core/detective_core.py. */
import { awsRest } from "../../../common/wire.js";

const R = (method, path, opts) => awsRest("detective", method, path, opts);

export const listGraphs = () => R("POST", "/graphs/list", { body: {} }).then((r) => r.GraphList || []);
export const createGraph = () => R("POST", "/graph", { body: {} });
export const deleteGraph = (GraphArn) => R("POST", "/graph/removal", { body: { GraphArn } });
export const listMembers = (GraphArn) => R("POST", "/graph/members/list", { body: { GraphArn } }).then((r) => r.MemberDetails || []);
export const createMembers = (GraphArn, Accounts) => R("POST", "/graph/members", { body: { GraphArn, Accounts } });
export const deleteMembers = (GraphArn, AccountIds) => R("POST", "/graph/members/removal", { body: { GraphArn, AccountIds } });
export const listInvestigations = (GraphArn) => R("POST", "/investigations/listInvestigations", { body: { GraphArn } }).then((r) => r.InvestigationDetails || []);
export const startInvestigation = (GraphArn, EntityArn) => R("POST", "/investigations/startInvestigation", { body: { GraphArn, EntityArn } });
export const getInvestigation = (GraphArn, InvestigationId) => R("POST", "/investigations/getInvestigation", { body: { GraphArn, InvestigationId } });
export const listIndicators = (GraphArn, InvestigationId) => R("POST", "/investigations/listIndicators", { body: { GraphArn, InvestigationId } }).then((r) => r.Indicators || []);
export const setState = (GraphArn, InvestigationId, State) => R("POST", "/investigations/updateInvestigationState", { body: { GraphArn, InvestigationId, State } });
export const findingGroups = (GraphArn) => R("POST", "/vyomi/finding-groups", { body: { GraphArn } }).then((r) => r.FindingGroups || []);
export const entityProfile = (GraphArn, EntityArn) => R("POST", "/vyomi/entity-profile", { body: { GraphArn, EntityArn } });
export const investigate = (GraphArn, b) => R("POST", "/vyomi/investigate", { body: { GraphArn, ...b } });
