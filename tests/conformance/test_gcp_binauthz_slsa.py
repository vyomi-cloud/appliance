"""Binary Authorization slsaCheck + the Cloud Build -> Container Analysis SLSA provenance hook (offline, hermetic stub builder).
Run: PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python3 tests/conformance/test_gcp_binauthz_slsa.py"""
import base64
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
from core import ci_core as ci  # noqa: E402
from core import gcp_artifactregistry_core as gcp_ar  # noqa: E402
from core import gcp_binauthz_core as ba  # noqa: E402
from core.aws_wire_router import AwsWireRouter  # noqa: E402

AwsWireRouter.STRICT_GCP_PROJECT = False


class StubBuilder:
    name, runs_containers = "stub-buildkit", True

    def build(self, job, tree, log):
        tag = job["spec"]["tag"]
        return {"ok": True, "artifact": {"type": "image", "tag": tag, "digest": "sha256:" + hashlib.sha256(tag.encode()).hexdigest(), "size": 10}}

    def export(self, tag):
        return {"layers": [tag.encode()], "config": json.dumps({"os": "linux"}).encode()}


ci.set_builder(StubBuilder())
R = AwsWireRouter()
PASS = FAIL = 0
P = "slsa-proj"
REPO = f"us-central1-docker.pkg.dev/{P}/app"


def check(name, ok, detail=""):
    global PASS, FAIL
    PASS, FAIL = PASS + (1 if ok else 0), FAIL + (0 if ok else 1)
    print(f"[{'PASS' if ok else 'FAIL'}] {name}{' - ' + str(detail)[:600] if detail and not ok else ''}")


def call(method, path, body=None, query=None):
    out = R.handle(method, path, query or {}, {}, json.dumps(body).encode() if body is not None else b"")
    try:
        return out["status"], json.loads(out["body"] or b"{}")
    except Exception:
        return out["status"], {}


def digest_of(ref):
    return gcp_ar.resolve_image_digest(R.gcp_ar, ref)


CTX = {"resolver": digest_of}
call("POST", f"/v1/projects/{P}/locations/us-central1/repositories", {"format": "DOCKER"}, {"repositoryId": "app"})
B = f"/v1/projects/{P}"
YAML = ("steps:\n- name: gcr.io/cloud-builders/docker\n  args: ['build', '-t', '%s/shop:$SHORT_SHA', '.']\n"
        "- name: gcr.io/cloud-builders/docker\n  args: ['push', '%s/shop:$SHORT_SHA']\nimages:\n- '%s/shop:$SHORT_SHA'\n" % (REPO, REPO, REPO))
call("POST", B + "/triggers:vyomiPush", {"repoName": "shop", "branch": "main", "files": {"Dockerfile": "FROM scratch\n"}, "message": "init"})
st, t = call("POST", B + "/triggers", {"name": "on-main", "triggerTemplate": {"repoName": "shop", "branchName": "^main$"}, "filename": "cloudbuild.yaml"})
check("trigger created", st == 200, t)
st, o = call("POST", B + "/triggers:vyomiPush", {"repoName": "shop", "branch": "main", "files": {"cloudbuild.yaml": YAML}, "message": "ci"})
build = call("GET", B + "/builds/" + o["builds"][0])[1]
check("config-based (trigger) build succeeded", build["status"] == "SUCCESS", build.get("statusDetail"))
img_cfg = build["results"]["images"][0]
dg_cfg = img_cfg["digest"]
# a manual build with inline steps (no config file in a repo)
manual = call("POST", B + "/builds", {"source": {"repoSource": {"repoName": "shop", "branchName": "main"}},
                                      "steps": [{"name": "gcr.io/cloud-builders/docker", "args": ["build", "-t", REPO + "/manual:v1", "."]},
                                                {"name": "gcr.io/cloud-builders/docker", "args": ["push", REPO + "/manual:v1"]}]})[1]["response"]
dg_man = manual["results"]["images"][0]["digest"]
# a pushed image no build produced
st, _ = call("POST", B + "/triggers:vyomiPush", {"repoName": "other", "branch": "main", "files": {"Dockerfile": "FROM scratch\nCOPY x /x\n", "x": "1"}, "message": "i"})
orphan = call("POST", B + "/builds", {"source": {"repoSource": {"repoName": "other", "branchName": "main"}},
                                      "steps": [{"name": "gcr.io/cloud-builders/docker", "args": ["build", "-t", REPO + "/orphan:v1", "."]}]})[1]["response"]

# ── Cloud Build hook: BUILD occurrences with signed SLSA provenance
st, d = call("GET", B + "/occurrences", query={"filter": 'kind="BUILD"'})
occs = d.get("occurrences", [])
check("Cloud Build pushed images produce BUILD occurrences (config-based + manual); none for an unpushed build", len(occs) == 2 and all(o["kind"] == "BUILD" for o in occs), [o["resourceUri"] for o in occs])
cfg_occ = next(o for o in occs if dg_cfg in o["resourceUri"])
stmt = cfg_occ["build"]["intotoStatement"]
check("provenance is an in-toto SLSA v0.1 statement naming the image digest, builder, build id and source material",
      stmt["predicateType"] == "https://slsa.dev/provenance/v0.1" and stmt["subject"][0]["digest"]["sha256"] == dg_cfg.split(":")[1]
      and stmt["predicate"]["builder"]["id"].startswith(ba.BUILDER_ID) and stmt["predicate"]["metadata"]["buildInvocationId"] == build["id"]
      and stmt["predicate"]["materials"][0]["uri"].startswith(f"git+https://source.developers.google.com/p/{P}/r/shop@refs/heads/main")
      and stmt["predicate"]["recipe"]["definedInMaterial"] == "0" and stmt["predicate"]["recipe"]["entryPoint"] == "cloudbuild.yaml", stmt)
man_occ = next(o for o in occs if dg_man in o["resourceUri"])
check("a manual build's provenance has no definedInMaterial (not config based)", "definedInMaterial" not in man_occ["build"]["intotoStatement"]["predicate"]["recipe"])
check("BUILD occurrences cannot be created through the API (no forged provenance)",
      call("POST", B + "/occurrences", {"kind": "BUILD", "resourceUri": f"{REPO}/x@" + dg_cfg, "noteName": f"projects/{P}/notes/n", "build": {}})[0] == 400)

# ── slsaCheck policy validation
CVP = B + "/platforms/gke/policies"


def slsa_policy(pid, rules):
    return call("POST", CVP, {"gkePolicy": {"checkSets": [{"displayName": "slsa", "checks": [{"displayName": "prov", "slsaCheck": {"rules": rules}}]}]}}, query={"policyId": pid})


RULE = {"attestationSource": {"containerAnalysisAttestationProjects": [P]}, "trustedBuilder": "GOOGLE_CLOUD_BUILD", "configBasedBuildRequired": True,
        "trustedSourceRepoPatterns": [f"source.developers.google.com/p/{P}/r/shop"]}
check("slsaCheck with no rules -> 400", slsa_policy("bad1", [])[0] == 400)
check("slsaCheck rule without a valid trustedBuilder -> 400", slsa_policy("bad2", [{"trustedBuilder": "BUILDER_UNSPECIFIED"}])[0] == 400)
check("trustedSourceRepoPatterns with a scheme -> 400", slsa_policy("bad3", [dict(RULE, trustedSourceRepoPatterns=["https://github.com/o/n"])])[0] == 400)
check("valid slsaCheck policy is created", slsa_policy("ok", [RULE])[0] == 200)


def verdict(policy, image, ns="default"):
    r = ba.validate_pod(R.gcp_run, P, f"projects/{P}/platforms/gke/policies/{policy}", ns, "default", [image], CTX)
    return r["images"][0]["result"], r["images"][0]["checkResults"][0]["explanation"] if r["images"][0]["checkResults"] else ""


res, why = verdict("ok", f"{REPO}/shop:{build['substitutions'].get('_X', '') or o['commitSha'][:7]}")
check("config-based image from the trusted repo passes slsaCheck", res == "ALLOW", why)
res, why = verdict("ok", f"{REPO}/manual:v1")
check("manual (non config-based) build fails configBasedBuildRequired", res == "DENY" and "configBasedBuildRequired" in why, why)
res, why = verdict("ok", f"{REPO}/orphan:v1")
check("image with no provenance fails slsaCheck", res == "DENY" and "no SLSA provenance" in why, why)
slsa_policy("wrongrepo", [dict(RULE, trustedSourceRepoPatterns=["github.com/acme/*"])])
res, why = verdict("wrongrepo", f"{REPO}/shop:{o['commitSha'][:7]}")
check("source repository outside trustedSourceRepoPatterns fails", res == "DENY" and "trustedSourceRepoPatterns" in why, why)
slsa_policy("wild", [dict(RULE, trustedSourceRepoPatterns=[f"source.developers.google.com/p/{P}/r/*"])])
check("glob pattern r/* matches the repository", verdict("wild", f"{REPO}/shop:{o['commitSha'][:7]}")[0] == "ALLOW")
slsa_policy("notcfg", [dict(RULE, configBasedBuildRequired=False)])
check("configBasedBuildRequired=false accepts a manual build from a trusted repo", verdict("notcfg", f"{REPO}/manual:v1")[0] == "ALLOW")
slsa_policy("otherproj", [dict(RULE, attestationSource={"containerAnalysisAttestationProjects": ["some-other-project"]})])
check("provenance outside attestationSource projects is ignored", verdict("otherproj", f"{REPO}/shop:{o['commitSha'][:7]}")[0] == "DENY")
slsa_policy("anyrule", [dict(RULE, trustedSourceRepoPatterns=["github.com/acme/*"]), RULE])
check("an image passes when ANY rule is satisfied", verdict("anyrule", f"{REPO}/shop:{o['commitSha'][:7]}")[0] == "ALLOW")

# tamper: a provenance whose statement was altered no longer verifies
name = cfg_occ["name"]
st_ = ba.state(R.gcp_run)
env = st_["occurrences"][name]["envelope"]
good = env["payload"]
forged = json.loads(base64.b64decode(good))
forged["predicate"]["materials"][0]["uri"] = "git+https://github.com/acme/evil@refs/heads/main"
env["payload"] = base64.b64encode(json.dumps(forged, separators=(",", ":"), sort_keys=True).encode()).decode()
res, why = verdict("wrongrepo", f"{REPO}/shop:{o['commitSha'][:7]}")
check("tampered provenance fails signature verification", res == "DENY" and "signature does not verify" in why, why)
env["payload"] = good
check("restored provenance verifies again", verdict("ok", f"{REPO}/shop:{o['commitSha'][:7]}")[0] == "ALLOW")

# the simpleSigningAttestationCheck / REQUIRE_ATTESTATION paths ignore BUILD occurrences (no crash)
check("an existing attestor policy still evaluates with BUILD occurrences present",
      ba.evaluate(R.gcp_run, P, None, f"{REPO}/shop:{o['commitSha'][:7]}", None)["decision"] in ("ALLOW", "DENY", "DRYRUN_DENY"))

print(f"\nPASS={PASS} FAIL={FAIL}")
sys.exit(1 if FAIL else 0)
