/* AWS Shield over its native JSON 1.1 wire (SigV4 scope `shield`, X-Amz-Target AWSShield_20160616.*) -> core/shield_core.py. */
import { awsJson } from "../../../common/wire.js";

const J = (op, body) => awsJson("shield", `AWSShield_20160616.${op}`, body || {}, { version: "1.1" });

export const state = () => J("GetSubscriptionState").then((r) => r.SubscriptionState);
export const subscription = () => J("DescribeSubscription").then((r) => r.Subscription).catch((e) => { if (e.code === "ResourceNotFoundException") return null; throw e; });
export const subscribe = () => J("CreateSubscription");
export const setAutoRenew = (AutoRenew) => J("UpdateSubscription", { AutoRenew });
export const listProtections = async () => {
  const out = []; let token;
  do { const r = await J("ListProtections", { MaxResults: 1000, ...(token ? { NextToken: token } : {}) }); out.push(...(r.Protections || [])); token = r.NextToken; } while (token);
  return out;
};
export const createProtection = (Name, ResourceArn) => J("CreateProtection", { Name, ResourceArn }).then((r) => r.ProtectionId);
export const deleteProtection = (ProtectionId) => J("DeleteProtection", { ProtectionId });
export const listGroups = () => J("ListProtectionGroups", { MaxResults: 1000 }).then((r) => r.ProtectionGroups || []);
export const listAttacks = () => J("ListAttacks", { MaxResults: 1000 }).then((r) => r.AttackSummaries || []);
export const describeAttack = (AttackId) => J("DescribeAttack", { AttackId }).then((r) => r.Attack);
export const attackStats = () => J("DescribeAttackStatistics").then((r) => (r.DataItems || [])[0] || {});
/* Vyomi-only: record a simulated attack event for a protected resource (there is no real traffic). */
export const simulateAttack = (body) => J("VyomiSimulateAttack", body);
export const clearAttacks = () => J("VyomiClearAttacks");
export const drt = () => J("DescribeDRTAccess");
export const contacts = () => J("DescribeEmergencyContactSettings").then((r) => r.EmergencyContactList || []);
