"""Every capability JSON a console kit/Capability.jsx imports must be spread into its REGISTRY, and every
capability id a console page references must resolve in that REGISTRY (a missing spread shows a false
'Coming soon' panel and logs 'unknown capability id')."""
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CLOUDS = ("aws", "azure", "gcp")


def _registry(cloud):
    src = (ROOT / "consoles/src" / cloud / "kit/Capability.jsx").read_text()
    imports = dict(re.findall(r'import (\w+) from "[./]*core/capabilities/%s/([\w-]+)\.json"' % cloud, src))
    m = re.search(r"const REGISTRY = \{(.*?)\};", src, re.S)
    spread = set(re.findall(r"\.\.\.(\w+)", m.group(1)))
    return imports, spread


def _keys(cloud, name):
    d = json.loads((ROOT / "core/capabilities" / cloud / f"{name}.json").read_text())
    return {k for k in d if not k.startswith("$")}


@pytest.mark.parametrize("cloud", CLOUDS)
def test_imported_capability_json_is_registered(cloud):
    imports, spread = _registry(cloud)
    # bk_* imports are intentionally BY_SERVICE-only (backend/readiness panels), not section capabilities
    missing = sorted(n for v, n in imports.items() if v.startswith("cap_") and v not in spread)
    assert not missing, f"{cloud}: imported but not spread into REGISTRY: {missing}"


@pytest.mark.parametrize("cloud", CLOUDS)
def test_used_capability_ids_resolve(cloud):
    imports, spread = _registry(cloud)
    registered = set()
    for v, n in imports.items():
        if v in spread:
            registered |= _keys(cloud, n)
    jsx = "\n".join(p.read_text(errors="ignore") for p in (ROOT / "consoles/src" / cloud).rglob("*.jsx")
                    if p.name != "Capability.jsx")
    unresolved = []
    for p in (ROOT / "core/capabilities" / cloud).glob("*.json"):
        for k in _keys(cloud, p.stem):
            if k in registered:
                continue
            if re.search(r"""["'`]%s["'`]""" % re.escape(k), jsx):
                unresolved.append(k)
    assert not unresolved, f"{cloud}: ids referenced by consoles but not in REGISTRY: {sorted(unresolved)[:20]}"
