/* Compute sizes per substrate. The lists themselves come from the server (describe-instance-types / machineTypes.list / vmSizes),
 * which answers only with sizes the substrate can run (core/compute_sizes.py); each item carries `vyomiSubstrate` ("nano" | "mesh")
 * when the list is restricted. This helper only words the note shown above a size picker. */
import { useEffect, useState } from "react";
import { isNano } from "./NanoVmPanel.jsx";
const LABEL = { nano: "Nano (browser VM)", mesh: "Mesh (Docker)" };

/** "nano" | "mesh" | "" for a list of size rows (field name differs per cloud, so pass a getter or use the default). */
export const sizeSubstrate = (rows, get = (r) => r.Substrate || r.vyomiSubstrate) => {
  for (const r of rows || []) { const s = get(r); if (s) return s; }
  return "";
};

/** The picker note, or "" on an unrestricted appliance. */
export function sizesNote(substrate) {
  if (!LABEL[substrate]) return "";
  const tail = substrate === "nano" ? " Each in-browser VM runs 1 vCPU with the size's memory." : "";
  return `Showing sizes available on ${LABEL[substrate]}.${tail}`;
}

/* Images / OS / architecture on Nano. The in-browser VM (wasm/vm) boots any of the catalog images below (core/compute_sizes.py NANO_CATALOG is the
 * server twin; wasm/vm/images.json holds the boot files). Each image states exactly what it contains (`summary`); Alpine 3.21 is the default.
 * The 64-bit x86_64 / riscv64 emulated guests (Phase B) are listed but DISABLED with `reason`. Mesh and offline keep the full catalogs. */
/** True on Nano. The size list the server answered is authoritative ("nano" | "mesh" mark); until it has loaded, the Nano page meta decides. */
export const onNano = (sizeRows) => { const s = sizeSubstrate(sizeRows); return s ? s === "nano" : isNano(); };

export const PHASE_B_REASON = "x86_64/riscv64 emulation: coming later (needs legal review, ~90-200 MB download)";
export const NANO_CATALOG = [
  { key: "alpine", runnable: true, arch: "i386", archLabel: "32-bit (x86)", summary: "Alpine Linux 3.21, 32-bit x86: Python 3, pip, apk, git", oneLiner: "Tiny and quick to boot; Python 3, pip and git included.",
    aws: { name: "Alpine Linux 3.21 (i386) - Vyomi Nano", quickStart: "Alpine Linux" },
    gcp: { os: ["vyomi-nano-cloud", "alpine-3-21-i386", "Alpine Linux", "Alpine Linux 3.21 (32-bit x86)"] },
    azure: { display: "Alpine Linux 3.21 (32-bit x86) - Vyomi Nano", arch: "x64", ref: { publisher: "vyomi", offer: "alpine-nano", sku: "3.21-i386", version: "latest" } } },
  { key: "debian", runnable: true, arch: "i386", archLabel: "32-bit (x86)", summary: "Debian GNU/Linux 12 (bookworm), 32-bit x86: Python 3, pip, apt/dpkg, git", oneLiner: "Familiar apt-based Linux; Python 3, pip and git included.",
    aws: { name: "Debian 12 (i386) - Vyomi Nano", quickStart: "Debian" },
    gcp: { os: ["vyomi-nano-cloud", "debian-12-i386", "Debian GNU/Linux (Vyomi Nano)", "Debian GNU/Linux 12 (bookworm, 32-bit x86)"] },
    azure: { display: "Debian GNU/Linux 12 (32-bit x86) - Vyomi Nano", arch: "x64", ref: { publisher: "vyomi", offer: "debian-nano", sku: "12-i386", version: "latest" } } },
  { key: "buildroot", runnable: true, arch: "i386", archLabel: "32-bit (x86)", summary: "Buildroot 2024.05, 32-bit x86, minimal: busybox shell only (no git, Python, pip or package manager)", oneLiner: "Bare-bones busybox shell; no Python, git or package manager.",
    aws: { name: "Buildroot 2024.05 (i386, minimal) - Vyomi Nano", quickStart: "Buildroot" },
    gcp: { os: ["vyomi-nano-cloud", "buildroot-2024-i386", "Buildroot Linux (Vyomi Nano)", "Buildroot 2024.05 (32-bit x86, minimal: busybox only)"] },
    azure: { display: "Buildroot 2024.05 (32-bit x86, minimal) - Vyomi Nano", arch: "x64", ref: { publisher: "vyomi", offer: "buildroot-nano", sku: "2024-i386", version: "latest" } } },
  { key: "debian64", runnable: false, reason: PHASE_B_REASON, arch: "x86_64", archLabel: "64-bit (x86)",
    summary: "Debian 12, 64-bit x86_64 (emulated, container2wasm/Bochs). " + PHASE_B_REASON + ". A riscv64 build (TinyEMU) is planned the same way; riscv64 is not a native architecture of AWS, GCP or Azure.",
    aws: { name: "Debian 12 (x86_64, emulated) - Vyomi Nano", quickStart: "Debian" },
    gcp: { os: ["vyomi-nano-cloud", "debian-12-x86-64-emulated", "Debian GNU/Linux x86_64 (emulated, Vyomi Nano)", "Debian GNU/Linux 12 (64-bit x86_64, emulated)"] },
    azure: { display: "Debian GNU/Linux 12 (64-bit x86_64, emulated) - Vyomi Nano", arch: "x64", ref: { publisher: "vyomi", offer: "debian-nano", sku: "12-x86_64-emulated", version: "latest" } } },
];
/** One line per image for the pickers, by any of its cloud-specific names (AMI name, GCP os name, Azure display, Quick Start tile). */
export const imageOneLiner = (text) => { const t = String(text || ""); const e = NANO_CATALOG.concat([CLOUDSHELL_ENTRY]).find((x) => x.runnable && [x.aws.name, x.aws.quickStart, x.azure.display, x.gcp.os[2], x.gcp.os[3]].some((n) => t && (t === n || t.startsWith(n)))); return e ? e.oneLiner || "" : ""; };
export const NANO_RUNNABLE = NANO_CATALOG.filter((e) => e.runnable);
export const NANO_DEFAULT = NANO_CATALOG[0];
/** Back-compat: the default (Alpine) entry per cloud. */
export const NANO_IMAGES = { aws: { ...NANO_DEFAULT.aws, arch: NANO_DEFAULT.archLabel }, gcp: { os: NANO_DEFAULT.gcp.os }, azure: NANO_DEFAULT.azure };
/** Catalog entry for an AMI name / image text, or undefined. */
export const nanoEntryByAwsName = (name) => NANO_CATALOG.find((e) => name && String(name).startsWith(e.aws.name));
export const nanoEntryByAzureDisplay = (d) => NANO_CATALOG.concat([CLOUDSHELL_ENTRY]).find((e) => e.azure.display === d);   // the Cloud Shell entry is only ever offered to a Google sign-in (useCloudShellCompute)

export const NANO_REASON = "Not available on Nano: runs only in a Mesh";
/** Reason a row is disabled: its own (a Phase B image states why) or the generic one. */
export const rowReason = (r) => (r && (r.vyomiReason || r.Reason)) || NANO_REASON;
/** Back-compat: the default image's contents. Each image has its own `summary`; pickers show the SELECTED image's. */
export const IMAGE_SUMMARY = NANO_DEFAULT.summary;
export const IMAGES_NOTE = `Nano runs VMs inside your browser. Runnable images, each with exactly what it contains: ${NANO_RUNNABLE.map((e) => e.summary).join("; ")}. Everything else is greyed out with the reason; launch a Mesh for the full catalog.`;
/** One line under the image picker: which image types this substrate can run ("" on an unrestricted appliance). */
const SHORT_IMAGE = { alpine: "Alpine Linux 3.21", debian: "Debian 12", buildroot: "Buildroot 2024.05" };
export function imageTypesLine(substrate) {
  if (substrate === "nano") return `Supported image types on Nano: ${NANO_RUNNABLE.map((e) => SHORT_IMAGE[e.key] || e.key).join(", ")} (32-bit x86 Linux). Other images are greyed out.`;
  if (substrate === "mesh") return "Supported image types on Mesh: Linux, run as Docker containers (Ubuntu 24.04 by default). Windows and macOS images are not supported.";
  return "";
}
/** A size / image row the substrate can run. Nano lists everything and flags the rest `vyomiRunnable: false` (core/compute_sizes.py); other substrates never flag. */
export const runnableRow = (r) => !(r && (r.vyomiRunnable === false || r.vyomiRunnable === "false" || r.Runnable === false));

/** GCP boot-disk OS list on Nano: runnable catalog images first (Alpine selected), then the disabled Phase B ones, then Google's own public images (all disabled).
 *  Returns {list, off(i), reason(i), summary(entry)}. Off Nano the base list is returned unchanged. */
export function gcpOsList(nano, base, cloudShell = false) {
  if (!nano) return { list: base, off: () => false, reason: () => "", summary: () => "" };
  const run = NANO_RUNNABLE.concat(cloudShell ? [CLOUDSHELL_ENTRY] : []).map((e) => e.gcp.os), later = NANO_CATALOG.filter((e) => !e.runnable).map((e) => e.gcp.os);
  const list = [...run, ...later, ...base];
  return { list, off: (i) => i >= run.length, reason: (i) => (i < run.length + later.length ? PHASE_B_REASON : NANO_REASON),
           summary: (entry) => (NANO_CATALOG.concat([CLOUDSHELL_ENTRY]).find((e) => entry && e.gcp.os[1] === entry[1]) || {}).summary || "" };
}

/* Google Cloud Shell compute (core/compute_sizes.py CLOUDSHELL / CLOUDSHELL_IMAGE is the server twin). An EXTRA image beside the in-browser VMs, offered
 * only to a user who signed in with Google AND only once the portal says the Cloud Shell pairing backend is live (`cloudshell_compute` on /api/auth/me),
 * so the option never shows before it can launch. Each instance is a Docker container in the user's own Cloud Shell (smallest sizes only). */
export const CLOUDSHELL_ENTRY = {
  key: "cloudshell", runnable: true, remote: true, arch: "x86_64", archLabel: "64-bit (x86)",
  summary: "Debian 12 container (64-bit x86_64): bash and apt; install Python or git with apt. Runs in your own Google Cloud Shell, lost when it recycles; no network lockdown.", oneLiner: "Full 64-bit Debian 12 in a Docker container on your Google Cloud Shell; install tools with apt.",
  aws: { name: "Debian 12 (x86_64, Docker container) - Vyomi Nano", quickStart: "Debian 12 container (x86_64)" },
  gcp: { os: ["vyomi-nano-cloud", "cloudshell-debian-x86-64", "Debian GNU/Linux 12 (Docker container)", "Debian GNU/Linux 12 (64-bit x86_64 Docker container)"] },
  azure: { display: "Debian GNU/Linux 12 (64-bit x86_64 Docker container) - Vyomi Nano", arch: "x64", ref: { publisher: "vyomi", offer: "cloudshell-nano", sku: "x86-64", version: "latest" } },
};
/** The fixed AMI id of the Cloud Shell image (core/vpc_core.py makes it on first launch; tests/conformance/test_cloudshell_image_core.py pins the same id). */
export const CLOUDSHELL_AMI_ID = "ami-c60b10093ce457f19";
export const CLOUDSHELL_AMI_ROW = { imageId: CLOUDSHELL_AMI_ID, name: CLOUDSHELL_ENTRY.aws.name, architecture: "x86_64", description: CLOUDSHELL_ENTRY.summary, vyomiSubstrate: "nano", vyomiRunnable: true };
/** Sizes Cloud Shell offers: the smallest profile (up to 1 GB), the same rule as cloudshell_size_table(). `rows` are size rows with a RAM getter. */
export const CLOUDSHELL_MAX_MEM_MB = 1024;
export const cloudShellSize = (memMb) => Number(memMb) > 0 && Number(memMb) <= CLOUDSHELL_MAX_MEM_MB;
export const CLOUDSHELL_NOTE = "Runs as a container in your own Google Cloud Shell: up to 2 GB of instances in total (for example 4 x 512 MB or 2 x 1 GB). Instances are lost when your Cloud Shell recycles.";

let _csGate = null;
/** True when this signed-in user may launch Cloud Shell compute (Google sign-in + backend live). Fetched once per page; false until known. */
export function useCloudShellCompute() {
  const [on, setOn] = useState(false);
  useEffect(() => {
    if (!isNano()) return undefined;
    let dead = false;
    _csGate = _csGate || fetch("/api/auth/me", { credentials: "include" }).then((r) => (r.ok ? r.json() : {})).catch(() => ({}))
      .then((m) => !!(m && m.authenticated !== false && String(m.auth_provider || "").toLowerCase() === "google" && m.cloudshell_compute === true));
    _csGate.then((v) => { if (!dead) setOn(v); });
    return () => { dead = true; };
  }, []);
  return on;
}
