# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""Binary Authorization (binaryauthorization.googleapis.com/v1) + the Container Analysis attestation occurrences
it verifies — substrate-free (stdlib only: runs on Nano/Pyodide and offline).

State lives on the Cloud Run store (``store.binauthz``, a public dict so nano_persist keeps it):
  policies      {full policy name -> Policy}      projects/P/policy and projects/P/platforms/{platform}/policies/{id}
  attestors     {full attestor name -> Attestor}
  occurrences   {occurrence name -> ATTESTATION Occurrence}
  decisions     [admission decisions, newest last, capped]

Enforcement (``evaluate`` / ``enforce``) is what Cloud Run deploys call (core/gcp_run_core.py): the image's
policy is resolved (project default policy, or a named platform policy), the admission allowlist is applied,
then the rule's evaluationMode runs — ALWAYS_ALLOW / ALWAYS_DENY / REQUIRE_ATTESTATION. REQUIRE_ATTESTATION
really verifies signatures: every required attestor needs at least one ATTESTATION occurrence for the image
digest whose payload names that digest and whose ECDSA P-256 / SHA-256 signature verifies against one of the
attestor's PKIX public keys (verified by a pure-Python ECDSA implementation below — no OpenSSL needed).

Platforms: Cloud Run (revision create) and GKE (``gke_admit``: pod admission with the project singleton policy,
precedence service-account > namespace > cluster > default rule, enforced by the GKE data plane when a cluster's
``binaryAuthorization.evaluationMode`` asks for it). GKE platform policies (``gkePolicy``: imageAllowlist + checkSets with
imageFreshness / trustedDirectory / simpleSigningAttestation / vulnerability checks) drive continuous validation
(``continuous_validate``): running pods are re-evaluated and violations are logged, never blocked. Breakglass
(``run.googleapis.com/binary-authorization-breakglass`` annotation / ``breakglassJustification``, pod annotation
``alpha.image-policy.k8s.io/break-glass``), ENFORCED_BLOCK_AND_AUDIT_LOG vs DRYRUN_AUDIT_LOG_ONLY and exempt images are honoured; every
decision is handed to ``store._ba_emit`` (core/gcp_security_enforce.py writes Cloud Audit Logs and Security Command Center findings).
Cloud KMS-backed attestor keys (key id ``//cloudkms.googleapis.com/v1/...cryptoKeyVersions/N``, EC_SIGN_P256_SHA256) are resolved through
the KMS core (``store._ba_kms``): the version must be ENABLED and its current public key verifies the signature.

Honest limits: only ECDSA P-256 / SHA-256 keys verify (RSA and other curves are rejected at attestor write time); tags are resolved to digests
through the Artifact Registry (an image that cannot be resolved has no attestations and so fails REQUIRE_ATTESTATION); Cloud Deploy
attestation hooks are not modelled.

SLSA (``slsaCheck`` of a GKE platform policy): Cloud Build (core/gcp_cloudbuild_core) hands every image a successful build pushed to
``record_build_provenance``, which stores a Container Analysis BUILD occurrence (in-toto SLSA provenance v0.1 statement in a DSSE envelope,
signed by this appliance's simulated Cloud Build builder key, generated on first use and never exposed). ``slsaCheck`` rules are then verified
per Google's documented fields: the occurrence must come from ``attestationSource.containerAnalysisAttestationProjects``, its envelope signature
must verify against the trusted builder (GOOGLE_CLOUD_BUILD = the simulated builder key; Vyomi cannot hold Google's real signing key, so provenance
of a real Cloud Build build is never accepted), its subject must be the image digest, ``configBasedBuildRequired`` demands a build that ran from a
config file in a repository, and ``trustedSourceRepoPatterns`` must match the source repository (scheme and @ref stripped). An image passes when any
rule is satisfied. BUILD occurrences cannot be created through the occurrences API (ATTESTATION only), so provenance cannot be forged.
"""
from __future__ import annotations

import base64
import datetime
import hashlib
import json
import re
from dataclasses import dataclass, field

DEFAULT_RULE = {"evaluationMode": "ALWAYS_ALLOW", "enforcementMode": "ENFORCED_BLOCK_AND_AUDIT_LOG"}
EVAL_MODES = ("ALWAYS_ALLOW", "ALWAYS_DENY", "REQUIRE_ATTESTATION")
ENFORCE_MODES = ("ENFORCED_BLOCK_AND_AUDIT_LOG", "DRYRUN_AUDIT_LOG_ONLY")
# Google-maintained images the global policy allows (globalPolicyEvaluationMode=ENABLE), a representative subset.
GLOBAL_ALLOW = ["gcr.io/google_containers/*", "gcr.io/google-containers/*", "k8s.gcr.io/**", "gcr.io/stackdriver-agents/*",
                "gke.gcr.io/**", "registry.k8s.io/**"]
MAX_DECISIONS = 200


class BaError(Exception):
    def __init__(self, status, gstatus, message):
        super().__init__(message)
        self.status, self.gstatus, self.message = status, gstatus, message


@dataclass
class Resp:
    status: int = 200
    body: bytes = b""
    headers: dict = field(default_factory=dict)
    media_type: str = "application/json"


def _now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def state(store) -> dict:
    s = getattr(store, "binauthz", None)
    if s is None:
        s = {"policies": {}, "attestors": {}, "occurrences": {}, "decisions": []}
        store.binauthz = s
    s.setdefault("cv", [])
    return s


# ── pure-Python ECDSA P-256 verify / sign (RFC 6979-free test signer uses a fixed nonce derivation) ─────────
_P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
_A = _P - 3
_GX = 0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296
_GY = 0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5
# SubjectPublicKeyInfo prefix of a P-256 key (id-ecPublicKey, prime256v1, 65-byte uncompressed point).
_SPKI_P256 = bytes.fromhex("3059301306072a8648ce3d020106082a8648ce3d030107034200")


def _add(p, q):
    if p is None:
        return q
    if q is None:
        return p
    if p[0] == q[0] and (p[1] + q[1]) % _P == 0:
        return None
    if p == q:
        lam = (3 * p[0] * p[0] + _A) * pow(2 * p[1], -1, _P) % _P
    else:
        lam = (q[1] - p[1]) * pow(q[0] - p[0], -1, _P) % _P
    x = (lam * lam - p[0] - q[0]) % _P
    return x, (lam * (p[0] - x) - p[1]) % _P


def _mul(k, p):
    r = None
    while k:
        if k & 1:
            r = _add(r, p)
        p = _add(p, p)
        k >>= 1
    return r


_B = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B


def _der_len(b, i):
    n = b[i]
    i += 1
    if n < 0x80:
        return n, i
    k = n & 0x7F
    return int.from_bytes(b[i:i + k], "big"), i + k


def _der_read(b, i, tag):
    if i >= len(b) or b[i] != tag:
        raise ValueError("bad DER")
    n, i = _der_len(b, i + 1)
    return b[i:i + n], i + n


def parse_signature(sig: bytes):
    seq, _ = _der_read(sig, 0, 0x30)
    r, i = _der_read(seq, 0, 0x02)
    s, _ = _der_read(seq, i, 0x02)
    return int.from_bytes(r, "big"), int.from_bytes(s, "big")


def _der_int(v):
    b = v.to_bytes((v.bit_length() + 7) // 8 or 1, "big")
    if b[0] & 0x80:
        b = b"\x00" + b
    return b"\x02" + bytes([len(b)]) + b


def encode_signature(r, s):
    body = _der_int(r) + _der_int(s)
    return b"\x30" + bytes([len(body)]) + body


def pem_to_point(pem: str):
    """(x, y) of a P-256 PKIX/SPKI PEM public key; ValueError otherwise."""
    m = re.search(r"-----BEGIN PUBLIC KEY-----(.*?)-----END PUBLIC KEY-----", pem or "", re.S)
    if not m:
        raise ValueError("publicKeyPem must be a PEM 'PUBLIC KEY' (PKIX) block")
    der = base64.b64decode("".join(m.group(1).split()))
    if not der.startswith(_SPKI_P256) or len(der) != len(_SPKI_P256) + 65 or der[len(_SPKI_P256)] != 4:
        raise ValueError("only ECDSA P-256 (prime256v1) PKIX public keys are supported")
    pt = der[len(_SPKI_P256) + 1:]
    x, y = int.from_bytes(pt[:32], "big"), int.from_bytes(pt[32:], "big")
    if (y * y - x * x * x - _A * x - _B) % _P:
        raise ValueError("public key point is not on the P-256 curve")
    return x, y


def point_to_pem(pt) -> str:
    der = _SPKI_P256 + b"\x04" + pt[0].to_bytes(32, "big") + pt[1].to_bytes(32, "big")
    b = base64.b64encode(der).decode()
    return "-----BEGIN PUBLIC KEY-----\n" + "\n".join(b[i:i + 64] for i in range(0, len(b), 64)) + "\n-----END PUBLIC KEY-----\n"


def ecdsa_verify(pt, message: bytes, sig_der: bytes) -> bool:
    try:
        r, s = parse_signature(sig_der)
    except Exception:
        return False
    if not (1 <= r < _N and 1 <= s < _N):
        return False
    z = int.from_bytes(hashlib.sha256(message).digest(), "big")
    w = pow(s, -1, _N)
    q = _add(_mul(z * w % _N, (_GX, _GY)), _mul(r * w % _N, pt))
    return q is not None and q[0] % _N == r


def ecdsa_sign(priv: int, message: bytes) -> bytes:
    """Deterministic-nonce signer (tests / the console's 'sign with a demo key' helper); not a hardened signer."""
    return ecdsa_sign_digest(priv, hashlib.sha256(message).digest())


def ecdsa_sign_digest(priv: int, digest: bytes) -> bytes:
    """Sign a precomputed SHA-256 digest (what Cloud KMS asymmetricSign does)."""
    z = int.from_bytes(digest, "big")
    k_seed = hashlib.sha256(priv.to_bytes(32, "big") + digest).digest()
    k = int.from_bytes(k_seed, "big") % (_N - 1) + 1
    while True:
        x, _ = _mul(k, (_GX, _GY))
        r = x % _N
        s = pow(k, -1, _N) * (z + r * priv) % _N
        if r and s:
            return encode_signature(r, s)
        k = k % (_N - 1) + 1


def public_point(priv: int):
    return _mul(priv, (_GX, _GY))


def key_id(pem: str) -> str:
    der = base64.b64decode("".join(re.search(r"-----BEGIN PUBLIC KEY-----(.*?)-----END", pem, re.S).group(1).split()))
    return "ni:///sha-256;" + base64.urlsafe_b64encode(hashlib.sha256(der).digest()).decode().rstrip("=")


def container_payload(image_ref: str, digest: str) -> bytes:
    """The 'Google cloud binauthz container signature' simple-signing payload gcloud signs."""
    return json.dumps({"critical": {"identity": {"docker-reference": image_ref},
                                     "image": {"docker-manifest-digest": digest},
                                     "type": "Google cloud binauthz container signature"}}, separators=(",", ":")).encode()


# ── names / validation ───────────────────────────────────────────────────
_ID = re.compile(r"^[a-zA-Z][a-zA-Z0-9-_.]{0,99}$")


def _b64(s, what):
    try:
        return base64.b64decode(s or "", validate=False)
    except Exception:
        raise BaError(400, "INVALID_ARGUMENT", "%s is not valid base64." % what)


def _norm_policy_name(project, platform, pid):
    return "projects/%s/policy" % project if not platform else "projects/%s/platforms/%s/policies/%s" % (project, platform, pid)


def _validate_rule(rule, where, attestors, project):
    if not isinstance(rule, dict):
        raise BaError(400, "INVALID_ARGUMENT", "%s must be an object." % where)
    mode = rule.get("evaluationMode")
    if mode not in EVAL_MODES:
        raise BaError(400, "INVALID_ARGUMENT", "%s.evaluationMode must be one of %s." % (where, ", ".join(EVAL_MODES)))
    if rule.get("enforcementMode") not in ENFORCE_MODES:
        raise BaError(400, "INVALID_ARGUMENT", "%s.enforcementMode must be one of %s." % (where, ", ".join(ENFORCE_MODES)))
    req = rule.get("requireAttestationsBy") or []
    if mode == "REQUIRE_ATTESTATION" and not req:
        raise BaError(400, "INVALID_ARGUMENT", "%s.requireAttestationsBy is required for REQUIRE_ATTESTATION." % where)
    if mode != "REQUIRE_ATTESTATION" and req:
        raise BaError(400, "INVALID_ARGUMENT", "%s.requireAttestationsBy is only valid with REQUIRE_ATTESTATION." % where)
    for a in req:
        if a not in attestors:
            raise BaError(400, "INVALID_ARGUMENT", "Attestor %s does not exist." % a)
    return {"evaluationMode": mode, "enforcementMode": rule["enforcementMode"], **({"requireAttestationsBy": list(req)} if req else {})}


def _validate_policy(st, project, body, name):
    if not isinstance(body, dict):
        raise BaError(400, "INVALID_ARGUMENT", "Policy body must be an object.")
    out = {"name": name, "globalPolicyEvaluationMode": body.get("globalPolicyEvaluationMode") or "ENABLE"}
    if out["globalPolicyEvaluationMode"] not in ("ENABLE", "DISABLE"):
        raise BaError(400, "INVALID_ARGUMENT", "globalPolicyEvaluationMode must be ENABLE or DISABLE.")
    is_gke_platform = "/platforms/gke/policies/" in name
    if is_gke_platform:
        if "gkePolicy" not in body:
            raise BaError(400, "INVALID_ARGUMENT", "gkePolicy is required for a GKE platform policy.")
        out["gkePolicy"] = _validate_gke_policy(body["gkePolicy"])
        out["updateTime"] = _now()
        if body.get("description"):
            out["description"] = str(body["description"])
        out.pop("globalPolicyEvaluationMode", None)
        return out
    if "defaultAdmissionRule" not in body:
        raise BaError(400, "INVALID_ARGUMENT", "defaultAdmissionRule is required.")
    out["defaultAdmissionRule"] = _validate_rule(body["defaultAdmissionRule"], "defaultAdmissionRule", st["attestors"], project)
    pats = []
    for w in body.get("admissionWhitelistPatterns") or []:
        if not isinstance(w, dict) or not w.get("namePattern"):
            raise BaError(400, "INVALID_ARGUMENT", "admissionWhitelistPatterns[].namePattern is required.")
        pats.append({"namePattern": str(w["namePattern"])})
    if pats:
        out["admissionWhitelistPatterns"] = pats
    for kind in ("clusterAdmissionRules", "kubernetesNamespaceAdmissionRules", "kubernetesServiceAccountAdmissionRules", "istioServiceIdentityAdmissionRules"):
        m = body.get(kind)
        if m is not None:
            if not isinstance(m, dict):
                raise BaError(400, "INVALID_ARGUMENT", "%s must be a map." % kind)
            out[kind] = {k: _validate_rule(v, "%s[%s]" % (kind, k), st["attestors"], project) for k, v in m.items()}
    if body.get("description"):
        out["description"] = str(body["description"])
    out["updateTime"] = _now()
    return out


def _validate_attestor(project, aid, body, kms=None):
    if not isinstance(body, dict):
        raise BaError(400, "INVALID_ARGUMENT", "Attestor body must be an object.")
    note = (body.get("userOwnedGrafeasNote") or {})
    if not note.get("noteReference"):
        raise BaError(400, "INVALID_ARGUMENT", "userOwnedGrafeasNote.noteReference is required.")
    if not re.match(r"^projects/[^/]+/notes/[^/]+$", note["noteReference"]):
        raise BaError(400, "INVALID_ARGUMENT", "noteReference must look like projects/P/notes/N.")
    keys = []
    for k in note.get("publicKeys") or []:
        pk = k.get("pkixPublicKey") or {}
        alg = pk.get("signatureAlgorithm") or "ECDSA_P256_SHA256"
        if alg not in ("ECDSA_P256_SHA256", "EC_SIGN_P256_SHA256"):
            raise BaError(400, "INVALID_ARGUMENT", "signatureAlgorithm %s is not supported by this simulator (ECDSA_P256_SHA256 / EC_SIGN_P256_SHA256 only)." % alg)
        pem = pk.get("publicKeyPem")
        kid = k.get("id") or ""
        kv = kms_version(kid)
        if kv and not pem:                     # a Cloud KMS key: the public key comes from the KMS core
            pem = _kms_public_pem(kms, kv)
            if not pem:
                raise BaError(400, "INVALID_ARGUMENT", "Cloud KMS key version %s was not found or is not an EC_SIGN_P256_SHA256 key." % kv)
        try:
            pem_to_point(pem)
        except ValueError as e:
            raise BaError(400, "INVALID_ARGUMENT", str(e))
        keys.append({"id": kid or key_id(pem), "comment": k.get("comment", ""),
                     "pkixPublicKey": {"publicKeyPem": pem, "signatureAlgorithm": alg}})
    gnote = {"noteReference": note["noteReference"], "publicKeys": keys}
    if note.get("delegationServiceAccountEmail"):
        gnote["delegationServiceAccountEmail"] = note["delegationServiceAccountEmail"]
    return {"name": "projects/%s/attestors/%s" % (project, aid), "description": body.get("description", ""),
            "userOwnedGrafeasNote": gnote, "updateTime": _now()}


# ── Cloud KMS-backed attestor keys ───────────────────────────────────────
_KMS_ID = re.compile(r"^(?://cloudkms\.googleapis\.com/v1/)?(projects/[^/]+/locations/[^/]+/keyRings/[^/]+/cryptoKeys/[^/]+/cryptoKeyVersions/[^/]+)$")


def kms_version(key_id_):
    m = _KMS_ID.match(str(key_id_ or ""))
    return m.group(1) if m else ""


def _kms_public_pem(kms, version):
    """Public key (PEM) of a Cloud KMS EC_SIGN_P256_SHA256 version, or None when KMS is unavailable / the version is missing or not enabled."""
    if not callable(kms):
        return None
    try:
        st_, js = kms("GET", "/v1/%s:getPublicKey" % version, None)
    except Exception:  # noqa: BLE001
        return None
    return js.get("pem") if st_ == 200 and js.get("algorithm") == "EC_SIGN_P256_SHA256" else None


# ── attestation verification ─────────────────────────────────────────────
def _verify_occurrence(attestor, occ, digest, kms=None):
    """True if the occurrence carries a signature by one of the attestor's keys over a payload naming ``digest``."""
    att = occ.get("attestation") or {}
    payload = _b64(att.get("serializedPayload"), "serializedPayload")
    try:
        pd = json.loads(payload.decode("utf-8"))
        if pd["critical"]["image"]["docker-manifest-digest"] != digest:
            return False
    except Exception:
        return False
    keys = attestor["userOwnedGrafeasNote"]["publicKeys"]
    for sg in att.get("signatures") or []:
        sig = _b64(sg.get("signature"), "signature")
        for k in keys:
            if sg.get("publicKeyId") and k["id"] and sg["publicKeyId"] != k["id"] and not (kms_version(sg["publicKeyId"]) and kms_version(sg["publicKeyId"]) == kms_version(k["id"])):
                continue
            pem = k["pkixPublicKey"]["publicKeyPem"]
            kv = kms_version(k["id"])
            if kv and callable(kms):          # KMS-backed key: must still be an ENABLED version; its CURRENT public key verifies
                pem = _kms_public_pem(kms, kv)
                if not pem:
                    continue
            if ecdsa_verify(pem_to_point(pem), payload, sig):
                return True
    return False


# ── SLSA build provenance (Cloud Build -> Container Analysis BUILD occurrence) ───────────────────────────
BUILDER_ID = "https://cloudbuild.googleapis.com/GoogleHostedWorker"
SLSA_PREDICATE = "https://slsa.dev/provenance/v0.1"
INTOTO_TYPE = "application/vnd.in-toto+json"
TRUSTED_BUILDERS = ("GOOGLE_CLOUD_BUILD",)


def _builder_priv(st):
    """The simulated Cloud Build builder signing key (P-256), generated on first use and kept in the Binary Authorization state."""
    k = st.get("builderKey")
    if not k:
        import secrets
        k = st["builderKey"] = "%064x" % (secrets.randbelow(_N - 1) + 1)
    return int(k, 16)


def builder_public_pem(store):
    return point_to_pem(public_point(_builder_priv(state(store))))


def _pae(ptype: str, payload: bytes) -> bytes:
    return b"DSSEv1 %d %s %d %s" % (len(ptype), ptype.encode(), len(payload), payload)


def record_build_provenance(store, info):
    """Store the SLSA provenance of one image a Cloud Build build pushed (info from core/gcp_cloudbuild_core._record_provenance)."""
    st = state(store)
    dg = str(info["digest"])
    ref = re.sub(r"@sha256:[0-9a-f]{64}$", "", re.sub(r":[^/:@]+$", "", str(info["image"])))
    uri = "https://%s@%s" % (ref, dg)
    mat = []
    if info.get("sourceUri"):
        mat.append({"uri": "git+" + info["sourceUri"] + ("@" + info["sourceRef"] if info.get("sourceRef") else ""),
                    "digest": {"sha1": info["sourceCommit"]} if info.get("sourceCommit") else {}})
    recipe = {"type": "https://cloudbuild.googleapis.com/CloudBuildYaml@v0.1", "arguments": {}, "environment": {"projectId": info["project"]}}
    if info.get("configFile") and mat:
        recipe.update({"definedInMaterial": "0", "entryPoint": info["configFile"]})
    stmt = {"_type": "https://in-toto.io/Statement/v0.1", "predicateType": SLSA_PREDICATE,
            "subject": [{"name": ref, "digest": {"sha256": dg.split(":", 1)[-1]}}],
            "predicate": {"builder": {"id": BUILDER_ID + "@v0.3"}, "recipe": recipe,
                          "metadata": {"buildInvocationId": info["buildId"], "buildStartedOn": info.get("startTime") or _now(), "buildFinishedOn": info.get("finishTime") or _now(),
                                       "completeness": {"parameters": True, "environment": False, "materials": False}, "reproducible": False},
                          "materials": mat}}
    payload = json.dumps(stmt, separators=(",", ":"), sort_keys=True).encode()
    priv = _builder_priv(st)
    sig = ecdsa_sign(priv, _pae(INTOTO_TYPE, payload))
    kid = key_id(point_to_pem(public_point(priv)))
    name = "projects/%s/occurrences/%s" % (info["project"], hashlib.sha256((uri + info["buildId"]).encode()).hexdigest()[:16])
    st["occurrences"][name] = {"name": name, "resourceUri": uri, "noteName": "projects/%s/notes/build-%s" % (info["project"], info["buildId"]), "kind": "BUILD",
                               "build": {"intotoStatement": stmt, "provenance": {"id": info["buildId"], "projectId": info["project"], "builderVersion": "v0.3"}},
                               "envelope": {"payload": base64.b64encode(payload).decode(), "payloadType": INTOTO_TYPE,
                                            "signatures": [{"sig": base64.b64encode(sig).decode(), "keyid": kid}]},
                               "createTime": _now(), "updateTime": _now()}
    return name


def _slsa_repo_ok(patterns, uri):
    """Patterns match the repository URL without scheme (and without the @ref), as documented for trustedSourceRepoPatterns."""
    u = re.sub(r"@(?:refs/.*|[^/@]*)$", "", re.sub(r"^(?:git\+)?[a-z+]+://", "", str(uri)))
    return any(_pattern_re(p).match(u) or _pattern_re(p).match(u + "/") for p in patterns)


def _verify_provenance(st, occ, digest, rule):
    """-> (ok, why) for one BUILD occurrence against one slsaCheck rule."""
    env = occ.get("envelope") or {}
    try:
        payload = base64.b64decode(env["payload"])
        sig = base64.b64decode(env["signatures"][0]["sig"])
        stmt = json.loads(payload)
    except Exception:  # noqa: BLE001
        return False, "provenance envelope is malformed"
    if env.get("payloadType") != INTOTO_TYPE or not ecdsa_verify(public_point(_builder_priv(st)), _pae(INTOTO_TYPE, payload), sig):
        return False, "provenance signature does not verify against the trusted builder %s" % rule.get("trustedBuilder")
    if not any(sj.get("digest", {}).get("sha256") == digest.split(":", 1)[-1] for sj in stmt.get("subject") or []):
        return False, "provenance subject does not name %s" % digest
    pred = stmt.get("predicate") or {}
    if not str((pred.get("builder") or {}).get("id", "")).startswith(BUILDER_ID):
        return False, "provenance builder %s is not the trusted builder" % (pred.get("builder") or {}).get("id")
    mats = pred.get("materials") or []
    recipe = pred.get("recipe") or {}
    if rule.get("configBasedBuildRequired"):
        dim = recipe.get("definedInMaterial")
        if dim is None or not str(dim).isdigit() or int(dim) >= len(mats) or not recipe.get("entryPoint"):
            return False, "the build was not run from a top-level build configuration (configBasedBuildRequired)"
        cfg_uris = [mats[int(dim)]["uri"]]
    else:
        cfg_uris = [m_["uri"] for m_ in mats]
    pats = rule.get("trustedSourceRepoPatterns") or []
    if pats and not any(_slsa_repo_ok(pats, u) for u in cfg_uris):
        return False, "source repository %s does not match trustedSourceRepoPatterns" % (", ".join(cfg_uris) or "(none)")
    return True, "SLSA provenance verified (build %s, source %s)" % (occ["build"]["provenance"]["id"], ", ".join(cfg_uris) or "none")


def _slsa_check(st, body, digest):
    if not digest:
        return False, "image has no resolvable digest, so no SLSA provenance can match"
    why = []
    for i, rule in enumerate(body.get("rules") or []):
        projects = set((rule.get("attestationSource") or {}).get("containerAnalysisAttestationProjects") or [])
        found = False
        for occ in st["occurrences"].values():
            if occ.get("kind") != "BUILD" or not occ.get("resourceUri", "").endswith(digest):
                continue
            op = occ.get("name", "").split("/")[1] if occ.get("name", "").startswith("projects/") else ""
            if projects and op not in projects:
                continue
            found = True
            ok, w = _verify_provenance(st, occ, digest, rule)
            if ok:
                return True, "rule %d: %s" % (i, w)
            why.append("rule %d: %s" % (i, w))
        if not found:
            why.append("rule %d: no SLSA provenance attestation for %s in the attestation source projects" % (i, digest))
    return False, "; ".join(why) or "no slsaCheck rule"


def attested_by(st, attestor_name, digest, kms=None):
    a = st["attestors"].get(attestor_name)
    if a is None:
        return False
    note = a["userOwnedGrafeasNote"]["noteReference"]
    for occ in st["occurrences"].values():
        if occ.get("kind", "ATTESTATION") == "ATTESTATION" and occ.get("noteName") == note and occ.get("resourceUri", "").endswith(digest) and _verify_occurrence(a, occ, digest, kms):
            return True
    return False


def _pattern_re(p):
    out, i = "", 0
    while i < len(p):
        if p.startswith("**", i):
            out += ".*"
            i += 2
        elif p[i] == "*":
            out += "[^/]*"
            i += 1
        else:
            out += re.escape(p[i])
            i += 1
    return re.compile("^" + out + "$")


def _strip_digest(image):
    return re.split(r"[@]", image, 1)[0]


def _whitelisted(policy, image):
    base = _strip_digest(image)
    base_notag = re.sub(r":[^/:]+$", "", base)
    pats = [w["namePattern"] for w in policy.get("admissionWhitelistPatterns") or []]
    if policy.get("globalPolicyEvaluationMode", "ENABLE") == "ENABLE":
        pats += GLOBAL_ALLOW
    for p in pats:
        rx = _pattern_re(p)
        if rx.match(image) or rx.match(base) or rx.match(base_notag):
            return p
    return None


def default_policy(project):
    return {"name": "projects/%s/policy" % project, "globalPolicyEvaluationMode": "ENABLE",
            "defaultAdmissionRule": dict(DEFAULT_RULE), "updateTime": _now()}


def get_policy(st, name, project):
    if name in st["policies"]:
        return st["policies"][name]
    return default_policy(project) if name == "projects/%s/policy" % project else None


def evaluate(store, project, policy_ref, image, digest=None, platform="cloudRun", kms=None, rule=None):
    """Decision for one image: {allowed, enforced, mode, reason, policy, attestors}. ``policy_ref``: None/'' =
    project default policy, else a projects/P/platforms/cloudRun/policies/N name."""
    st = state(store)
    name = policy_ref if policy_ref else "projects/%s/policy" % project
    pol = get_policy(st, name, project)
    if pol is None:
        return {"allowed": False, "enforced": True, "mode": "MISSING_POLICY", "policy": name, "image": image, "decision": "DENY",
                "reason": "Binary Authorization policy %s does not exist." % name}
    kms = kms or getattr(store, "_ba_kms", None)
    rule = rule or pol.get("defaultAdmissionRule") or dict(DEFAULT_RULE)
    base = {"policy": name, "image": image, "digest": digest or "", "mode": rule["evaluationMode"],
            "enforcementMode": rule["enforcementMode"]}
    return _decide(base, _decide_core(st, pol, rule, image, digest, kms))


def _decide(base, d):
    out = {**base, **d}
    out["decision"] = "ALLOW" if out["allowed"] else ("DENY" if out["enforced"] else "DRYRUN_DENY")
    return out


def _decide_core(st, pol, rule, image, digest, kms):
    hit = _whitelisted(pol, image)
    if hit:
        return {"allowed": True, "enforced": False, "reason": "Image matches admission allowlist pattern %s." % hit, "exempt": True}
    mode = rule["evaluationMode"]
    if mode == "ALWAYS_ALLOW":
        return {"allowed": True, "enforced": False, "reason": "Policy allows all images."}
    if mode == "ALWAYS_DENY":
        return {"allowed": False, "enforced": rule["enforcementMode"] == "ENFORCED_BLOCK_AND_AUDIT_LOG",
                "reason": "Denied by Binary Authorization default admission rule (ALWAYS_DENY)."}
    missing = []
    for a in rule.get("requireAttestationsBy") or []:
        if not digest or not attested_by(st, a, digest, kms):
            missing.append(a)
    if not missing:
        return {"allowed": True, "enforced": False, "reason": "All required attestors have verified attestations."}
    why = "Denied by Binary Authorization default admission rule. Image %s denied by %s: " % (image, ", ".join(missing))
    why += "No attestations found that were valid and signed by a key trusted by the attestor." if digest else "image could not be resolved to a digest."
    return {"allowed": False, "enforced": rule["enforcementMode"] == "ENFORCED_BLOCK_AND_AUDIT_LOG", "reason": why, "missingAttestors": missing}


def _record(st, project, decision):
    st["decisions"].append({"time": _now(), "project": project, **{k: v for k, v in decision.items()}})
    del st["decisions"][:-MAX_DECISIONS]


def _emit(store, event):
    """Hand one audit event to the platform (Cloud Audit Logs + SCC): store._ba_emit, set by the router. Never raises."""
    fn = getattr(store, "_ba_emit", None)
    if callable(fn):
        try:
            fn(event)
        except Exception:  # noqa: BLE001
            pass


BREAKGLASS_RUN = "run.googleapis.com/binary-authorization-breakglass"
BREAKGLASS_POD = "alpha.image-policy.k8s.io/break-glass"


def _digest_of(img, resolver):
    m = re.search(r"@(sha256:[0-9a-f]{64})$", img)
    if m:
        return m.group(1)
    if callable(resolver):
        try:
            return resolver(img)
        except Exception:  # noqa: BLE001
            return None
    return None


def enforce(store, project, binauthz, images, resolver=None, label="revision", breakglass="", resource="", platform="cloudRun", kms=None):
    """Called by Cloud Run before a revision is created. ``binauthz``: the service's binaryAuthorization field
    ({useDefault:true} | {policy:...} | None, optionally breakglassJustification). Raises BaError(FAILED_PRECONDITION) when a decision is
    enforced. A service without the field is not subject to Binary Authorization (as on Cloud Run). ``breakglass``: the
    run.googleapis.com/binary-authorization-breakglass annotation value (a justification) - the policy is bypassed and the bypass audited."""
    if not binauthz:
        return []
    ref = None if binauthz.get("useDefault") else binauthz.get("policy")
    breakglass = breakglass or binauthz.get("breakglassJustification") or ""
    st = state(store)
    out = []
    for img in images:
        dg = _digest_of(img, resolver)
        if breakglass:
            d = _decide({"policy": ref or "projects/%s/policy" % project, "image": img, "digest": dg or "", "mode": "BREAKGLASS", "enforcementMode": ""},
                        {"allowed": True, "enforced": False, "breakglass": True, "reason": "Breakglass: policy bypassed (%s)." % breakglass})
            d["decision"] = "BREAKGLASS"
        else:
            d = evaluate(store, project, ref, img, dg, kms=kms)
        _record(st, project, d)
        _emit(store, {"kind": "admission", "platform": platform, "project": project, "resource": resource, "decision": d})
        out.append(d)
        if not d["allowed"] and d["enforced"]:
            raise BaError(400, "FAILED_PRECONDITION", "Binary Authorization denied the %s: %s" % (label, d["reason"]))
    return out


# ── GKE admission ────────────────────────────────────────────────────────
GKE_ACTIVE_MODES = ("PROJECT_SINGLETON_POLICY_ENFORCE", "POLICY_BINDINGS_AND_PROJECT_SINGLETON_POLICY_ENFORCE")
GKE_CV_MODES = ("POLICY_BINDINGS", "POLICY_BINDINGS_AND_PROJECT_SINGLETON_POLICY_ENFORCE")


def cluster_modes(cluster):
    """-> (admission_enforced, continuous_validation_enabled, [platform policy names]) for a GKE cluster document."""
    b = (cluster or {}).get("binaryAuthorization") or {}
    mode = b.get("evaluationMode") or ("PROJECT_SINGLETON_POLICY_ENFORCE" if b.get("enabled") else "DISABLED")
    return (mode in GKE_ACTIVE_MODES, mode in GKE_CV_MODES, [x.get("name") for x in b.get("policyBindings") or [] if x.get("name")])


def _gke_rule(pol, location, cluster_id, ns, sa):
    """Most specific admission rule wins: service account (ns:sa) > namespace > cluster (location.cluster) > default."""
    for kind, key in (("kubernetesServiceAccountAdmissionRules", "%s:%s" % (ns, sa)), ("kubernetesNamespaceAdmissionRules", ns),
                      ("clusterAdmissionRules", "%s.%s" % (location, cluster_id))):
        r = (pol.get(kind) or {}).get(key)
        if r:
            return r, kind
    return pol["defaultAdmissionRule"], "defaultAdmissionRule"


def pod_images(spec):
    spec = spec or {}
    return [c.get("image", "") for k in ("initContainers", "containers", "ephemeralContainers") for c in spec.get(k) or [] if c.get("image")]


def gke_admit(store, project, location, cluster_id, cluster, ns, sa, pod_name, pod_spec, annotations=None, resolver=None, kms=None, record=True):
    """Pod admission on a GKE cluster. -> {"subject": bool, "allowed": bool, "message": str, "decisions": [...]}. ``subject`` False when the
    cluster's binaryAuthorization does not enforce the project singleton policy (the pod is not evaluated)."""
    admit, _cv, _b = cluster_modes(cluster)
    if not admit:
        return {"subject": False, "allowed": True, "message": "", "decisions": []}
    st = state(store)
    name = "projects/%s/policy" % project
    pol = get_policy(st, name, project)
    images = pod_images(pod_spec)
    bg = (annotations or {}).get(BREAKGLASS_POD)
    breakglass = str(bg).lower() in ("true", "1", "yes") if bg is not None else False
    rule, rule_kind = _gke_rule(pol, location, cluster_id, ns or "default", sa or "default")
    res = "projects/%s/locations/%s/clusters/%s/namespaces/%s/pods/%s" % (project, location, cluster_id, ns, pod_name)
    decisions = []
    for img in images:
        dg = _digest_of(img, resolver)
        if breakglass:
            d = _decide({"policy": name, "image": img, "digest": dg or "", "mode": "BREAKGLASS", "enforcementMode": ""},
                        {"allowed": True, "enforced": False, "breakglass": True, "reason": "Breakglass annotation %s=true: policy bypassed." % BREAKGLASS_POD})
            d["decision"] = "BREAKGLASS"
        else:
            d = evaluate(store, project, None, img, dg, platform="gke", kms=kms, rule=rule)
            d["ruleSource"] = rule_kind
        decisions.append(d)
        if record:
            _record(st, project, dict(d, platform="gke", resource=res))
            _emit(store, {"kind": "admission", "platform": "gke", "project": project, "resource": res, "cluster": "%s.%s" % (location, cluster_id),
                          "namespace": ns, "pod": pod_name, "decision": d})
    bad = [d for d in decisions if not d["allowed"] and d["enforced"]]
    msg = ""
    if bad:
        msg = "; ".join(d["reason"] for d in bad)
    return {"subject": True, "allowed": not bad, "message": msg, "decisions": decisions}


# ── GKE platform policy (continuous validation) ──────────────────────────
_SEVERITY_RANK = {"MINIMAL": 1, "LOW": 2, "MEDIUM": 3, "HIGH": 4, "CRITICAL": 5}
_MAX_ALLOWED = {"MAXIMUM_ALLOWED_SEVERITY_UNSPECIFIED": 0, "BLOCK_ALL": 0, "MINIMAL": 1, "LOW": 2, "MEDIUM": 3, "HIGH": 4, "CRITICAL": 5, "ALLOW_ALL": 99}
_CHECK_KEYS = ("imageFreshnessCheck", "trustedDirectoryCheck", "simpleSigningAttestationCheck", "vulnerabilityCheck", "slsaCheck")


def _validate_gke_policy(gp):
    if not isinstance(gp, dict):
        raise BaError(400, "INVALID_ARGUMENT", "gkePolicy must be an object.")
    out = {}
    al = (gp.get("imageAllowlist") or {}).get("allowPattern") or []
    if al:
        out["imageAllowlist"] = {"allowPattern": [str(x) for x in al]}
    sets = []
    for i, cs in enumerate(gp.get("checkSets") or []):
        w = "gkePolicy.checkSets[%d]" % i
        if not isinstance(cs, dict):
            raise BaError(400, "INVALID_ARGUMENT", "%s must be an object." % w)
        o = {"displayName": str(cs.get("displayName") or "check-set-%d" % i)}
        sc = cs.get("scope") or {}
        if sc:
            if bool(sc.get("kubernetesNamespace")) == bool(sc.get("kubernetesServiceAccount")):
                raise BaError(400, "INVALID_ARGUMENT", "%s.scope needs exactly one of kubernetesNamespace or kubernetesServiceAccount." % w)
            o["scope"] = {k: str(sc[k]) for k in ("kubernetesNamespace", "kubernetesServiceAccount") if sc.get(k)}
        if (cs.get("imageAllowlist") or {}).get("allowPattern"):
            o["imageAllowlist"] = {"allowPattern": [str(x) for x in cs["imageAllowlist"]["allowPattern"]]}
        checks = []
        for j, ck in enumerate(cs.get("checks") or []):
            kinds = [k for k in _CHECK_KEYS if k in ck]
            if len(kinds) != 1:
                raise BaError(400, "INVALID_ARGUMENT", "%s.checks[%d] needs exactly one of %s." % (w, j, ", ".join(_CHECK_KEYS)))
            k = kinds[0]
            body = ck[k]
            if k == "slsaCheck":
                rules = body.get("rules") if isinstance(body, dict) else None
                if not isinstance(rules, list) or not rules:
                    raise BaError(400, "INVALID_ARGUMENT", "%s.checks[%d].slsaCheck.rules is required (at least one rule)." % (w, j))
                for ri, ru in enumerate(rules):
                    rw = "%s.checks[%d].slsaCheck.rules[%d]" % (w, j, ri)
                    if not isinstance(ru, dict) or ru.get("trustedBuilder") not in TRUSTED_BUILDERS:
                        raise BaError(400, "INVALID_ARGUMENT", "%s.trustedBuilder must be one of %s." % (rw, ", ".join(TRUSTED_BUILDERS)))
                    for fld in ("trustedSourceRepoPatterns",):
                        if not all(isinstance(x, str) and x and "://" not in x for x in ru.get(fld) or []):
                            raise BaError(400, "INVALID_ARGUMENT", "%s.%s patterns must be non-empty and must not include a scheme." % (rw, fld))
                    if ru.get("configBasedBuildRequired") is not None and not isinstance(ru["configBasedBuildRequired"], bool):
                        raise BaError(400, "INVALID_ARGUMENT", "%s.configBasedBuildRequired must be a boolean." % rw)
            if k == "imageFreshnessCheck" and not isinstance(body.get("maxUploadAgeDays"), int):
                raise BaError(400, "INVALID_ARGUMENT", "%s.checks[%d].imageFreshnessCheck.maxUploadAgeDays must be an integer." % (w, j))
            if k == "trustedDirectoryCheck" and not body.get("trustedDirPatterns"):
                raise BaError(400, "INVALID_ARGUMENT", "%s.checks[%d].trustedDirectoryCheck.trustedDirPatterns is required." % (w, j))
            if k == "vulnerabilityCheck":
                for f in ("maximumFixableSeverity", "maximumUnfixableSeverity"):
                    if body.get(f, "ALLOW_ALL") not in _MAX_ALLOWED:
                        raise BaError(400, "INVALID_ARGUMENT", "%s.checks[%d].vulnerabilityCheck.%s is not a valid severity." % (w, j, f))
            if k == "simpleSigningAttestationCheck":
                for a in body.get("attestationAuthenticators") or []:
                    for pk in (a.get("pkixPublicKeySet") or {}).get("pkixPublicKeys") or []:
                        try:
                            pem_to_point(pk.get("publicKeyPem"))
                        except ValueError as e:
                            raise BaError(400, "INVALID_ARGUMENT", "%s.checks[%d]: %s" % (w, j, e))
            checks.append({"displayName": str(ck.get("displayName") or "%s-%d" % (k, j)), k: body})
        o["checks"] = checks
        sets.append(o)
    out["checkSets"] = sets
    return out


def _any_pattern(patterns, image):
    base = _strip_digest(image)
    notag = re.sub(r":[^/:]+$", "", base)
    return next((p for p in patterns if any(_pattern_re(p).match(x) for x in (image, base, notag))), None)


def _check_image(st, kind, body, image, digest, ctx):
    """-> (conformant bool, explanation)."""
    if kind == "trustedDirectoryCheck":
        hit = _any_pattern(body.get("trustedDirPatterns") or [], image)
        return (True, "image is in trusted directory %s" % hit) if hit else (False, "image %s is not in a trusted directory" % image)
    if kind == "imageFreshnessCheck":
        t = ctx["upload_time"](image) if callable(ctx.get("upload_time")) else None
        if not t:
            return False, "upload time of %s is unknown" % image
        try:
            age = (datetime.datetime.now(datetime.timezone.utc) - datetime.datetime.fromisoformat(str(t).replace("Z", "+00:00"))).days
        except Exception:  # noqa: BLE001
            return False, "upload time %r is not valid" % t
        return (age <= int(body["maxUploadAgeDays"]), "image is %d days old (maximum %d)" % (age, int(body["maxUploadAgeDays"])))
    if kind == "simpleSigningAttestationCheck":
        if not digest:
            return False, "image %s has no resolvable digest, so no attestation can match" % image
        projects = set(body.get("containerAnalysisAttestationProjects") or [])
        for occ in st["occurrences"].values():
            op = occ.get("name", "").split("/")[1] if occ.get("name", "").startswith("projects/") else ""
            if occ.get("kind", "ATTESTATION") != "ATTESTATION" or projects and op not in projects or not occ.get("resourceUri", "").endswith(digest):
                continue
            for au in body.get("attestationAuthenticators") or []:
                keys = [{"id": k.get("keyId") or "", "pkixPublicKey": {"publicKeyPem": k["publicKeyPem"]}}
                        for k in (au.get("pkixPublicKeySet") or {}).get("pkixPublicKeys") or []]
                if _verify_occurrence({"userOwnedGrafeasNote": {"publicKeys": keys}}, occ, digest, ctx.get("kms")):
                    return True, "attestation verified by authenticator %s" % au.get("displayName", "")
        return False, "no verifiable attestation by a trusted authenticator for %s" % digest
    if kind == "slsaCheck":
        return _slsa_check(st, body, digest)
    if kind == "vulnerabilityCheck":
        vulns = ctx["vuln"](None) if callable(ctx.get("vuln")) else []
        mine = [o for o in vulns if digest and str(o.get("resourceUri", "")).endswith(digest) or o.get("resourceUri", "").endswith(image)]
        allowed, blocked = set(body.get("allowedCves") or []), set(body.get("blockedCves") or [])
        for o in mine:
            v = o.get("vulnerability") or {}
            cve = v.get("shortDescription") or o.get("noteName", "").rsplit("/", 1)[-1]
            if cve in blocked:
                return False, "%s is a blocked CVE" % cve
            if cve in allowed:
                continue
            fixable = bool((v.get("packageIssue") or [{}])[0].get("fixAvailable"))
            limit = _MAX_ALLOWED.get(body.get("maximumFixableSeverity" if fixable else "maximumUnfixableSeverity", "ALLOW_ALL"), 99)
            if _SEVERITY_RANK.get(str(v.get("severity")).upper(), 0) > limit:
                return False, "%s has %s severity (%s allows up to rank %d)" % (cve, v.get("severity"), "fixable" if fixable else "unfixable", limit)
        return True, "no vulnerability above the allowed severity"
    return False, "unsupported check %s" % kind


def validate_pod(store, project, policy_name, ns, sa, images, ctx):
    """Evaluate one pod's images against a GKE platform policy. -> {"verdict", "images": [{"image","result","checkResults":[...]}]}"""
    st = state(store)
    pol = st["policies"].get(policy_name)
    if pol is None or "gkePolicy" not in pol:
        return {"verdict": "CONFORMANT", "images": [], "error": "policy %s not found" % policy_name}
    gp = pol["gkePolicy"]
    outs, bad = [], False
    for img in images:
        dg = _digest_of(img, ctx.get("resolver"))
        if _any_pattern((gp.get("imageAllowlist") or {}).get("allowPattern") or [], img):
            outs.append({"image": img, "result": "ALLOW", "allowlistResult": "ALLOWLISTED", "checkResults": []})
            continue
        results = []
        for si, cs in enumerate(gp.get("checkSets") or []):
            sc = cs.get("scope") or {}
            if sc.get("kubernetesNamespace") and sc["kubernetesNamespace"] != ns:
                continue
            if sc.get("kubernetesServiceAccount") and sc["kubernetesServiceAccount"] != "%s:%s" % (ns, sa):
                continue
            if _any_pattern((cs.get("imageAllowlist") or {}).get("allowPattern") or [], img):
                continue
            for ci, ck in enumerate(cs.get("checks") or []):
                kind = next(k for k in _CHECK_KEYS if k in ck)
                ok, why = _check_image(st, kind, ck[kind], img, dg, ctx)
                results.append({"checkSetName": cs["displayName"], "checkSetIndex": str(si), "checkName": ck["displayName"], "checkIndex": str(ci),
                                "checkType": kind, "verdict": "CONFORMANT" if ok else "NON_CONFORMANT", "explanation": why})
        deny = any(r["verdict"] != "CONFORMANT" for r in results)
        bad = bad or deny
        outs.append({"image": img, "result": "DENY" if deny else "ALLOW", "checkResults": results})
    return {"verdict": "VIOLATES_POLICY" if bad else "CONFORMANT", "images": outs}


def continuous_validate(store, project, clusters, only_policy=None, only_pod=None, resolver=None, kms=None, vuln=None, upload_time=None, emit=True):
    """Re-evaluate the running pods of every CV-enabled cluster against its bound GKE platform policies. ``clusters``: [(location, cluster_id,
    cluster document, k8s data plane state)]. Violations are logged (never blocked). -> list of pod results."""
    st = state(store)
    ctx = {"resolver": resolver, "kms": kms or getattr(store, "_ba_kms", None), "vuln": vuln, "upload_time": upload_time}
    out = []
    for location, cid_, cluster, cs in clusters:
        _adm, cv, bindings = cluster_modes(cluster)
        if not cv:
            continue
        for pname in bindings:
            if only_policy and pname != only_policy:
                continue
            if not pname.startswith("projects/%s/" % project):
                continue
            for key, pod in sorted(((cs or {}).get("pods") or {}).items()):
                if only_pod and key != only_pod:
                    continue
                ns = pod["metadata"].get("namespace", "default")
                sa = (pod.get("spec") or {}).get("serviceAccountName") or "default"
                r = validate_pod(store, project, pname, ns, sa, pod_images(pod.get("spec")), ctx)
                rec = {"time": _now(), "project": project, "policy": pname, "cluster": "%s.%s" % (location, cid_), "namespace": ns,
                       "pod": pod["metadata"]["name"], "verdict": r["verdict"], "images": r["images"]}
                out.append(rec)
                if r["verdict"] != "CONFORMANT":
                    st["cv"].append(rec)
                    del st["cv"][:-MAX_DECISIONS]
                    if emit:
                        _emit(store, {"kind": "continuous_validation", "project": project, "record": rec})
    return out
# ── REST ─────────────────────────────────────────────────────────────────
def handles(path):
    return bool(re.match(r"^/v1/projects/[^/]+/(policy|attestors|platforms/[^/:]+(?:/policies)?|occurrences|continuousValidation|attestations)([/:?]|$)", path))


def _json(status, obj):
    return Resp(status, json.dumps(obj).encode())


def _err(e):
    return _json(e.status, {"error": {"code": e.status, "message": e.message, "status": e.gstatus}})


def dispatch(store, method, path, query=None, headers=None, body=b"", resolver=None, vuln=None, kms=None, clusters=None, upload_time=None):
    """``vuln(project)`` -> Container Analysis VULNERABILITY occurrences from the Artifact Registry image scans. ``kms(method, path, body)`` ->
    (status, json) talks to the Cloud KMS core (KMS-backed attestor keys, signAndCreate); ``clusters(project)`` -> [(location, cluster id, cluster,
    k8s data plane state)] for continuous validation; ``upload_time(image)`` -> ISO time (image freshness check)."""
    try:
        return _dispatch(store, method.upper(), path, query or {}, body, resolver, vuln, kms or getattr(store, "_ba_kms", None), clusters, upload_time)
    except BaError as e:
        return _err(e)


def _body(body):
    if not body:
        return {}
    try:
        v = json.loads(body.decode("utf-8") if isinstance(body, (bytes, bytearray)) else body)
    except Exception:
        raise BaError(400, "INVALID_ARGUMENT", "Request body is not valid JSON.")
    return v if isinstance(v, dict) else {}


def _sign_and_create(store, st, project, b, resolver, kms):
    """Vyomi extension mirroring `gcloud container binauthz attestations sign-and-create --keyversion`: the payload for the image digest is
    signed by a Cloud KMS EC_SIGN_P256_SHA256 key version (KMS core asymmetricSign) and stored as an ATTESTATION occurrence."""
    if not callable(kms):
        raise BaError(400, "FAILED_PRECONDITION", "Cloud KMS is not available.")
    an = b.get("attestor") or ""
    if an not in st["attestors"]:
        raise BaError(404, "NOT_FOUND", "Attestor %s not found." % an)
    art = str(b.get("artifactUrl") or "")
    dg = _digest_of(art, resolver)
    if not dg:
        raise BaError(400, "INVALID_ARGUMENT", "artifactUrl must reference an image digest, or a tag the registry can resolve.")
    kv = kms_version(b.get("keyVersion"))
    if not kv:
        raise BaError(400, "INVALID_ARGUMENT", "keyVersion must be a Cloud KMS cryptoKeyVersion resource name.")
    ref = re.sub(r"(@sha256:[0-9a-f]{64})$", "", art)
    payload = container_payload(ref, dg)
    status, js = kms("POST", "/v1/%s:asymmetricSign" % kv, {"digest": {"sha256": base64.b64encode(hashlib.sha256(payload).digest()).decode()}})
    if status != 200:
        raise BaError(status, js.get("error", {}).get("status", "FAILED_PRECONDITION"), "Cloud KMS signing failed: %s" % js.get("error", {}).get("message", status))
    att = {"serializedPayload": base64.b64encode(payload).decode(), "signatures": [{"signature": js["signature"], "publicKeyId": "//cloudkms.googleapis.com/v1/" + kv}]}
    note = st["attestors"][an]["userOwnedGrafeasNote"]["noteReference"]
    uri = ref + "@" + dg
    oid = hashlib.sha256((uri + note + js["signature"]).encode()).hexdigest()[:16]
    name = "projects/%s/occurrences/%s" % (project, oid)
    st["occurrences"][name] = {"name": name, "resourceUri": uri, "noteName": note, "kind": "ATTESTATION", "attestation": att, "createTime": _now(), "updateTime": _now()}
    return _json(200, st["occurrences"][name])


def _dispatch(store, method, path, query, body, resolver, vuln=None, kms=None, clusters=None, upload_time=None):
    st = state(store)
    m = re.match(r"^/v1/projects/([^/]+)/(.*)$", path)
    project, rest = m.group(1), m.group(2)
    verb = ""
    if ":" in rest.rsplit("/", 1)[-1]:
        rest, verb = rest.rsplit(":", 1)
    # project default policy
    if rest == "policy":
        name = "projects/%s/policy" % project
        if method == "GET" and not verb:
            return _json(200, get_policy(st, name, project))
        if method == "PUT" and not verb:
            st["policies"][name] = _validate_policy(st, project, _body(body), name)
            return _json(200, st["policies"][name])
        if verb == "evaluate" and method == "POST":   # Vyomi extension: dry-run an image against this policy
            b = _body(body)
            return _json(200, evaluate(store, project, "", b.get("image", ""), b.get("digest") or (resolver(b["image"]) if resolver and b.get("image") else None), kms=kms))
        if verb == "decisions" and method == "GET":    # Vyomi extension: the admission decision log
            return _json(200, {"decisions": [d for d in st["decisions"] if d.get("project") == project]})
        raise BaError(405, "METHOD_NOT_ALLOWED", "Unsupported %s on policy." % method)
    # platform policies
    pm = re.match(r"^platforms/([^/]+)/policies(?:/([^/]+))?$", rest)
    if pm:
        platform, pid = pm.group(1), pm.group(2)
        if platform not in ("cloudRun", "gke"):
            raise BaError(400, "INVALID_ARGUMENT", "Unknown platform %s." % platform)
        if not pid:
            if method == "GET":
                pre = "projects/%s/platforms/%s/policies/" % (project, platform)
                return _json(200, {"policies": [v for k, v in sorted(st["policies"].items()) if k.startswith(pre)]})
            if method == "POST":   # createPlatformPolicy: the body is {policy:{...}} in v1, accept both shapes
                b = _body(body)
                pid = query.get("policyId") or (b.get("policy") or b).get("name", "").rsplit("/", 1)[-1] or ""
                if not _ID.match(pid):
                    raise BaError(400, "INVALID_ARGUMENT", "policyId is required.")
                name = _norm_policy_name(project, platform, pid)
                if name in st["policies"]:
                    raise BaError(409, "ALREADY_EXISTS", "Policy %s already exists." % name)
                st["policies"][name] = _validate_policy(st, project, b.get("policy") or b, name)
                return _json(200, st["policies"][name])
            raise BaError(405, "METHOD_NOT_ALLOWED", "Unsupported %s." % method)
        name = _norm_policy_name(project, platform, pid)
        if verb == "runContinuousValidation" and method == "POST":    # Vyomi extension: validate the running pods now
            if platform != "gke" or "gkePolicy" not in st["policies"].get(name, {}):
                raise BaError(404, "NOT_FOUND", "GKE platform policy %s not found." % name)
            res = continuous_validate(store, project, clusters(project) if callable(clusters) else [], only_policy=name, resolver=resolver, kms=kms, vuln=vuln, upload_time=upload_time)
            return _json(200, {"results": res, "violations": sum(1 for r in res if r["verdict"] != "CONFORMANT")})
        if verb == "evaluate" and method == "POST":
            b = _body(body)
            return _json(200, evaluate(store, project, name, b.get("image", ""), b.get("digest") or (resolver(b["image"]) if resolver and b.get("image") else None), kms=kms))
        if method == "GET":
            if name not in st["policies"]:
                raise BaError(404, "NOT_FOUND", "Policy %s not found." % name)
            return _json(200, st["policies"][name])
        if method in ("PUT", "PATCH"):
            if name not in st["policies"]:
                raise BaError(404, "NOT_FOUND", "Policy %s not found." % name)
            b = _body(body)
            st["policies"][name] = _validate_policy(st, project, b.get("policy") or b, name)
            return _json(200, st["policies"][name])
        if method == "DELETE":
            if st["policies"].pop(name, None) is None:
                raise BaError(404, "NOT_FOUND", "Policy %s not found." % name)
            return _json(200, {})
        raise BaError(405, "METHOD_NOT_ALLOWED", "Unsupported %s." % method)
    if rest == "platforms/gke" and verb == "admissionEvaluate" and method == "POST":
        # Vyomi extension: what the GKE admission webhook would decide for a pod (no cluster needed; `cluster` "<location>.<id>" picks cluster rules)
        b = _body(body)
        loc, _, cl = str(b.get("cluster") or "").partition(".")
        pod_spec = b.get("podSpec") or {"containers": [{"image": i} for i in b.get("images") or []]}
        cdoc = {"binaryAuthorization": {"evaluationMode": "PROJECT_SINGLETON_POLICY_ENFORCE"}}
        r = gke_admit(store, project, loc or "-", cl or "-", cdoc, b.get("namespace") or "default", b.get("serviceAccount") or "default", b.get("podName") or "pod",
                      pod_spec, b.get("annotations") or {}, resolver, kms, record=b.get("record") is not False)   # decisions are logged unless the caller passes "record": false (a pure what-if)
        return _json(200, r)
    if rest == "continuousValidation":
        if method == "GET" and not verb:
            return _json(200, {"results": [r for r in st["cv"] if r.get("project") == project]})
        if method == "POST" and verb == "run":
            res = continuous_validate(store, project, clusters(project) if callable(clusters) else [], resolver=resolver, kms=kms, vuln=vuln, upload_time=upload_time)
            return _json(200, {"results": res, "violations": sum(1 for r in res if r["verdict"] != "CONFORMANT")})
        raise BaError(405, "METHOD_NOT_ALLOWED", "Unsupported %s on continuousValidation." % method)
    if rest == "attestations" and verb == "signAndCreate" and method == "POST":
        return _sign_and_create(store, st, project, _body(body), resolver, kms)
    # attestors
    am = re.match(r"^attestors(?:/([^/]+))?$", rest)
    if am:
        aid = am.group(1)
        pre = "projects/%s/attestors/" % project
        if not aid:
            if method == "GET":
                return _json(200, {"attestors": [v for k, v in sorted(st["attestors"].items()) if k.startswith(pre)]})
            if method == "POST":
                aid = query.get("attestorId") or ""
                if not _ID.match(aid):
                    raise BaError(400, "INVALID_ARGUMENT", "attestorId is required.")
                if pre + aid in st["attestors"]:
                    raise BaError(409, "ALREADY_EXISTS", "Attestor %s already exists." % (pre + aid))
                st["attestors"][pre + aid] = _validate_attestor(project, aid, _body(body), kms)
                return _json(200, st["attestors"][pre + aid])
            raise BaError(405, "METHOD_NOT_ALLOWED", "Unsupported %s." % method)
        name = pre + aid
        if verb == "validateAttestationOccurrence" and method == "POST":
            if name not in st["attestors"]:
                raise BaError(404, "NOT_FOUND", "Attestor %s not found." % name)
            b = _body(body)
            occ = {"noteName": st["attestors"][name]["userOwnedGrafeasNote"]["noteReference"], "attestation": b.get("attestation") or {}}
            uri = b.get("occurrenceResourceUri", "")
            dg = re.search(r"(sha256:[0-9a-f]{64})", uri)
            ok = bool(dg) and _verify_occurrence(st["attestors"][name], occ, dg.group(1), kms)
            return _json(200, {"result": "VERIFIED" if ok else "ATTESTATION_NOT_VERIFIABLE",
                               **({} if ok else {"denialReason": "No signature verified against the attestor's public keys for the image digest."})})
        if method == "GET":
            if name not in st["attestors"]:
                raise BaError(404, "NOT_FOUND", "Attestor %s not found." % name)
            return _json(200, st["attestors"][name])
        if method == "PUT":
            if name not in st["attestors"]:
                raise BaError(404, "NOT_FOUND", "Attestor %s not found." % name)
            st["attestors"][name] = _validate_attestor(project, aid, _body(body), kms)
            return _json(200, st["attestors"][name])
        if method == "DELETE":
            if name not in st["attestors"]:
                raise BaError(404, "NOT_FOUND", "Attestor %s not found." % name)
            for pn, p in st["policies"].items():
                refs = [r for rule in [p["defaultAdmissionRule"]] + [x for k in ("clusterAdmissionRules",) for x in (p.get(k) or {}).values()] for r in rule.get("requireAttestationsBy", [])]
                if name in refs:
                    raise BaError(400, "FAILED_PRECONDITION", "Attestor %s is still referenced by policy %s." % (name, pn))
            del st["attestors"][name]
            return _json(200, {})
        raise BaError(405, "METHOD_NOT_ALLOWED", "Unsupported %s." % method)
    # Container Analysis occurrences (attestations only)
    if rest == "occurrences":
        if method == "POST":
            b = _body(body)
            if b.get("kind", "ATTESTATION") != "ATTESTATION" or not b.get("attestation"):
                raise BaError(400, "INVALID_ARGUMENT", "Only ATTESTATION occurrences are supported.")
            if not b.get("resourceUri") or not b.get("noteName"):
                raise BaError(400, "INVALID_ARGUMENT", "resourceUri and noteName are required.")
            if not re.search(r"@sha256:[0-9a-f]{64}$", b["resourceUri"]):
                raise BaError(400, "INVALID_ARGUMENT", "resourceUri must reference an image digest (...@sha256:<hex>).")
            _b64(b["attestation"].get("serializedPayload"), "serializedPayload")
            oid = hashlib.sha256((b["resourceUri"] + b["noteName"] + json.dumps(b["attestation"], sort_keys=True)).encode()).hexdigest()[:16]
            name = "projects/%s/occurrences/%s" % (project, oid)
            st["occurrences"][name] = {"name": name, "resourceUri": b["resourceUri"], "noteName": b["noteName"], "kind": "ATTESTATION",
                                       "attestation": b["attestation"], "createTime": _now(), "updateTime": _now()}
            return _json(200, st["occurrences"][name])
        if method == "GET":
            pre = "projects/%s/occurrences/" % project
            flt = str(query.get("filter") or "")
            kind = (re.search(r'kind\s*=\s*"?(\w+)"?', flt) or [None, ""])[1]
            res = (re.search(r'resource_?[uU](?:rl|ri)\s*=\s*"([^"]+)"', flt) or [None, ""])[1].replace("https://", "")
            occs = []
            if kind in ("", "ATTESTATION", "BUILD"):
                occs += [v for k, v in sorted(st["occurrences"].items()) if k.startswith(pre) and kind in ("", v.get("kind", "ATTESTATION"))]
            if kind in ("", "VULNERABILITY") and callable(vuln):
                occs += vuln(project)
            if res:
                occs = [o for o in occs if o.get("resourceUri", "").replace("https://", "") == res]
            if verb == "vulnerabilitySummary":
                by = {}
                for o in occs:
                    if o.get("kind") == "VULNERABILITY":
                        c = by.setdefault(o["vulnerability"]["severity"], [0, 0])
                        c[0] += 1
                        c[1] += 1 if o["vulnerability"]["packageIssue"][0].get("fixAvailable") else 0
                return _json(200, {"counts": [{"severity": k, "totalCount": str(n), "fixableCount": str(f)} for k, (n, f) in by.items()]})
            return _json(200, {"occurrences": occs})
    om = re.match(r"^occurrences/([^/]+)$", rest)
    if om:
        name = "projects/%s/occurrences/%s" % (project, om.group(1))
        if method == "GET" and name in st["occurrences"]:
            return _json(200, st["occurrences"][name])
        if method == "DELETE" and st["occurrences"].pop(name, None) is not None:
            return _json(200, {})
        raise BaError(404, "NOT_FOUND", "Occurrence %s not found." % name)
    raise BaError(404, "NOT_FOUND", "Unknown Binary Authorization resource %s." % path)
