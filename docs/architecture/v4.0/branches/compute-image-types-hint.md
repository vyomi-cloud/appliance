# v4/compute-image-types-hint

Owner: <session / person> - Started: 2026-11-30 - Base: origin/v4-on-main (876ef8195) - Status: in progress

## Purpose
Under the image picker on the Nano and Mesh compute pages (AWS Launch instance, GCP Create instance, Azure Create VM) show a one-line list of the supported image types. Nano: Alpine 3.21, Debian 12, Buildroot 2024.05 (32-bit x86 Linux). Mesh: Linux as Docker containers (Ubuntu 24.04 default); Windows and macOS unsupported.

## Architecture
`imageTypesLine(substrate)` in `consoles/src/common/computeSizes.js` (list built from NANO_RUNNABLE, so it follows the catalog). Used in `aws/services/ec2/LaunchInstance.jsx` (AMI field constraintText), `gcp/services/compute/CreateInstance.jsx` (below boot disk), `azure/services/vms/CreateVirtualMachine.jsx` (below Image). Substrate comes from the size list the server answered. Test: `wasm/ui-tests/nano-image-types-line.mjs`.

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| Short line next to the picker, existing long note kept | Replacing IMAGES_NOTE | Asked for a one-liner; the long note still carries per-image contents |

## Open issues
- [ ] Mesh wording is from core/compute/backend.py (vyomi/instance:ubuntu-24.04); not yet verified on a live Mesh (owner: next session)

## Testing
<what was run, where (Nano on :8099 / headless Docker), and the result; what was NOT run>
