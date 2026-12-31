# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""Compute sizes each substrate can ACTUALLY run: the one shared source for pickers, describe-* answers and create-time enforcement.

Real size NAMES stay verbatim (t3.micro, e2-medium, Standard_B1s) and the real cloud spec is what the console shows; what changes
per substrate is WHICH names are offered, plus the vCPU / memory the substrate will honour for them.

  Nano  - in-browser v86 VM (wasm/vm/vm-worker.js, wasm/vm/nano-vm-host.js)
          * 1 vCPU always (v86 emulates a single CPU), 32-bit x86 guest, so no arm / 64-bit-only types
          * guest RAM = `memory_size: mem_mb` MiB; the host's own largest tier has always been 1024 MiB (_VM_MEM_MB "large")
          * RAM is also the VM's root disk (no disk image beyond it), so there is nothing more to size
          * each VM is its own Worker + a per-(image, RAM) golden snapshot in IndexedDB; the code has NO concurrency cap, so
            TOTAL_MEM_MB below is an advisory browser budget (shown, not enforced)
  Mesh  - Docker containers (core/compute/backend.py: `docker run --cpus N --memory Mm`) inside the Mesh Codespace
          (4 vCPU / 16 GB by default).  core/mesh.py keeps a ledger: 70% of host RAM is the Mesh cap, split 50/50 compute/AI
          (all compute when the LLM is remote).  A single instance may take at most MESH_MAX_SHARE of the compute bucket so a
          second one still fits; vCPU is capped at the host cores.
  offline (a plain appliance, Free..Max tiers) is not restricted here: it keeps the full catalog and its existing tier caps.

Pure stdlib + core.instance_catalog, so it is vendored to the Nano bundle by wasm/build_cores.py unchanged.
"""
from __future__ import annotations

import os
import sys

try:                                              # host: package import
    from core import instance_catalog as _cat
except ImportError:                               # Pyodide: cores are flat on sys.path
    import instance_catalog as _cat               # type: ignore

# ── limits (the machine-readable source; `python -m core.compute_sizes` prints it as JSON) ─────────────────────────
NANO = {"label": "Nano (browser VM)", "engine": "v86", "vcpu": 1, "max_mem_mb": 1024, "total_mem_mb": 3072,
        "code": "wasm/vm/vm-worker.js (memory_size), wasm/vm/nano-vm-host.js (mem_mb), wasm/providers/registry.py (_VM_MEM_MB)"}
MESH_MAX_SHARE = 0.75      # one instance may use at most this share of the compute bucket (headroom for the appliance + a neighbour)
MESH_HARD_MAX_MB = 8192    # never offered above this even on a huge host
MESH = {"label": "Mesh (Docker)", "engine": "docker", "default_host": {"vcpu": 4, "ram_mb": 16384, "disk_gb": 32},
        "max_share_of_compute_bucket": MESH_MAX_SHARE, "hard_max_mem_mb": MESH_HARD_MAX_MB,
        "code": "core/compute/backend.py (--cpus/--memory), core/mesh.py (resource_budget, 70% cap, 50/50 split), server.py _docker_instance_memory_mb"}
# Families a container / a 32-bit VM can stand in for; GPU, memory-monster and storage shapes are never offered.
_FAMILIES = ("burstable", "general", "compute")
_NANO_FAMILIES = ("burstable",)           # the Nano VM gives the type's full RAM only for the small shared-core sizes
_CATALOG = {"aws": _cat.AWS, "gcp": _cat.GCP, "azure": _cat.AZURE}
_OFF = ("", "offline")


def substrate() -> str:
    """'nano' (Pyodide) | 'mesh' (Mesh mode) | 'offline'. VYOMI_COMPUTE_SUBSTRATE overrides (tests)."""
    env = (os.environ.get("VYOMI_COMPUTE_SUBSTRATE") or "").strip().lower()
    if env in ("nano", "mesh", "offline"):
        return env
    if sys.platform == "emscripten":
        return "nano"
    try:
        from core import mesh
        return "mesh" if mesh.mesh_mode() else "offline"
    except Exception:
        return "offline"


def label(sub: str | None = None) -> str:
    sub = sub or substrate()
    return {"nano": NANO["label"], "mesh": MESH["label"]}.get(sub, "this appliance")


def mesh_limits() -> dict:
    """Per-instance ceilings derived from the live Mesh budget (so a smaller/larger Codespace shrinks/grows the list)."""
    try:
        from core import mesh      # host only (Mesh never runs under Pyodide)
        compute_mb = int(mesh.resource_budget()["memory_split_mb"]["compute"])
        cpus = int(os.environ.get("VYOMI_MESH_CPUS") or 0) or os.cpu_count() or 1
    except Exception:
        compute_mb, cpus = 5734, 4          # the default 4 vCPU / 16 GB Codespace: 70% of 16384 = 11468, half = 5734
    return {"max_mem_mb": int(min(MESH_HARD_MAX_MB, compute_mb * MESH_MAX_SHARE)), "vcpu": max(1, cpus), "compute_bucket_mb": compute_mb}


def limits(sub: str | None = None) -> dict | None:
    sub = sub or substrate()
    if sub == "nano":
        return {"substrate": "nano", "vcpu": NANO["vcpu"], "max_mem_mb": NANO["max_mem_mb"], "total_mem_mb": NANO["total_mem_mb"]}
    if sub == "mesh":
        return {"substrate": "mesh", **mesh_limits()}
    return None


def _fits(shape: dict, sub: str, lim: dict) -> bool:
    if shape["family"] not in (_NANO_FAMILIES if sub == "nano" else _FAMILIES):
        return False
    if shape["ram_mb"] > lim["max_mem_mb"]:
        return False
    return sub == "nano" or shape["vcpu"] <= lim["vcpu"]


def honoured(shape: dict, sub: str, lim: dict) -> dict:
    """What the substrate really gives this size: Nano is always 1 vCPU; RAM is the type's real RAM (fits by construction)."""
    return {"vcpu": min(shape["vcpu"], lim["vcpu"]), "mem_mb": min(shape["ram_mb"], lim["max_mem_mb"])}


def size_table(cloud: str, sub: str | None = None) -> list[dict]:
    """Offered sizes for a cloud on a substrate: [{name, vcpu, mem_mb, run_vcpu, run_mem_mb}] (real spec + what is honoured).
    Empty-restriction substrates (offline) return None-equivalent: every catalog size."""
    sub = sub or substrate()
    cat = _CATALOG[cloud]
    lim = limits(sub)
    out = []
    for name, sh in cat.items():
        if lim is None:
            out.append({"name": name, "vcpu": sh["vcpu"], "mem_mb": sh["ram_mb"], "run_vcpu": sh["vcpu"], "run_mem_mb": sh["ram_mb"]})
        elif _fits(sh, sub, lim):
            h = honoured(sh, sub, lim)
            out.append({"name": name, "vcpu": sh["vcpu"], "mem_mb": sh["ram_mb"], "run_vcpu": h["vcpu"], "run_mem_mb": h["mem_mb"]})
    return sorted(out, key=lambda r: (r["mem_mb"], r["vcpu"], r["name"]))


# ── images (OS / architecture) ──────────────────────────────────────────────────────────────────────────────────────
# The in-browser VM boots ONE guest whatever image the cloud record names: Alpine Linux 3.21 on a 32-bit x86 kernel
# (wasm/vm/build-image.sh: linux-virt i386 + rootfs.cpio.gz; wasm/vm/vm-worker.js: v86). So on Nano the only image each cloud can
# honestly offer is that guest, named per cloud's own conventions. Mesh / offline keep their full catalogs.
NANO_GUEST = {"os": "Alpine Linux 3.21", "bits": 32, "arch": "i386", "engine": "v86", "vcpu": 1,
              "code": "wasm/vm/build-image.sh (image), wasm/vm/vm-worker.js (engine), wasm/vm/nano-vm-host.js (runtime facts)"}
# Every image the in-browser VM can boot (wasm/vm/images.json is the machine-readable twin: files, sizes, sha256). Each states HONESTLY what it contains:
# `claims` is the 4-tool contract the browser tests check per image inside the booted VM (nothing is claimed that the image lacks).
# Alpine is the default for any unspecified image. Not-yet-runnable images (Phase B, 64-bit emulation) stay listed and DISABLED with `reason`.
PHASE_B_REASON = "x86_64/riscv64 emulation: coming later (needs legal review, ~90-200 MB download)"
NANO_CATALOG = [
    {"key": "alpine", "runnable": True, "default": True, "os": "Alpine Linux", "version": "3.21", "os_id": "alpine", "arch": "i386", "bits": 32,
     "claims": {"python": True, "pip": True, "git": True, "pkg": "apk"},
     "tools": ("Python 3", "pip", "apk", "git"),
     "summary": "Alpine Linux 3.21, 32-bit x86: Python 3, pip, apk, git",
     "aws": {"name": "Alpine Linux 3.21 (i386) - Vyomi Nano", "quick": "Alpine Linux"},
     "gcp": {"project": "vyomi-nano-cloud", "family": "alpine-3-21-i386", "name": "alpine-3-21-i386-nano", "os": "Alpine Linux", "version": "Alpine Linux 3.21 (32-bit x86)"},
     "azure": {"publisher": "vyomi", "offer": "alpine-nano", "sku": "3.21-i386", "version": "latest", "display": "Alpine Linux 3.21 (32-bit x86) - Vyomi Nano"}},
    {"key": "debian", "runnable": True, "default": False, "os": "Debian GNU/Linux", "version": "12", "os_id": "debian", "arch": "i386", "bits": 32,
     "claims": {"python": True, "pip": True, "git": True, "pkg": "apt"},
     "tools": ("Python 3", "pip", "apt/dpkg", "git"),
     "summary": "Debian GNU/Linux 12 (bookworm), 32-bit x86: Python 3, pip, apt/dpkg, git",
     "aws": {"name": "Debian 12 (i386) - Vyomi Nano", "quick": "Debian"},
     "gcp": {"project": "vyomi-nano-cloud", "family": "debian-12-i386", "name": "debian-12-i386-nano", "os": "Debian GNU/Linux (Vyomi Nano)", "version": "Debian GNU/Linux 12 (bookworm, 32-bit x86)"},
     "azure": {"publisher": "vyomi", "offer": "debian-nano", "sku": "12-i386", "version": "latest", "display": "Debian GNU/Linux 12 (32-bit x86) - Vyomi Nano"}},
    {"key": "buildroot", "runnable": True, "default": False, "os": "Buildroot Linux", "version": "2024.05", "os_id": "buildroot", "arch": "i386", "bits": 32,
     "claims": {"python": False, "pip": False, "git": False, "pkg": None},
     "tools": ("busybox shell",),
     "summary": "Buildroot 2024.05, 32-bit x86, minimal: busybox shell only (no git, Python, pip or package manager)",
     "aws": {"name": "Buildroot 2024.05 (i386, minimal) - Vyomi Nano", "quick": "Buildroot"},
     "gcp": {"project": "vyomi-nano-cloud", "family": "buildroot-2024-i386", "name": "buildroot-2024-i386-nano", "os": "Buildroot Linux (Vyomi Nano)", "version": "Buildroot 2024.05 (32-bit x86, minimal: busybox only)"},
     "azure": {"publisher": "vyomi", "offer": "buildroot-nano", "sku": "2024-i386", "version": "latest", "display": "Buildroot 2024.05 (32-bit x86, minimal) - Vyomi Nano"}},
    # Phase B: listed, never runnable here (container2wasm/Bochs x86_64 and TinyEMU riscv64: needs legal review, 90-200 MB download, no snapshot yet).
    {"key": "debian64", "runnable": False, "default": False, "os": "Debian GNU/Linux", "version": "12", "os_id": "debian", "arch": "x86_64", "bits": 64,
     "claims": {}, "tools": (), "reason": PHASE_B_REASON,
     "summary": "Debian 12, 64-bit x86_64 (emulated, container2wasm/Bochs). " + PHASE_B_REASON + ". A riscv64 build (TinyEMU) is planned the same way; riscv64 is not a native architecture of AWS, GCP or Azure.",
     "aws": {"name": "Debian 12 (x86_64, emulated) - Vyomi Nano", "quick": "Debian"},
     "gcp": {"project": "vyomi-nano-cloud", "family": "debian-12-x86-64-emulated", "name": "debian-12-x86-64-emulated-nano", "os": "Debian GNU/Linux x86_64 (emulated, Vyomi Nano)", "version": "Debian GNU/Linux 12 (64-bit x86_64, emulated)"},
     "azure": {"publisher": "vyomi", "offer": "debian-nano", "sku": "12-x86_64-emulated", "version": "latest", "display": "Debian GNU/Linux 12 (64-bit x86_64, emulated) - Vyomi Nano"}},
]
NANO_BY_KEY = {e["key"]: e for e in NANO_CATALOG}
NANO_DEFAULT_KEY = "alpine"
# Back-compat: the default (Alpine) image, as before. NANO_TOOLS / NANO_SUMMARY describe the DEFAULT image only; every image has its own `tools` / `summary`.
NANO_TOOLS = NANO_CATALOG[0]["tools"]
NANO_SUMMARY = NANO_CATALOG[0]["summary"]


def _spec(cloud: str, e: dict) -> dict:
    c = dict(e[cloud])
    c["description"] = e["summary"]
    if cloud == "aws":
        c["arch"] = e["arch"]; c["platform"] = ""
    return c


NANO_IMAGES = {c: _spec(c, NANO_CATALOG[0]) for c in ("aws", "gcp", "azure")}


def nano_image_specs(cloud: str) -> list:
    """Every Nano catalog image for a cloud (runnable or not), as {key, runnable, reason, summary, ...cloud fields}."""
    return [{"key": e["key"], "runnable": e["runnable"], "reason": e.get("reason", ""), **_spec(cloud, e)} for e in NANO_CATALOG]


def nano_image_key(hint) -> str | None:
    """Catalog key a cloud's image name / family / sourceImage / imageReference text refers to, or None (not a Nano catalog image)."""
    h = str(hint or "").lower()
    if not h:
        return None
    if cloudshell_image_named(h):
        return CLOUDSHELL_KEY
    for e in NANO_CATALOG:
        names = {e["aws"]["name"].lower(), e["gcp"]["family"], e["gcp"]["name"], e["azure"]["offer"] + ":" + e["azure"]["sku"], e["azure"]["sku"] if e["azure"]["offer"] in h else "\0"}
        if any(n in h for n in names):
            return e["key"]
    return None


def nano_image_runnable(key) -> bool:
    return key == CLOUDSHELL_KEY or bool((NANO_BY_KEY.get(key) or {}).get("runnable"))


def nano_image_reason(key) -> str:
    return (NANO_BY_KEY.get(key) or {}).get("reason", "")


def images_restricted() -> bool:
    """Only Nano restricts images (Mesh runs real per-cloud-ish Docker images and keeps the catalog; offline is unrestricted)."""
    return substrate() == "nano"


def image_rejection(cloud: str, what: str) -> str:
    return (f"The image '{what}' cannot run on {label('nano')}: it boots only the Vyomi Nano 32-bit x86 images ("
            + ", ".join(e["os"] + " " + e["version"] for e in NANO_CATALOG if e["runnable"]) + ") inside your browser. "
            f"Launch a Mesh for the full image catalog.")


def azure_image_allowed(ref: dict | None) -> bool:
    """True when an imageReference is a RUNNABLE Nano image (or absent / not an image-from-marketplace reference)."""
    if not images_restricted() or not ref:
        return True
    if ref.get("id") or ref.get("sharedGalleryImageId") or ref.get("communityGalleryImageId"):
        return True                                 # a customer image (made from a Nano VM) is not a marketplace reference
    for e in NANO_CATALOG:
        a = e["azure"]
        if e["runnable"] and all(str(ref.get(k) or "").lower() == a[k] for k in ("publisher", "offer", "sku")):
            return True
    a = CLOUDSHELL_IMAGE["azure"]
    return all(str(ref.get(k) or "").lower() == a[k] for k in ("publisher", "offer", "sku"))   # the Google Cloud Shell image (the portal gates who may use it)


def lists_all(sub: str | None = None) -> bool:
    """Nano still LISTS every size / image (the console shows the whole catalog); what it cannot run is flagged `vyomiRunnable: false`
    so the pickers grey it out. Mesh lists only what it can run; offline is unrestricted."""
    return (sub or substrate()) == "nano"


def restricted(sub: str | None = None) -> bool:
    return (sub or substrate()) not in _OFF


def allowed_names(cloud: str, sub: str | None = None) -> set | None:
    """None = unrestricted (offline)."""
    sub = sub or substrate()
    return None if not restricted(sub) else {r["name"] for r in size_table(cloud, sub)}


def is_allowed(cloud: str, name: str, sub: str | None = None) -> bool:
    names = allowed_names(cloud, sub)
    return True if names is None else str(name or "").rsplit("/", 1)[-1] in names


def rejection(cloud: str, name: str, sub: str | None = None) -> str:
    sub = sub or substrate()
    names = [r["name"] for r in size_table(cloud, sub)]
    return (f"The size '{str(name).rsplit('/', 1)[-1]}' cannot run on {label(sub)}. "
            f"Sizes available here: {', '.join(names)}.")


def nano_vm_mem_mb(name: str) -> int | None:
    """Guest RAM (MiB) for an in-browser VM of this size, or None when the size is not a Nano-offered one (callers keep the legacy mapping)."""
    n = str(name or "").rsplit("/", 1)[-1]
    for cloud in ("aws", "gcp", "azure"):
        sh = _CATALOG[cloud].get(n)
        if sh and _fits(sh, "nano", limits("nano")):
            return int(honoured(sh, "nano", limits("nano"))["mem_mb"])
    return None


# ── Google Cloud Shell compute (Nano, Google sign-in users only; NOT a substrate, an extra backend beside the v86 images) ──────────
# Each instance is a Docker container inside the user's own Cloud Shell (about 4 GB RAM shared with its own services; instances get a 2 GB budget, at most 6), so only the smallest
# profile of each cloud is offered: the burstable sizes up to 1 GB (AWS t2/t3/t3a nano+micro, GCP f1-micro/e2-micro, Azure B1ls/B1s).
# Sizes and the per-Cloud-Shell instance count are ESTIMATES until measured (docs/architecture/v4.0/branches/cloudshell-compute.md).
CLOUDSHELL = {"label": "Google Cloud Shell (Docker)", "engine": "docker", "max_mem_mb": 1024, "max_instances": 6, "total_mem_mb": 2048,
              "cpus_per_instance": 0.5, "requires": "google",
              "defaults": {"aws": "t3.micro", "gcp": "e2-micro", "azure": "Standard_B1s"},
              "code": "portal pairing relay + packaging/tunnel/pack/cloudshell.sh (planned), docker run --memory/--cpus as core/compute/backend.py"}
CLOUDSHELL_IMAGE = {"key": "cloudshell", "runnable": True, "default": False, "requires": "google", "kind": "remote", "os": "Debian GNU/Linux 12 (Docker container)",
                    "os_id": "debian", "arch": "x86_64", "bits": 64, "tools": ("bash", "apt/dpkg"),
                    "summary": "Debian 12 container (64-bit x86_64): bash and apt; install Python or git with apt. Runs in your own Google Cloud Shell, lost when it recycles; no network lockdown.",
                    "aws": {"name": "Debian 12 (x86_64, Docker container) - Vyomi Nano", "quick": "Debian 12 container (x86_64)"},
                    "gcp": {"project": "vyomi-nano-cloud", "family": "cloudshell-debian-x86-64", "name": "cloudshell-debian-x86-64-nano"},
                    "azure": {"publisher": "vyomi", "offer": "cloudshell-nano", "sku": "x86-64"}}
CLOUDSHELL_KEY = "cloudshell"


def cloudshell_image_named(text) -> bool:
    """True when an AMI name / GCP family or image / Azure publisher:offer:sku text names the Google Cloud Shell image."""
    h = str(text or "").lower()
    c = CLOUDSHELL_IMAGE
    return bool(h) and (c["aws"]["name"].lower() in h or c["gcp"]["family"] in h or c["gcp"]["name"] in h or c["azure"]["offer"] in h)


def cloudshell_size_table(cloud: str) -> list[dict]:
    """The smallest profile of a cloud (burstable, RAM up to CLOUDSHELL max_mem_mb) as {name, vcpu, mem_mb, run_vcpu, run_mem_mb, default}."""
    d = CLOUDSHELL["defaults"][cloud]
    out = []
    for name, sh in _CATALOG[cloud].items():
        if sh["family"] == "burstable" and sh["ram_mb"] <= CLOUDSHELL["max_mem_mb"]:
            out.append({"name": name, "vcpu": sh["vcpu"], "mem_mb": sh["ram_mb"], "run_vcpu": CLOUDSHELL["cpus_per_instance"],
                        "run_mem_mb": sh["ram_mb"], "default": name == d})
    return sorted(out, key=lambda r: (r["mem_mb"], r["vcpu"], r["name"]))


def cloudshell_allowed(user_provider: str | None) -> bool:
    """The Cloud Shell image is offered only to a user who signed in with Google."""
    return str(user_provider or "").lower() == CLOUDSHELL["requires"]


def cloudshell_capacity(running_mem_mb: list[int], want_mem_mb: int) -> str:
    """"" when one more instance of want_mem_mb fits this Cloud Shell, else the reason it does not."""
    if sum(running_mem_mb) + want_mem_mb > CLOUDSHELL["total_mem_mb"]:
        return f"Not enough memory left in this Cloud Shell ({CLOUDSHELL['total_mem_mb']} MB for instances, {sum(running_mem_mb)} MB in use); stop one first."
    if len(running_mem_mb) >= CLOUDSHELL["max_instances"]:
        return f"A Cloud Shell holds at most {CLOUDSHELL['max_instances']} instances; stop one first."
    return ""


def mesh_vcpus(name: str, cloud: str) -> float | None:
    """vCPUs the Docker container for this size is started with (real vCPU, capped at the host cores)."""
    sh = _CATALOG.get(cloud, {}).get(str(name or "").rsplit("/", 1)[-1])
    return None if not sh else float(min(sh["vcpu"], mesh_limits()["vcpu"]))


def export() -> dict:
    return {"nano": {**NANO, "guest": NANO_GUEST, "images": NANO_IMAGES, "sizes": {c: size_table(c, "nano") for c in _CATALOG}},
            "mesh": {**MESH, "limits": mesh_limits(), "sizes": {c: size_table(c, "mesh") for c in _CATALOG}}}


# ── Windows VM images (owner decision 2026-11-26): DISABLED, not removed ─────────────────────────────────────────
# Windows images cannot run on Mesh (Linux Docker containers, no verified KVM) nor on Nano (v86 Alpine only).  They stay in
# every catalog / wizard / console option list, shown disabled with WINDOWS_IMAGES_REASON; launching one is refused with a
# cloud-native 400 instead of silently starting a Linux guest.  Re-enable: flip WINDOWS_IMAGES_ENABLED to True here and
# in consoles/src/common/windowsImages.js.  Docs: docs/architecture/v4.0/branches/disable-windows-images.md
WINDOWS_IMAGES_ENABLED = False
WINDOWS_IMAGES_REASON = "Windows images are not supported yet."


def windows_blocked(is_windows) -> bool:
    """True when a launch/create request for a Windows image must be refused."""
    return bool(is_windows) and not WINDOWS_IMAGES_ENABLED


def windows_rejection(what: str = "Windows images") -> str:
    return f"{what} are not supported yet: Vyomi runs Linux guests only (Windows VM images need a hypervisor this substrate does not have)."


if __name__ == "__main__":
    import json
    print(json.dumps(export(), indent=2))
