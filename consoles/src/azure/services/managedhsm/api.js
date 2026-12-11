/* Managed HSM over the native Azure wire (core/azure_managedhsm_core.py).
 *   Control plane: ARM  Microsoft.KeyVault/managedHSMs
 *   Data plane:    {pool}.managedhsm.azure.net  /securitydomain, /keys, /providers/Microsoft.Authorization/role*  (api-version 7.6);
 *                  the pool is named by the x-vyomi-hsm header (the one-relay-for-every-pool equivalent of the Key Vault x-vyomi-vault header). */
import { restJson } from "../../../common/wire.js";
import { armType, getSubscription, parseId } from "../../kit/arm.js";

export const ARM = armType("Microsoft.KeyVault", "managedHSMs", "2023-07-01");
export const CALLER = "11111111-1111-1111-1111-111111111111";
const shape = (v) => ({ ...v, resourceGroup: parseId(v.id).resourceGroup });
export const listPools = async () => (await ARM.list()).map(shape);
export const getPool = async (rg, name) => shape(await ARM.get(rg, name));
export const createPool = (rg, name, location, admin) => ARM.put(rg, name, { location, sku: { family: "B", name: "Standard_B1" }, properties: { tenantId: getSubscription(), initialAdminObjectIds: [admin || CALLER] } });
export const deletePool = (rg, name) => ARM.remove(rg, name);

const dp = (pool, method, path, body) => restJson(method, path, { query: { "api-version": "7.6" }, body, headers: { "x-vyomi-hsm": pool } });
const fakeCert = (i) => btoa(`vyomi-console-security-domain-certificate-${i}`);
export const activate = (pool) => dp(pool, "POST", "/securitydomain/download", { certificates: [0, 1, 2].map((i) => ({ x5c: [fakeCert(i)] })), required: 2 });
export const listKeys = async (pool) => (await dp(pool, "GET", "/keys")).value || [];
export const createKey = (pool, name, kty) => dp(pool, "POST", `/keys/${encodeURIComponent(name)}/create`, kty === "oct-HSM" ? { kty, key_size: 256 } : kty === "EC-HSM" ? { kty, crv: "P-256" } : { kty, key_size: 2048 });
export const createExchangeKey = (pool, name) => dp(pool, "POST", `/keys/${encodeURIComponent(name)}/create`, { kty: "RSA-HSM", key_size: 2048, key_ops: ["import"] });
export const backupKey = async (pool, name) => (await dp(pool, "POST", `/keys/${encodeURIComponent(name)}/backup`)).value;
export const restoreKey = (pool, value) => dp(pool, "POST", "/keys/restore", { value });
export const listDeletedKeys = async (pool) => (await dp(pool, "GET", "/deletedkeys")).value || [];
export const recoverKey = (pool, name) => dp(pool, "POST", `/deletedkeys/${encodeURIComponent(name)}/recover`);
export const purgeKey = (pool, name) => dp(pool, "DELETE", `/deletedkeys/${encodeURIComponent(name)}`);
export const CRYPTO_USER = "21dbd100-6940-42c2-9190-5d6cb909625b";
export const deleteKey = (pool, name) => dp(pool, "DELETE", `/keys/${encodeURIComponent(name)}`);
export const listRoleDefinitions = async (pool) => (await dp(pool, "GET", "/providers/Microsoft.Authorization/roleDefinitions")).value || [];
export const listAssignments = async (pool) => (await dp(pool, "GET", "/providers/Microsoft.Authorization/roleAssignments")).value || [];
export const assignRole = (pool, roleId, principalId, scope = "/") =>
  dp(pool, "PUT", `${scope === "/" ? "" : scope}/providers/Microsoft.Authorization/roleAssignments/${crypto.randomUUID()}`, { properties: { roleDefinitionId: `/providers/Microsoft.Authorization/roleDefinitions/${roleId}`, principalId } });
export const removeAssignment = (pool, a) => dp(pool, "DELETE", `${a.properties.scope === "/" ? "" : a.properties.scope}/providers/Microsoft.Authorization/roleAssignments/${a.name}`);
