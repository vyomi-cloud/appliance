# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""VPC core — substrate-independent network-simulation data plane (PARITY P4 #15).
The last open parity data plane and the first real one for networking: model a VPC
(subnets, security groups, route tables, internet gateways, network ACLs) and
**analyze reachability** — given a source + destination + port, evaluate the whole
path (route table → security groups → network ACLs) and report reachable / blocked
AND the reason. No catalog stub can fake that; it requires evaluating the real
network semantics.

Speaks the native **EC2 Query protocol** (form-encoded `Action=CreateVpc&...`, XML
responses) so an unmodified boto3 `ec2` client manages the topology; the reachability
analyzer is exposed as a simulator data-plane verb (`AnalyzeReachability`) + a core
function. NO fastapi / boto3 / socket imports (stdlib `ipaddress` only) → loads under
Pyodide.

Semantics modeled faithfully:
  - **routes**: same-VPC dest → implicit `local`; other dests need a matching route
    (e.g. 0.0.0.0/0 → an attached internet gateway).
  - **security groups**: STATEFUL — default deny ingress, allow-all egress; a rule
    matches on protocol + port range + source (CIDR or referenced SG). Return traffic
    is implicitly allowed (stateful), so only the forward direction is evaluated.
  - **network ACLs**: STATELESS — ordered numbered allow/deny entries, first match
    wins; the default NACL allows all. Forward path checks source-subnet egress +
    dest-subnet ingress.

Scope (v1 slice): the CRUD above + reachability. VPC peering, NAT gateways, transit
gateways and full NACL return-path/ephemeral evaluation slot in behind the same model.
"""
from __future__ import annotations

import ipaddress
import re
import time
import uuid
from dataclasses import dataclass, field
from xml.sax.saxutils import escape as _xml_escape

from core import cloudwatch_core as _cw_core

EC2_NS = "http://ec2.amazonaws.com/doc/2016-11-15/"


@dataclass
class VpcResponse:
    status: int = 200
    body: str = ""
    headers: dict = field(default_factory=dict)
    media_type: str = "text/xml"


class VpcError(Exception):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


_MODEL_KEYS = frozenset()   # set below, once _new_model exists


def _new_model() -> dict:
    return {"vpcs": {}, "subnets": {}, "sgs": {}, "route_tables": {},
         "igws": {}, "nacls": {}, "nat_gateways": {}, "eigws": {},
         "dhcp_options": {}, "prefix_lists": {}, "peering_connections": {},
         "route_servers": {}, "flow_logs": {}, "subnet_cidr_reservations": {},
         # EC2 compute/storage/network resources (same account, same Query-protocol
         # wire — boto3's "ec2" client signs ALL of this under one service).
         "instances": {}, "images": {}, "volumes": {}, "snapshots": {},
         "key_pairs": {}, "addresses": {}, "enis": {}, "placement_groups": {},
         "launch_templates": {}, "tags": {},
         "account": {"ebs_encryption_by_default": False, "ebs_default_kms_key_id": "alias/aws/ebs",
                     "vpc_block_public_access": {"internet_gateway_block_mode": "off"},
                     "vpc_block_public_access_exclusions": {}, "local_zones_opt_in": False,
                     "console_experiments": {},
                     "allowed_images_enabled": False, "allowed_images_criteria": [],
                     "serial_console_enabled": True,
                     "default_credit_specification": {"t2": "standard", "t3": "unlimited", "t4g": "unlimited"},
                     "asg_default_instance_warmup": 0},
         # PrivateLink
         "vpc_endpoints": {}, "vpc_endpoint_services": {}, "vpc_endpoint_connections": {},
         # Network Access Analyzer
         "access_scopes": {}, "access_scope_analyses": {},
         # AWS Verified Access
         "va_instances": {}, "va_trust_providers": {}, "va_groups": {}, "va_endpoints": {},
         "seeded_amis": False}


def _model(store) -> dict:
    m = getattr(store, "_vpc_model", None)
    if m is None:
        m = _new_model()
        store._vpc_model = m
    elif not _MODEL_KEYS <= m.keys():
        # A model persisted by an older version (Nano restores it from the browser, the appliance from disk) has only the keys that
        # existed then; every EC2 read on it raised KeyError (HTTP 500 on Service health / Zones / the launch wizard). Fill in the rest.
        for k, v in _new_model().items():
            m.setdefault(k, v)
    return m


_MODEL_KEYS = frozenset(_new_model())


def _vpc_default_sg(m: dict, vpc_id: str, fallback: str) -> str:
    """The VPC's `default` security group (created on first use, like AWS creates it with the VPC)."""
    sg = next((g["id"] for g in m["sgs"].values() if g.get("vpc_id") == vpc_id and g.get("is_default")), None)
    if sg or vpc_id not in m["vpcs"]:
        return sg or fallback
    sg_id = _rid("sg")
    m["sgs"][sg_id] = {"id": sg_id, "vpc_id": vpc_id, "name": "default", "description": "default VPC security group",
                       "is_default": True, "tags": {},
                       "ingress": [{"protocol": "-1", "from_port": None, "to_port": None, "cidrs": [], "sgs": [sg_id],
                                    "rule_id": _rid("sgr", 8), "description": ""}],
                       "egress": [{"protocol": "-1", "from_port": None, "to_port": None, "cidrs": ["0.0.0.0/0"], "sgs": [],
                                   "rule_id": _rid("sgr", 8), "description": ""}]}
    return sg_id


def _rid(prefix: str, n: int = 12) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:n]}"


# ── XML response builders (EC2 Query protocol) ─────────────────────────────
def _envelope(action: str, inner: str) -> VpcResponse:
    xml = ('<?xml version="1.0" encoding="UTF-8"?>'
           f'<{action}Response xmlns="{EC2_NS}">'
           f'<requestId>{uuid.uuid4().hex}</requestId>{inner}</{action}Response>')
    return VpcResponse(body=xml)


def _error(code: str, message: str, status: int = 400) -> VpcResponse:
    xml = ('<?xml version="1.0" encoding="UTF-8"?>'
           f'<Response><Errors><Error><Code>{_xml_escape(code)}</Code>'
           f'<Message>{_xml_escape(message)}</Message></Error></Errors>'
           f'<RequestID>{uuid.uuid4().hex}</RequestID></Response>')
    return VpcResponse(status=status, body=xml)


# ── security-group rule parsing (flattened Query form) ─────────────────────
def _parse_ip_permissions(params: dict) -> list:
    """Reconstruct IpPermissions from the flattened boto3 Query wire:
    IpPermissions.1.IpProtocol / .FromPort / .ToPort / .IpRanges.1.CidrIp /
    .Groups.1.GroupId."""
    perms: dict = {}
    for key, val in params.items():
        parts = key.split(".")
        if parts[0] != "IpPermissions" or len(parts) < 3:
            continue
        idx = parts[1]
        p = perms.setdefault(idx, {"protocol": "-1", "from_port": None, "to_port": None,
                                   "cidrs": [], "sgs": []})
        field_ = parts[2]
        if field_ == "IpProtocol":
            p["protocol"] = str(val)
        elif field_ == "FromPort":
            p["from_port"] = int(val)
        elif field_ == "ToPort":
            p["to_port"] = int(val)
        elif field_ == "IpRanges" and len(parts) >= 5 and parts[4] == "CidrIp":
            p["cidrs"].append(str(val))
        elif field_ == "IpRanges" and len(parts) >= 5 and parts[4] == "Description":
            p["description"] = str(val)
        elif field_ == "Groups" and len(parts) >= 5 and parts[4] == "GroupId":
            p["sgs"].append(str(val))
    return list(perms.values())


def _rule_matches(rule: dict, protocol: str, port: int, source_ip, source_sgs) -> bool:
    # protocol: "-1" (all) matches anything
    if rule["protocol"] not in ("-1", protocol, str(protocol)):
        return False
    if rule["protocol"] != "-1" and rule.get("from_port") is not None:
        if not (rule["from_port"] <= port <= rule["to_port"]):
            return False
    # source match: any listed CIDR contains source_ip, OR any listed SG is a source SG
    for cidr in rule.get("cidrs", []):
        try:
            if ipaddress.ip_address(source_ip) in ipaddress.ip_network(cidr, strict=False):
                return True
        except ValueError:
            continue
    for sg in rule.get("sgs", []):
        if sg in (source_sgs or []):
            return True
    return False


# ── control-plane operations ────────────────────────────────────────────────
def _default_dhcp_options(m: dict) -> str:
    m.setdefault("dhcp_options", {})   # a model created before DHCP option sets existed
    existing = next((d["id"] for d in m["dhcp_options"].values() if d.get("default")), None)
    if existing:
        return existing
    dopt_id = _rid("dopt")
    m["dhcp_options"][dopt_id] = {"id": dopt_id, "default": True, "tags": {},
                                  "options": {"domain-name": "ec2.internal", "domain-name-servers": "AmazonProvidedDNS"}}
    return dopt_id


def _create_default_nacl(m: dict, vpc_id: str) -> str:
    nacl_id = _rid("acl")
    m["nacls"][nacl_id] = {"id": nacl_id, "vpc_id": vpc_id, "default": True, "subnets": [], "tags": {},
                           "entries": [{"rule_number": 32767, "protocol": "-1", "allow": True, "egress": False, "cidr": "0.0.0.0/0", "from_port": None, "to_port": None},
                                       {"rule_number": 32767, "protocol": "-1", "allow": True, "egress": True, "cidr": "0.0.0.0/0", "from_port": None, "to_port": None}]}
    return nacl_id


def _create_vpc(store, params):
    cidr = str(params.get("CidrBlock", ""))
    try:
        ipaddress.ip_network(cidr, strict=False)
    except ValueError:
        raise VpcError("InvalidParameterValue", f"Invalid CIDR: {cidr}")
    m = _model(store)
    vpc_id = _rid("vpc")
    nacl_id = _create_default_nacl(m, vpc_id)
    m["vpcs"][vpc_id] = {"id": vpc_id, "cidr": cidr, "igw": None, "default_nacl": nacl_id,
                         "tenancy": str(params.get("InstanceTenancy") or "default"),
                         "dhcp_options_id": _default_dhcp_options(m), "enable_dns_hostnames": False,
                         "enable_dns_support": True, "tags": _parse_tag_specifications(params).get("vpc", {})}
    # default (main) route table with the implicit local route
    rt_id = _rid("rtb")
    m["route_tables"][rt_id] = {"id": rt_id, "vpc_id": vpc_id, "main": True,
                               "routes": [{"dest": cidr, "target": "local"}],
                               "subnets": [], "tags": {}}
    _vpc_default_sg(m, vpc_id, "")   # every VPC gets its `default` security group at creation, like AWS
    return _envelope("CreateVpc", f"<vpc><vpcId>{vpc_id}</vpcId><cidrBlock>{cidr}</cidrBlock>"
                                  f"<state>available</state><instanceTenancy>{_xml_escape(m['vpcs'][vpc_id]['tenancy'])}</instanceTenancy>"
                                  f"<dhcpOptionsId>{_xml_escape(m['vpcs'][vpc_id]['dhcp_options_id'])}</dhcpOptionsId>"
                                  f"<isDefault>false</isDefault></vpc>")


def _modify_vpc_attribute(store, params):
    m = _model(store)
    vpc_id = str(params.get("VpcId", ""))
    v = m["vpcs"].get(vpc_id)
    if v is None:
        raise VpcError("InvalidVpcID.NotFound", f"VPC {vpc_id} not found.")
    if "EnableDnsHostnames.Value" in params:
        v["enable_dns_hostnames"] = str(params["EnableDnsHostnames.Value"]).lower() == "true"
    if "EnableDnsSupport.Value" in params:
        v["enable_dns_support"] = str(params["EnableDnsSupport.Value"]).lower() == "true"
    if "EnableNetworkAddressUsageMetrics.Value" in params:
        v["enable_network_address_usage_metrics"] = str(params["EnableNetworkAddressUsageMetrics.Value"]).lower() == "true"
    return _envelope("ModifyVpcAttribute", "<return>true</return>")


def _describe_vpc_attribute(store, params):
    m = _model(store)
    vpc_id = str(params.get("VpcId", ""))
    v = m["vpcs"].get(vpc_id)
    if v is None:
        raise VpcError("InvalidVpcID.NotFound", f"VPC {vpc_id} not found.")
    attr = str(params.get("Attribute", ""))
    # attribute -> (stored key, default). DNS support defaults true like AWS; the other two default false.
    known = {"enableDnsHostnames": ("enable_dns_hostnames", False), "enableDnsSupport": ("enable_dns_support", True),
             "enableNetworkAddressUsageMetrics": ("enable_network_address_usage_metrics", False)}
    if attr not in known:
        raise VpcError("InvalidParameterValue", f"Invalid value '{attr}' for attribute. Allowed: {', '.join(sorted(known))}.")
    key, default = known[attr]
    return _envelope("DescribeVpcAttribute", f"<vpcId>{_xml_escape(vpc_id)}</vpcId>"
                                             f"<{attr}><value>{str(v.get(key, default)).lower()}</value></{attr}>")


def delete_vpc_cascade(store, vpc_id: str) -> bool:
    """Remove a VPC and everything recorded under it: what the console's Delete VPC does
    (subnets, gateways, route tables, security groups, ACLs, NAT gateways, endpoints...)."""
    m = _model(store)
    if vpc_id not in m["vpcs"]:
        return False
    for key, records in m.items():
        if key == "vpcs" or not isinstance(records, dict):
            continue
        for rid in [k for k, r in records.items() if isinstance(r, dict) and r.get("vpc_id") == vpc_id]:
            del records[rid]
    del m["vpcs"][vpc_id]
    return True


def _delete_vpc(store, params):
    m = _model(store)
    vpc_id = str(params.get("VpcId", ""))
    if vpc_id not in m["vpcs"]:
        raise VpcError("InvalidVpcID.NotFound", f"VPC {vpc_id} not found.")
    if any(s["vpc_id"] == vpc_id for s in m["subnets"].values()):
        raise VpcError("DependencyViolation", f"The vpc '{vpc_id}' has dependencies and cannot be deleted.")
    if any(sg.get("vpc_id") == vpc_id and not sg.get("is_default") for sg in m["sgs"].values()):
        raise VpcError("DependencyViolation", f"The vpc '{vpc_id}' has dependencies and cannot be deleted.")
    if m["vpcs"][vpc_id].get("igw") or any(a["resource_id"] == vpc_id for a in m.get("tgw_attachments", {}).values()) \
            or any(vpc_id in g["vpcs"] for g in m.get("vgws", {}).values()):
        raise VpcError("DependencyViolation", f"The vpc '{vpc_id}' has dependencies and cannot be deleted.")
    for rt_id in [k for k, rt in m["route_tables"].items() if rt["vpc_id"] == vpc_id]:
        m["route_tables"].pop(rt_id)
    for nacl_id in [k for k, n in m["nacls"].items() if n["vpc_id"] == vpc_id]:
        m["nacls"].pop(nacl_id)
    for sg_id in [k for k, sg in m["sgs"].items() if sg.get("vpc_id") == vpc_id and sg.get("is_default")]:
        m["sgs"].pop(sg_id)
    m["vpcs"].pop(vpc_id)
    return _envelope("DeleteVpc", "<return>true</return>")


def _create_subnet(store, params):
    vpc_id = str(params.get("VpcId", ""))
    cidr = str(params.get("CidrBlock", ""))
    m = _model(store)
    if vpc_id not in m["vpcs"]:
        raise VpcError("InvalidVpcID.NotFound", f"VPC {vpc_id} not found.")
    try:
        _sn = ipaddress.ip_network(cidr, strict=False)
        if _sn.version == 4 and not any(_sn.subnet_of(ipaddress.ip_network(c)) for c in [m["vpcs"][vpc_id]["cidr"], *m["vpcs"][vpc_id].get("secondary_cidrs", [])]):
            raise VpcError("InvalidSubnet.Range", f"The CIDR '{cidr}' is invalid (not within any CIDR block of {vpc_id}).")
    except ValueError:
        pass
    subnet_id = _rid("subnet")
    main_rt = next((rt["id"] for rt in m["route_tables"].values()
                    if rt["vpc_id"] == vpc_id and rt.get("main")), None)
    az = str(params.get("AvailabilityZone") or _AZS[len(m["subnets"]) % len(_AZS)])
    m["subnets"][subnet_id] = {"id": subnet_id, "vpc_id": vpc_id, "cidr": cidr, "az": az,
                               "route_table": main_rt, "nacl": m["vpcs"][vpc_id].get("default_nacl"),
                               "map_public_ip": False, "tags": _parse_tag_specifications(params).get("subnet", {})}
    if main_rt:
        m["route_tables"][main_rt]["subnets"].append(subnet_id)
    nacl_id = m["subnets"][subnet_id]["nacl"]
    if nacl_id and nacl_id in m["nacls"]:
        m["nacls"][nacl_id]["subnets"].append(subnet_id)
    return _envelope("CreateSubnet", f"<subnet><subnetId>{subnet_id}</subnetId>"
                                     f"<vpcId>{vpc_id}</vpcId><cidrBlock>{cidr}</cidrBlock>"
                                     f"<availabilityZone>{_xml_escape(az)}</availabilityZone>"
                                     f"<state>available</state></subnet>")


def _ram_arn(kind: str, rid: str) -> str:
    return f"arn:aws:ec2:us-east-1:{OWNER_ID}:{kind}/{rid}"


def _check_no_active_share(store, kind: str, rid: str) -> None:
    ram = getattr(store, "ram_store", None)
    if ram is None:
        return
    from core import ram_core as _ram
    if _ram.has_active_share(ram, _ram_arn(kind, rid)):
        raise VpcError("DependencyViolation", f"The {kind} '{rid}' is shared via AWS RAM and cannot be deleted "
                                              f"until its resource share association is removed.")


def _delete_subnet(store, params):
    m = _model(store)
    subnet_id = str(params.get("SubnetId", ""))
    sn = m["subnets"].get(subnet_id)
    if sn is None:
        raise VpcError("InvalidSubnetID.NotFound", f"The subnet '{subnet_id}' does not exist.")
    if any(i.get("subnet_id") == subnet_id and i.get("state") != "terminated" for i in m["instances"].values()):
        raise VpcError("DependencyViolation", f"The subnet '{subnet_id}' has dependencies and cannot be deleted.")
    _check_no_active_share(store, "subnet", subnet_id)
    rt = m["route_tables"].get(sn.get("route_table"))
    if rt and subnet_id in rt["subnets"]:
        rt["subnets"].remove(subnet_id)
    nacl = m["nacls"].get(sn.get("nacl"))
    if nacl and subnet_id in nacl["subnets"]:
        nacl["subnets"].remove(subnet_id)
    for rid in [r["id"] for r in m["subnet_cidr_reservations"].values() if r["subnet_id"] == subnet_id]:
        m["subnet_cidr_reservations"].pop(rid)
    m["subnets"].pop(subnet_id)
    return _envelope("DeleteSubnet", "<return>true</return>")


def _create_security_group(store, params):
    m = _model(store)
    vpc_id = str(params.get("VpcId", "")) or None
    if vpc_id and vpc_id not in m["vpcs"]:
        raise VpcError("InvalidVpcID.NotFound", f"VPC {vpc_id} not found.")
    if vpc_id is None:
        vpc_id, _subnet, _sg = _ensure_default_network(m)
    sg_id = _rid("sg")
    # default: deny all ingress, allow all egress (AWS SG defaults)
    m["sgs"][sg_id] = {"id": sg_id, "vpc_id": vpc_id, "name": str(params.get("GroupName", "")),
                       "description": str(params.get("GroupDescription", "")), "is_default": False,
                       "tags": _parse_tag_specifications(params).get("security-group", {}), "ingress": [],
                       "egress": [{"protocol": "-1", "from_port": None, "to_port": None,
                                   "cidrs": ["0.0.0.0/0"], "sgs": [], "rule_id": _rid("sgr", 8), "description": ""}]}
    return _envelope("CreateSecurityGroup", f"<groupId>{sg_id}</groupId>")


def _authorize(store, params, direction):
    sg_id = str(params.get("GroupId", ""))
    m = _model(store)
    sg = m["sgs"].get(sg_id)
    if not sg:
        raise VpcError("InvalidGroup.NotFound", f"Security group {sg_id} not found.")
    perms = _parse_ip_permissions(params)
    # simple single-rule form (CidrIp/IpProtocol/FromPort/ToPort) as a fallback
    if not perms and params.get("IpProtocol"):
        perms = [{"protocol": str(params["IpProtocol"]),
                  "from_port": int(params.get("FromPort", 0) or 0),
                  "to_port": int(params.get("ToPort", 0) or 0),
                  "cidrs": [params["CidrIp"]] if params.get("CidrIp") else [],
                  "sgs": [params["SourceSecurityGroupId"]] if params.get("SourceSecurityGroupId") else [],
                  "description": str(params.get("Description", ""))}]
    for p in perms:
        p.setdefault("rule_id", _rid("sgr", 8))
        p.setdefault("description", "")
    key = "ingress" if direction == "ingress" else "egress"
    dup = [p for p in perms for r in sg[key] if _perm_match(r, p)]
    if dup:
        raise VpcError("InvalidPermission.Duplicate", "The specified rule already exists.")
    for p in perms:   # per-rule tags from TagSpecifications (security-group-rule)
        p["rule_tags"] = _parse_tag_specifications(params).get("security-group-rule", {})
    sg[key].extend(perms)
    created = [v for v in _sg_rule_views(sg, direction=key) if v["perm"] in perms]
    action = "AuthorizeSecurityGroupIngress" if direction == "ingress" else "AuthorizeSecurityGroupEgress"
    return _envelope(action, f"<return>true</return><securityGroupRuleSet>{''.join(_sg_rule_xml(v) for v in created)}</securityGroupRuleSet>")


# ── security group RULES (the modern per-rule API: sgr-* ids) ───────────────
# The model stores one permission per rule_id with a list of cidrs/sgs. The modern EC2 API (and the Terraform aws provider's
# aws_vpc_security_group_*_rule) addresses ONE target per rule, so the first target keeps the permission's rule_id and any
# further target gets a stable derived id. (endurance F8)
def _perm_match(r: dict, p: dict) -> bool:
    """Same protocol/ports and an overlapping target. Protocol -1 (all traffic) has no ports, so ports are ignored there,
    as in EC2 (the Terraform provider sends FromPort=0 ToPort=0 for it). (endurance F11)"""
    if r["protocol"] != p["protocol"]:
        return False
    if r["protocol"] != "-1" and (r.get("from_port") != p.get("from_port") or r.get("to_port") != p.get("to_port")):
        return False
    return bool(set(r.get("cidrs", [])) & set(p.get("cidrs", [])) or set(r.get("sgs", [])) & set(p.get("sgs", [])))


def _sg_target_rule_id(rule_id: str, idx: int) -> str:
    if idx == 0:
        return rule_id
    import hashlib
    return "sgr-" + hashlib.sha1(f"{rule_id}:{idx}".encode()).hexdigest()[:17]


def _sg_rule_views(sg: dict, only_ids=None, direction=None) -> list:
    out = []
    for d in ("ingress", "egress"):
        if direction and d != direction:
            continue
        for p in sg.get(d, []):
            rid = p.get("rule_id") or ""
            targets = [("cidr", c) for c in p.get("cidrs", [])] + [("sg", g) for g in p.get("sgs", [])]
            for i, (kind, val) in enumerate(targets):
                v = {"id": _sg_target_rule_id(rid, i), "group_id": sg["id"], "egress": d == "egress", "protocol": p["protocol"],
                     "from_port": -1 if p.get("from_port") is None else p["from_port"],
                     "to_port": -1 if p.get("to_port") is None else p["to_port"],
                     "kind": kind, "value": val, "description": p.get("description", ""), "perm": p, "idx": i, "tags": p.get("rule_tags", {})}
                if only_ids is None or v["id"] in only_ids:
                    out.append(v)
    return out


def _sg_rule_xml(v: dict) -> str:
    tgt = (f"<referencedGroupInfo><groupId>{_xml_escape(v['value'])}</groupId><userId>{OWNER_ID}</userId></referencedGroupInfo>"
           if v["kind"] == "sg" else
           (f"<cidrIpv6>{_xml_escape(v['value'])}</cidrIpv6>" if ":" in v["value"] else f"<cidrIpv4>{_xml_escape(v['value'])}</cidrIpv4>"))
    return ("<item>"
            f"<securityGroupRuleId>{_xml_escape(v['id'])}</securityGroupRuleId><groupId>{_xml_escape(v['group_id'])}</groupId>"
            f"<groupOwnerId>{OWNER_ID}</groupOwnerId><isEgress>{str(v['egress']).lower()}</isEgress><ipProtocol>{_xml_escape(v['protocol'])}</ipProtocol>"
            f"<fromPort>{v['from_port']}</fromPort><toPort>{v['to_port']}</toPort>{tgt}"
            + (f"<description>{_xml_escape(v['description'])}</description>" if v["description"] else "")   # EC2 omits an unset description (F14)
            + f"{_tags_xml(v['tags'])}</item>")


def _describe_security_group_rules(store, params):
    m = _model(store)
    ids = [v for k, v in params.items() if k.startswith("SecurityGroupRuleId.")]
    rows = []
    for sg in m["sgs"].values():
        rows.extend(_sg_rule_views(sg))
    if ids:
        have = {r["id"] for r in rows}
        missing = [i for i in ids if i not in have]
        if missing:
            raise VpcError("InvalidSecurityGroupRuleId.NotFound", f"The security group rule ID '{missing[0]}' does not exist")
        rows = [r for r in rows if r["id"] in ids]
    for name, vals in _filters(params).items():
        if name == "group-id":
            rows = [r for r in rows if r["group_id"] in vals]
        elif name == "security-group-rule-id":
            rows = [r for r in rows if r["id"] in vals]
        elif name == "tag" or name.startswith("tag:") or name in ("tag-key", "tag-value"):
            rows = [r for r in rows if _tag_filter_ok(r["tags"], name, vals)]
        elif name == "owner-id":
            rows = [r for r in rows if OWNER_ID in vals]
        else:
            raise VpcError("InvalidParameterValue", f"The filter '{name}' is invalid")
    return _envelope("DescribeSecurityGroupRules", f"<securityGroupRuleSet>{''.join(_sg_rule_xml(r) for r in rows)}</securityGroupRuleSet>")


def _modify_security_group_rules(store, params):
    m = _model(store)
    sg = _find_sg(m, params.get("GroupId"))
    idxs = sorted({k.split(".")[1] for k in params if k.startswith("SecurityGroupRule.") and len(k.split(".")) >= 3}, key=int)
    for i in idxs:
        rid = str(params.get(f"SecurityGroupRule.{i}.SecurityGroupRuleId", ""))
        hit = _sg_rule_views(sg, {rid})
        if not hit:
            raise VpcError("InvalidSecurityGroupRuleId.NotFound", f"The security group rule ID '{rid}' does not exist")
        v = hit[0]; p = v["perm"]
        pre = f"SecurityGroupRule.{i}.SecurityGroupRule."
        if pre + "Description" in params:
            p["description"] = str(params[pre + "Description"])
        if pre + "IpProtocol" in params:
            p["protocol"] = str(params[pre + "IpProtocol"])
        if pre + "FromPort" in params:
            p["from_port"] = None if int(params[pre + "FromPort"]) == -1 else int(params[pre + "FromPort"])
        if pre + "ToPort" in params:
            p["to_port"] = None if int(params[pre + "ToPort"]) == -1 else int(params[pre + "ToPort"])
        for key, kind in (("CidrIpv4", "cidr"), ("CidrIpv6", "cidr"), ("ReferencedGroupId", "sg")):
            if pre + key in params:
                lst = p["cidrs"] if kind == "cidr" else p["sgs"]
                lst[lst.index(v["value"])] = str(params[pre + key])
    return _envelope("ModifySecurityGroupRules", "<return>true</return>")


def _update_sg_rule_descriptions(store, params, direction):
    m = _model(store)
    sg = _find_sg(m, params.get("GroupId"))
    for p in _parse_ip_permissions(params):
        for r in sg[direction]:
            if _perm_match(r, p):
                r["description"] = p.get("description", "")
    return _envelope("UpdateSecurityGroupRuleDescriptions" + ("Ingress" if direction == "ingress" else "Egress"), "<return>true</return>")



def _igw_xml(igw: dict) -> str:
    att = (f"<item><vpcId>{_xml_escape(igw['vpc_id'])}</vpcId><state>available</state></item>"
           if igw.get("vpc_id") else "")
    return ("<item>"
            f"<internetGatewayId>{_xml_escape(igw['id'])}</internetGatewayId>"
            f"<attachmentSet>{att}</attachmentSet>{_tags_xml(igw.get('tags', {}))}"
            "</item>")


def _create_internet_gateway(store, params):
    igw_id = _rid("igw")
    m = _model(store)
    m["igws"][igw_id] = {"id": igw_id, "vpc_id": None, "tags": _parse_tag_specifications(params).get("internet-gateway", {})}
    return _envelope("CreateInternetGateway",
                     f"<internetGateway><internetGatewayId>{igw_id}</internetGatewayId><attachmentSet/>"
                     f"{_tags_xml(m['igws'][igw_id]['tags'])}</internetGateway>")


def _describe_internet_gateways(store, params):
    m = _model(store)
    ids = [v for k, v in params.items() if k.startswith("InternetGatewayId.")]
    rows = list(m["igws"].values())
    if ids:
        _require_ids(ids, rows, "InvalidInternetGatewayID.NotFound", "internetGateway")
        rows = [g for g in rows if g["id"] in ids]
    return _envelope("DescribeInternetGateways", f"<internetGatewaySet>{''.join(_igw_xml(g) for g in rows)}</internetGatewaySet>")


def _attach_internet_gateway(store, params):
    igw_id = str(params.get("InternetGatewayId", ""))
    vpc_id = str(params.get("VpcId", ""))
    m = _model(store)
    if igw_id not in m["igws"] or vpc_id not in m["vpcs"]:
        raise VpcError("InvalidParameterValue", "IGW or VPC not found.")
    if m["igws"][igw_id]["vpc_id"]:
        raise VpcError("Resource.AlreadyAssociated", f"resource {igw_id} is already attached to a VPC.")
    m["igws"][igw_id]["vpc_id"] = vpc_id
    m["vpcs"][vpc_id]["igw"] = igw_id
    return _envelope("AttachInternetGateway", "<return>true</return>")


def _detach_internet_gateway(store, params):
    igw_id = str(params.get("InternetGatewayId", ""))
    vpc_id = str(params.get("VpcId", ""))
    m = _model(store)
    igw = m["igws"].get(igw_id)
    if igw is None or igw.get("vpc_id") != vpc_id:
        raise VpcError("Gateway.NotAttached", f"resource {igw_id} is not attached to network {vpc_id}")
    igw["vpc_id"] = None
    m["vpcs"][vpc_id]["igw"] = None
    return _envelope("DetachInternetGateway", "<return>true</return>")


def _delete_internet_gateway(store, params):
    igw_id = str(params.get("InternetGatewayId", ""))
    m = _model(store)
    igw = m["igws"].get(igw_id)
    if igw is None:
        raise VpcError("InvalidInternetGatewayID.NotFound", f"The internetGateway ID '{igw_id}' does not exist.")
    if igw.get("vpc_id"):
        raise VpcError("DependencyViolation", f"The internetGateway '{igw_id}' has dependencies and cannot be deleted.")
    m["igws"].pop(igw_id)
    return _envelope("DeleteInternetGateway", "<return>true</return>")


# ── route tables ─────────────────────────────────────────────────────────
_ROUTE_TARGET_TAG = (("nat-", "natGatewayId"), ("pcx-", "vpcPeeringConnectionId"), ("eni-", "networkInterfaceId"),
                     ("tgw-", "transitGatewayId"), ("i-", "instanceId"))


def _route_xml(r: dict) -> str:
    t = str(r.get("target", ""))
    tag = next((tg for pre, tg in _ROUTE_TARGET_TAG if t.startswith(pre)), "gatewayId")
    state = r.get("state", "active")
    origin = "CreateRouteTable" if t == "local" else "CreateRoute"
    return (f"<item><destinationCidrBlock>{_xml_escape(r['dest'])}</destinationCidrBlock>"
            f"<{tag}>{_xml_escape(t)}</{tag}><state>{state}</state><origin>{origin}</origin></item>")


def _rt_xml(rt: dict, m: dict | None = None) -> str:
    routes = "".join(_route_xml(r) for r in rt["routes"])
    routes += "".join(f"<item><destinationCidrBlock>{_xml_escape(r['dest'])}</destinationCidrBlock><gatewayId>{_xml_escape(r['target'])}</gatewayId>"
                      "<state>active</state><origin>EnableVgwRoutePropagation</origin></item>" for r in rt.get("propagated", []))
    prop_set = "".join(f"<item><gatewayId>{_xml_escape(g)}</gatewayId></item>" for g in rt.get("propagating_vgws", []))
    assocs = ""
    if rt.get("main"):
        assocs += (f"<item><routeTableAssociationId>rtbassoc-main-{_xml_escape(rt['vpc_id'])}</routeTableAssociationId>"
                   f"<routeTableId>{_xml_escape(rt['id'])}</routeTableId><main>true</main>"
                   "<associationState><state>associated</state></associationState></item>")
    assocs += "".join(f"<item><routeTableAssociationId>rtbassoc-{_xml_escape(sid)}</routeTableAssociationId>"
                       f"<routeTableId>{_xml_escape(rt['id'])}</routeTableId><subnetId>{_xml_escape(sid)}</subnetId>"
                       f"<main>false</main><associationState><state>associated</state></associationState></item>" for sid in rt["subnets"]
                       # A subnet that merely falls back to the main route table has NO association record in EC2 (only an
                       # explicit AssociateRouteTable creates one). Listing it made DisassociateRouteTable never "finish". (endurance F16)
                       if not (rt.get("main") and m is not None and not m["subnets"].get(sid, {}).get("rt_explicit")))
    assocs += _extras_core.edge_assoc_xml(rt)
    return ("<item>"
            f"<routeTableId>{_xml_escape(rt['id'])}</routeTableId><vpcId>{_xml_escape(rt['vpc_id'])}</vpcId>"
            f"<routeSet>{routes}</routeSet><associationSet>{assocs}</associationSet>"
            f"<propagatingVgwSet>{prop_set}</propagatingVgwSet>{_tags_xml(rt.get('tags', {}))}"
            "</item>")


def _create_route_table(store, params):
    vpc_id = str(params.get("VpcId", ""))
    m = _model(store)
    if vpc_id not in m["vpcs"]:
        raise VpcError("InvalidVpcID.NotFound", f"VPC {vpc_id} not found.")
    rt_id = _rid("rtb")
    m["route_tables"][rt_id] = {"id": rt_id, "vpc_id": vpc_id, "main": False,
                               "routes": [{"dest": m["vpcs"][vpc_id]["cidr"], "target": "local"}], "subnets": [],
                               "tags": _parse_tag_specifications(params).get("route-table", {})}
    return _envelope("CreateRouteTable", f"<routeTable>{_rt_xml(m['route_tables'][rt_id])[len('<item>'):-len('</item>')]}</routeTable>")


def _require_ids(ids, rows, code, noun):
    """Real EC2 fails a Describe* that names an id which does not exist (it never answers an empty list)."""
    have = {r["id"] for r in rows}
    missing = [i for i in ids if i not in have]
    if missing:
        raise VpcError(code, f"The {noun} ID{'s' if len(missing) > 1 else ''} '{', '.join(missing)}' do{'' if len(missing) > 1 else 'es'} not exist")


def _describe_route_tables(store, params):
    m = _model(store)
    ids = [v for k, v in params.items() if k.startswith("RouteTableId.")]
    rows = list(m["route_tables"].values())
    if ids:
        _require_ids(ids, rows, "InvalidRouteTableID.NotFound", "routeTable")
        rows = [rt for rt in rows if rt["id"] in ids]
    return _envelope("DescribeRouteTables", f"<routeTableSet>{''.join(_rt_xml(rt, m) for rt in rows)}</routeTableSet>")


def _delete_route_table(store, params):
    rt_id = str(params.get("RouteTableId", ""))
    m = _model(store)
    rt = m["route_tables"].get(rt_id)
    if rt is None:
        raise VpcError("InvalidRouteTableID.NotFound", f"The routeTable ID '{rt_id}' does not exist.")
    if rt.get("main"):
        raise VpcError("DependencyViolation", "The main route table cannot be deleted.")
    if rt["subnets"]:
        raise VpcError("DependencyViolation", f"The routeTable '{rt_id}' has dependencies and cannot be deleted.")
    m["route_tables"].pop(rt_id)
    return _envelope("DeleteRouteTable", "<return>true</return>")


def _create_route(store, params):
    rt_id = str(params.get("RouteTableId", ""))
    m = _model(store)
    rt = m["route_tables"].get(rt_id)
    if not rt:
        raise VpcError("InvalidRouteTableID.NotFound", f"Route table {rt_id} not found.")
    dest = str(params.get("DestinationCidrBlock", ""))
    try:
        ipaddress.ip_network(dest, strict=False)
    except ValueError:
        raise VpcError("InvalidParameterValue", f"Value ({dest}) for parameter destinationCidrBlock is invalid.")
    target = str(params.get("GatewayId") or params.get("NatGatewayId") or params.get("VpcPeeringConnectionId")
                 or params.get("TransitGatewayId") or params.get("NetworkInterfaceId") or params.get("InstanceId") or "")
    if not target:
        raise VpcError("MissingParameter", "The request must contain exactly one of gatewayId, natGatewayId, "
                                           "networkInterfaceId, vpcPeeringConnectionId or instanceId")
    if target.startswith("i-"):
        _find_instance(m, target)
    elif target.startswith("tgw-") and target not in m.setdefault("tgws", {}):
        raise VpcError("InvalidTransitGatewayID.NotFound", f"Transit gateway {target} does not exist.")
    elif target.startswith("eni-") and target not in m["enis"]:
        raise VpcError("InvalidNetworkInterfaceID.NotFound", f"The networkInterface ID '{target}' does not exist")
    if any(r["dest"] == dest for r in rt["routes"]):
        raise VpcError("RouteAlreadyExists", f"The route identified by {dest} already exists.")
    rt["routes"].append({"dest": dest, "target": target})
    return _envelope("CreateRoute", "<return>true</return>")


def _delete_route(store, params):
    rt_id = str(params.get("RouteTableId", ""))
    dest = str(params.get("DestinationCidrBlock", ""))
    m = _model(store)
    rt = m["route_tables"].get(rt_id)
    if not rt:
        raise VpcError("InvalidRouteTableID.NotFound", f"Route table {rt_id} not found.")
    rt["routes"] = [r for r in rt["routes"] if r["dest"] != dest]
    return _envelope("DeleteRoute", "<return>true</return>")


def _reassign_subnet_route_table(m: dict, subnet_id: str, new_rt_id: str) -> None:
    sn = m["subnets"][subnet_id]
    old_rt = m["route_tables"].get(sn.get("route_table"))
    if old_rt and subnet_id in old_rt["subnets"]:
        old_rt["subnets"].remove(subnet_id)
    sn["route_table"] = new_rt_id
    m["route_tables"][new_rt_id]["subnets"].append(subnet_id)


def _associate_route_table(store, params):
    m = _model(store)
    rt_id = str(params.get("RouteTableId", ""))
    subnet_id = str(params.get("SubnetId", ""))
    if params.get("GatewayId") and rt_id in m["route_tables"]:
        return _extras_core.associate_edge(m, m["route_tables"][rt_id], str(params["GatewayId"]))
    if rt_id not in m["route_tables"] or subnet_id not in m["subnets"]:
        raise VpcError("InvalidParameterValue", "Route table or subnet not found.")
    _reassign_subnet_route_table(m, subnet_id, rt_id)
    m["subnets"][subnet_id]["rt_explicit"] = True
    return _envelope("AssociateRouteTable", f"<associationId>rtbassoc-{_xml_escape(subnet_id)}</associationId>"
                                            f"<associationState><state>associated</state></associationState>")


def _disassociate_route_table(store, params):
    m = _model(store)
    assoc_id = str(params.get("AssociationId", ""))
    _edge = _extras_core.disassociate_edge(m, assoc_id)
    if _edge is not None:
        return _edge
    if assoc_id.startswith("rtbassoc-main-"):
        raise VpcError("InvalidParameterValue", "The main route table association cannot be disassociated.")
    subnet_id = assoc_id[len("rtbassoc-"):]
    sn = m["subnets"].get(subnet_id)
    if sn is None:
        raise VpcError("InvalidAssociationID.NotFound", f"The association ID '{assoc_id}' does not exist.")
    cur = m["route_tables"].get(sn.get("route_table"), {})
    if not (sn.get("rt_explicit") or not cur.get("main")):
        raise VpcError("InvalidAssociationID.NotFound", f"The association ID '{assoc_id}' does not exist.")
    main_rt = next((rt["id"] for rt in m["route_tables"].values() if rt["vpc_id"] == sn["vpc_id"] and rt.get("main")), None)
    if main_rt:
        _reassign_subnet_route_table(m, subnet_id, main_rt)
    sn["rt_explicit"] = False
    return _envelope("DisassociateRouteTable", "<return>true</return>")


def _replace_route_table_association(store, params):
    m = _model(store)
    assoc_id = str(params.get("AssociationId", ""))
    rt_id = str(params.get("RouteTableId", ""))
    if rt_id not in m["route_tables"]:
        raise VpcError("InvalidRouteTableID.NotFound", f"Route table {rt_id} not found.")
    if assoc_id.startswith("rtbassoc-main-"):
        vpc_id = assoc_id[len("rtbassoc-main-"):]
        old_main = next((rt for rt in m["route_tables"].values() if rt["vpc_id"] == vpc_id and rt.get("main")), None)
        if old_main:
            old_main["main"] = False
        m["route_tables"][rt_id]["main"] = True
        new_assoc = f"rtbassoc-main-{vpc_id}"
    else:
        subnet_id = assoc_id[len("rtbassoc-"):]
        if subnet_id not in m["subnets"]:
            raise VpcError("InvalidAssociationID.NotFound", f"The association ID '{assoc_id}' does not exist.")
        _reassign_subnet_route_table(m, subnet_id, rt_id)
        new_assoc = f"rtbassoc-{subnet_id}"
    return _envelope("ReplaceRouteTableAssociation", f"<newAssociationId>{_xml_escape(new_assoc)}</newAssociationId>")


# ── network ACLs ────────────────────────────────────────────────────────
def _nacl_xml(nacl: dict) -> str:
    entries = "".join(
        f"<item><ruleNumber>{e['rule_number']}</ruleNumber><protocol>{_xml_escape(e['protocol'])}</protocol>"
        f"<ruleAction>{'allow' if e['allow'] else 'deny'}</ruleAction><egress>{str(e['egress']).lower()}</egress>"
        f"<cidrBlock>{_xml_escape(e['cidr'])}</cidrBlock>"
        + (f"<portRange><from>{e['from_port']}</from><to>{e['to_port']}</to></portRange>" if e.get("from_port") is not None else "")
        + "</item>" for e in nacl["entries"])
    assocs = "".join(f"<item><networkAclAssociationId>aclassoc-{_xml_escape(sid)}</networkAclAssociationId>"
                      f"<networkAclId>{_xml_escape(nacl['id'])}</networkAclId><subnetId>{_xml_escape(sid)}</subnetId></item>"
                      for sid in nacl["subnets"])
    return ("<item>"
            f"<networkAclId>{_xml_escape(nacl['id'])}</networkAclId><vpcId>{_xml_escape(nacl['vpc_id'])}</vpcId>"
            f"<default>{str(nacl.get('default', False)).lower()}</default>"
            f"<entrySet>{entries}</entrySet><associationSet>{assocs}</associationSet>"
            f"{_tags_xml(nacl.get('tags', {}))}"
            "</item>")


def _create_network_acl(store, params):
    vpc_id = str(params.get("VpcId", ""))
    m = _model(store)
    if vpc_id not in m["vpcs"]:
        raise VpcError("InvalidVpcID.NotFound", f"VPC {vpc_id} not found.")
    nacl_id = _rid("acl")
    m["nacls"][nacl_id] = {"id": nacl_id, "vpc_id": vpc_id, "entries": [], "subnets": [], "default": False,
                          "tags": _parse_tag_specifications(params).get("network-acl", {})}
    return _envelope("CreateNetworkAcl",
                     f"<networkAcl>{_nacl_xml(m['nacls'][nacl_id])[len('<item>'):-len('</item>')]}</networkAcl>")


def _tag_filter_ok(tags, name, vals):
    """EC2 tag filters: tag:<Key> (value match), tag-key, tag-value. Wildcards * and ? are honoured like AWS."""
    import fnmatch
    tags = tags or {}
    if name.startswith("tag:"):
        return any(fnmatch.fnmatchcase(str(tags.get(name[4:], "\0")), v) for v in vals) and name[4:] in tags
    if name == "tag-key":
        return any(fnmatch.fnmatchcase(k, v) for k in tags for v in vals)
    if name == "tag-value":
        return any(fnmatch.fnmatchcase(str(t), v) for t in tags.values() for v in vals)
    return None


def _nacl_filter_ok(n, f):
    for name, vals in f.items():
        t = _tag_filter_ok(n.get("tags"), name, vals)
        if t is not None:
            if not t:
                return False
            continue
        if name == "vpc-id":
            ok = n["vpc_id"] in vals
        elif name == "network-acl-id":
            ok = n["id"] in vals
        elif name == "default":
            ok = str(bool(n.get("default"))).lower() in [str(v).lower() for v in vals]
        elif name == "association.subnet-id":
            ok = any(sid in vals for sid in n["subnets"])
        elif name in ("association.association-id", "association.network-acl-association-id"):
            ok = any(f"aclassoc-{sid}" in vals for sid in n["subnets"])
        elif name == "association.network-acl-id":
            ok = n["id"] in vals
        elif name == "entry.cidr":
            ok = any(e["cidr"] in vals for e in n["entries"])
        elif name == "entry.egress":
            ok = any(str(e["egress"]).lower() in [str(v).lower() for v in vals] for e in n["entries"])
        elif name == "entry.rule-action":
            ok = any(("allow" if e["allow"] else "deny") in vals for e in n["entries"])
        elif name == "entry.rule-number":
            ok = any(str(e["rule_number"]) in vals for e in n["entries"])
        elif name == "entry.protocol":
            ok = any(e["protocol"] in vals for e in n["entries"])
        elif name == "owner-id":
            ok = OWNER_ID in vals
        else:
            raise VpcError("InvalidParameterValue", f"The filter '{name}' is invalid")
        if not ok:
            return False
    return True


def _describe_network_acls(store, params):
    m = _model(store)
    ids = [v for k, v in params.items() if k.startswith("NetworkAclId.")]
    rows = list(m["nacls"].values())
    if ids:
        missing = [i for i in ids if i not in m["nacls"]]
        if missing:
            raise VpcError("InvalidNetworkAclID.NotFound", f"The network ACL ID '{missing[0]}' does not exist")
        rows = [n for n in rows if n["id"] in ids]
    f = _filters(params)
    if f:
        rows = [n for n in rows if _nacl_filter_ok(n, f)]
    return _envelope("DescribeNetworkAcls", f"<networkAclSet>{''.join(_nacl_xml(n) for n in rows)}</networkAclSet>")


def _delete_network_acl(store, params):
    nacl_id = str(params.get("NetworkAclId", ""))
    m = _model(store)
    nacl = m["nacls"].get(nacl_id)
    if nacl is None:
        raise VpcError("InvalidNetworkAclID.NotFound", f"The networkAcl ID '{nacl_id}' does not exist.")
    if nacl.get("default"):
        raise VpcError("InvalidParameterValue", "The default network ACL cannot be deleted.")
    if nacl["subnets"]:
        raise VpcError("DependencyViolation", f"The networkAcl '{nacl_id}' has dependencies and cannot be deleted.")
    m["nacls"].pop(nacl_id)
    return _envelope("DeleteNetworkAcl", "<return>true</return>")


def _create_network_acl_entry(store, params):
    m = _model(store)
    nacl = m["nacls"].get(str(params.get("NetworkAclId", "")))
    if not nacl:
        raise VpcError("InvalidNetworkAclID.NotFound", "Network ACL not found.")
    nacl["entries"].append({
        "rule_number": int(params.get("RuleNumber", 100)),
        "protocol": str(params.get("Protocol", "-1")),
        "allow": str(params.get("RuleAction", "allow")).lower() == "allow",
        "egress": str(params.get("Egress", "false")).lower() == "true",
        "cidr": str(params.get("CidrBlock", "0.0.0.0/0")),
        "from_port": int(params["PortRange.From"]) if params.get("PortRange.From") else None,
        "to_port": int(params["PortRange.To"]) if params.get("PortRange.To") else None,
    })
    return _envelope("CreateNetworkAclEntry", "<return>true</return>")


def _delete_network_acl_entry(store, params):
    m = _model(store)
    nacl = m["nacls"].get(str(params.get("NetworkAclId", "")))
    if not nacl:
        raise VpcError("InvalidNetworkAclID.NotFound", "Network ACL not found.")
    rule_number = int(params.get("RuleNumber", -1))
    egress = str(params.get("Egress", "false")).lower() == "true"
    nacl["entries"] = [e for e in nacl["entries"] if not (e["rule_number"] == rule_number and e["egress"] == egress)]
    return _envelope("DeleteNetworkAclEntry", "<return>true</return>")


def _associate_network_acl(store, params):
    """Attach a NACL to a subnet (simulator convenience; real EC2 uses
    ReplaceNetworkAclAssociation with an association id)."""
    m = _model(store)
    nacl_id = str(params.get("NetworkAclId", ""))
    subnet_id = str(params.get("SubnetId", ""))
    if nacl_id not in m["nacls"] or subnet_id not in m["subnets"]:
        raise VpcError("InvalidParameterValue", "NACL or subnet not found.")
    old_nacl = m["nacls"].get(m["subnets"][subnet_id]["nacl"])
    if old_nacl and subnet_id in old_nacl["subnets"]:
        old_nacl["subnets"].remove(subnet_id)
    m["subnets"][subnet_id]["nacl"] = nacl_id
    m["nacls"][nacl_id]["subnets"].append(subnet_id)
    return _envelope("AssociateNetworkAcl", "<return>true</return>")


def _replace_network_acl_association(store, params):
    m = _model(store)
    assoc_id = str(params.get("AssociationId", ""))
    nacl_id = str(params.get("NetworkAclId", ""))
    subnet_id = assoc_id[len("aclassoc-"):]
    if nacl_id not in m["nacls"] or subnet_id not in m["subnets"]:
        raise VpcError("InvalidParameterValue", "NACL or association not found.")
    old_nacl = m["nacls"].get(m["subnets"][subnet_id]["nacl"])
    if old_nacl and subnet_id in old_nacl["subnets"]:
        old_nacl["subnets"].remove(subnet_id)
    m["subnets"][subnet_id]["nacl"] = nacl_id
    m["nacls"][nacl_id]["subnets"].append(subnet_id)
    return _envelope("ReplaceNetworkAclAssociation", f"<newAssociationId>aclassoc-{_xml_escape(subnet_id)}</newAssociationId>")


# ── NAT gateways ────────────────────────────────────────────────────────
def _natgw_xml(gw: dict) -> str:
    addr = (f"<item><allocationId>{_xml_escape(gw['allocation_id'])}</allocationId>"
            f"<publicIp>{_xml_escape(gw.get('public_ip', ''))}</publicIp>"
            f"<privateIp>{_xml_escape(gw.get('private_ip', ''))}</privateIp>"
            f"<networkInterfaceId>{_xml_escape(gw.get('eni_id', ''))}</networkInterfaceId></item>"
            if gw.get("allocation_id") else "")
    return ("<item>"
            f"<natGatewayId>{_xml_escape(gw['id'])}</natGatewayId><vpcId>{_xml_escape(gw['vpc_id'])}</vpcId>"
            f"<subnetId>{_xml_escape(gw['subnet_id'])}</subnetId><state>{_xml_escape(gw['state'])}</state>"
            f"<connectivityType>{_xml_escape(gw['connectivity_type'])}</connectivityType>"
            f"<createTime>{_xml_escape(gw['create_time'])}</createTime>"
            f"<natGatewayAddressSet>{addr}</natGatewayAddressSet>"
            f"{_tags_xml(gw.get('tags', {}))}"
            "</item>")


def _create_nat_gateway(store, params):
    m = _model(store)
    subnet_id = str(params.get("SubnetId", ""))
    subnet = m["subnets"].get(subnet_id)
    if subnet is None:
        raise VpcError("InvalidSubnetID.NotFound", f"The subnet ID '{subnet_id}' does not exist.")
    connectivity = str(params.get("ConnectivityType") or "public")
    natgw_id = _rid("nat")
    gw = {"id": natgw_id, "vpc_id": subnet["vpc_id"], "subnet_id": subnet_id, "state": "available",
          "connectivity_type": connectivity, "create_time": _now(), "allocation_id": "",
          "tags": _parse_tag_specifications(params).get("natgateway", {})}
    if connectivity == "public":
        alloc_id = str(params.get("AllocationId") or "")
        if alloc_id and alloc_id in m["addresses"]:
            addr = m["addresses"][alloc_id]
        else:
            n = len(m["addresses"])
            alloc_id = _rid("eipalloc")
            addr = {"allocation_id": alloc_id, "public_ip": _pseudo_public_ip(n + 2000), "domain": "vpc",
                    "instance_id": "", "association_id": "", "network_interface_id": "", "private_ip": "", "tags": {}}
            m["addresses"][alloc_id] = addr
        gw["allocation_id"] = alloc_id
        gw["public_ip"] = addr["public_ip"]
    gw["private_ip"] = _allocate_private_ip(m, subnet_id, str(params.get("PrivateIpAddress") or ""))
    gw["eni_id"] = _rid("eni")
    m["nat_gateways"][natgw_id] = gw
    return _envelope("CreateNatGateway", f"<natGateway>{_natgw_xml(gw)[len('<item>'):-len('</item>')]}</natGateway>")


def _describe_nat_gateways(store, params):
    m = _model(store)
    ids = [v for k, v in params.items() if k.startswith("NatGatewayId.")]
    rows = list(m["nat_gateways"].values())
    if ids:
        _require_ids(ids, rows, "NatGatewayNotFound", "NAT gateway")
        rows = [g for g in rows if g["id"] in ids]
    return _envelope("DescribeNatGateways", f"<natGatewaySet>{''.join(_natgw_xml(g) for g in rows)}</natGatewaySet>")


def _delete_nat_gateway(store, params):
    natgw_id = str(params.get("NatGatewayId", ""))
    m = _model(store)
    if natgw_id not in m["nat_gateways"]:
        raise VpcError("NatGatewayNotFound", f"The Nat Gateway ID '{natgw_id}' does not exist.")
    m["nat_gateways"][natgw_id]["state"] = "deleted"
    m["nat_gateways"].pop(natgw_id)
    return _envelope("DeleteNatGateway", "<return>true</return>")


# ── egress-only internet gateways ───────────────────────────────────────
def _eigw_xml(g: dict) -> str:
    att = f"<item><vpcId>{_xml_escape(g['vpc_id'])}</vpcId><state>attached</state></item>" if g.get("vpc_id") else ""
    return ("<item>"
            f"<egressOnlyInternetGatewayId>{_xml_escape(g['id'])}</egressOnlyInternetGatewayId>"
            f"<attachmentSet>{att}</attachmentSet>{_tags_xml(g.get('tags', {}))}"
            "</item>")


def _create_egress_only_internet_gateway(store, params):
    m = _model(store)
    vpc_id = str(params.get("VpcId", ""))
    if vpc_id not in m["vpcs"]:
        raise VpcError("InvalidVpcID.NotFound", f"VPC {vpc_id} not found.")
    eigw_id = _rid("eigw")
    m["eigws"][eigw_id] = {"id": eigw_id, "vpc_id": vpc_id, "tags": _parse_tag_specifications(params).get("egress-only-internet-gateway", {})}
    return _envelope("CreateEgressOnlyInternetGateway", f"<egressOnlyInternetGateway>{_eigw_xml(m['eigws'][eigw_id])[len('<item>'):-len('</item>')]}</egressOnlyInternetGateway>")


def _describe_egress_only_internet_gateways(store, params):
    m = _model(store)
    return _envelope("DescribeEgressOnlyInternetGateways", f"<egressOnlyInternetGatewaySet>{''.join(_eigw_xml(g) for g in m['eigws'].values())}</egressOnlyInternetGatewaySet>")


def _delete_egress_only_internet_gateway(store, params):
    eigw_id = str(params.get("EgressOnlyInternetGatewayId", ""))
    m = _model(store)
    if eigw_id not in m["eigws"]:
        raise VpcError("InvalidGatewayID.NotFound", f"The gateway ID '{eigw_id}' does not exist.")
    m["eigws"].pop(eigw_id)
    return _envelope("DeleteEgressOnlyInternetGateway", "<return>true</return>")


# ── DHCP option sets ─────────────────────────────────────────────────────
def _parse_dhcp_configurations(params: dict) -> dict:
    opts: dict = {}
    idxs = sorted({k.split(".")[1] for k in params if k.startswith("DhcpConfiguration.") and len(k.split(".")) >= 3}, key=int)
    for i in idxs:
        key = params.get(f"DhcpConfiguration.{i}.Key")
        if not key:
            continue
        vals = [v for k, v in params.items() if k.startswith(f"DhcpConfiguration.{i}.Value.")]
        opts[str(key)] = ", ".join(str(v) for v in vals) if vals else ""
    return opts


def _dopt_xml(d: dict) -> str:
    cfgs = "".join(f"<item><key>{_xml_escape(k)}</key><valueSet><item><value>{_xml_escape(v)}</value></item></valueSet></item>"
                    for k, v in d.get("options", {}).items())
    return ("<item>"
            f"<dhcpOptionsId>{_xml_escape(d['id'])}</dhcpOptionsId><dhcpConfigurationSet>{cfgs}</dhcpConfigurationSet>"
            f"{_tags_xml(d.get('tags', {}))}"
            "</item>")


def _create_dhcp_options(store, params):
    m = _model(store)
    dopt_id = _rid("dopt")
    m["dhcp_options"][dopt_id] = {"id": dopt_id, "default": False, "options": _parse_dhcp_configurations(params),
                                  "tags": _parse_tag_specifications(params).get("dhcp-options", {})}
    return _envelope("CreateDhcpOptions", f"<dhcpOptions>{_dopt_xml(m['dhcp_options'][dopt_id])[len('<item>'):-len('</item>')]}</dhcpOptions>")


def _describe_dhcp_options(store, params):
    m = _model(store)
    return _envelope("DescribeDhcpOptions", f"<dhcpOptionsSet>{''.join(_dopt_xml(d) for d in m['dhcp_options'].values())}</dhcpOptionsSet>")


def _delete_dhcp_options(store, params):
    dopt_id = str(params.get("DhcpOptionsId", ""))
    m = _model(store)
    if dopt_id not in m["dhcp_options"]:
        raise VpcError("InvalidDhcpOptionsID.NotFound", f"The dhcpOptions ID '{dopt_id}' does not exist.")
    if m["dhcp_options"][dopt_id].get("default"):
        raise VpcError("InvalidParameterValue", "The default DHCP options set cannot be deleted.")
    m["dhcp_options"].pop(dopt_id)
    return _envelope("DeleteDhcpOptions", "<return>true</return>")


def _effective_dns_servers(m: dict, vpc_id: str) -> list:
    """The resolver address(es) instances in this VPC actually get: real once enforced — flip
    enableDnsSupport off, or associate a DHCP option set naming real server IPs instead of
    AmazonProvidedDNS, and DescribeVpcDnsResolution (+ whatever reaches those IPs through the
    normal route-table/SG/NACL path) changes with it; this is no longer stored-and-ignored."""
    v = m["vpcs"].get(vpc_id)
    if v is None or not v.get("enable_dns_support", True):
        return []
    dopt = m["dhcp_options"].get(v.get("dhcp_options_id") or "")
    raw = (dopt or {}).get("options", {}).get("domain-name-servers", "AmazonProvidedDNS")
    servers = [s.strip() for s in str(raw).split(",") if s.strip()]
    if not servers or servers == ["AmazonProvidedDNS"]:
        try:
            net = ipaddress.ip_network(v["cidr"], strict=False)
            return [str(net.network_address + 2)] if net.num_addresses > 2 else []
        except (ValueError, IndexError):
            return []
    return [s for s in servers if s != "AmazonProvidedDNS"]


def _describe_vpc_dns_resolution(store, params):
    """Simulator data-plane verb (not a real EC2 action): the effective DNS configuration a
    VPC's DHCP option set + enableDnsSupport attribute actually produce — domain-name-servers
    that are not AmazonProvidedDNS name REAL IPs an instance must route to, so pair this with
    AnalyzeReachability(DestinationIp=<one of dnsServerSet>, Port=53) to check it actually works."""
    m = _model(store)
    vpc_id = str(params.get("VpcId", ""))
    v = m["vpcs"].get(vpc_id)
    if v is None:
        raise VpcError("InvalidVpcID.NotFound", f"VPC {vpc_id} not found.")
    dopt = m["dhcp_options"].get(v.get("dhcp_options_id") or "", {})
    servers = _effective_dns_servers(m, vpc_id)
    amazon_provided = str(dopt.get("options", {}).get("domain-name-servers", "AmazonProvidedDNS")) == "AmazonProvidedDNS"
    servers_xml = "".join(f"<item>{_xml_escape(s)}</item>" for s in servers)
    return _envelope("DescribeVpcDnsResolution",
                     f"<dnsSupportEnabled>{str(v.get('enable_dns_support', True)).lower()}</dnsSupportEnabled>"
                     f"<amazonProvidedDns>{str(amazon_provided).lower()}</amazonProvidedDns>"
                     f"<domainName>{_xml_escape(dopt.get('options', {}).get('domain-name', ''))}</domainName>"
                     f"<dnsServerSet>{servers_xml}</dnsServerSet>")


def _associate_dhcp_options(store, params):
    m = _model(store)
    vpc_id = str(params.get("VpcId", ""))
    dopt_id = str(params.get("DhcpOptionsId", ""))
    if vpc_id not in m["vpcs"]:
        raise VpcError("InvalidVpcID.NotFound", f"VPC {vpc_id} not found.")
    if dopt_id != "default" and dopt_id not in m["dhcp_options"]:
        raise VpcError("InvalidDhcpOptionsID.NotFound", f"The dhcpOptions ID '{dopt_id}' does not exist.")
    m["vpcs"][vpc_id]["dhcp_options_id"] = dopt_id if dopt_id != "default" else _default_dhcp_options(m)
    return _envelope("AssociateDhcpOptions", "<return>true</return>")


# ── managed prefix lists ─────────────────────────────────────────────────
def _parse_prefix_entries(params: dict) -> list:
    entries = []
    idxs = sorted({k.split(".")[1] for k in params if k.startswith("Entry.") and len(k.split(".")) >= 3}, key=int)
    for i in idxs:
        cidr = params.get(f"Entry.{i}.Cidr")
        if cidr:
            entries.append({"cidr": str(cidr), "description": str(params.get(f"Entry.{i}.Description", ""))})
    return entries


def _pl_xml(pl: dict) -> str:
    return ("<item>"
            f"<prefixListId>{_xml_escape(pl['id'])}</prefixListId><prefixListName>{_xml_escape(pl['name'])}</prefixListName>"
            f"<addressFamily>{_xml_escape(pl['address_family'])}</addressFamily><maxEntries>{pl['max_entries']}</maxEntries>"
            f"<state>{_xml_escape(pl['state'])}</state><ownerId>{OWNER_ID}</ownerId><version>{pl['version']}</version>"
            f"{_tags_xml(pl.get('tags', {}))}"
            "</item>")


def _create_managed_prefix_list(store, params):
    m = _model(store)
    name = str(params.get("PrefixListName", ""))
    pl_id = _rid("pl")
    pl = {"id": pl_id, "name": name, "max_entries": int(params.get("MaxEntries", 10) or 10),
          "address_family": str(params.get("AddressFamily") or "IPv4"), "state": "create-complete", "version": 1,
          "entries": _parse_prefix_entries(params), "tags": _parse_tag_specifications(params).get("prefix-list", {})}
    m["prefix_lists"][pl_id] = pl
    return _envelope("CreateManagedPrefixList", f"<prefixList>{_pl_xml(pl)[len('<item>'):-len('</item>')]}</prefixList>")


def _describe_managed_prefix_lists(store, params):
    m = _model(store)
    ids = [v for k, v in params.items() if k.startswith("PrefixListId.")]
    rows = list(m["prefix_lists"].values())
    if ids:
        missing = [i for i in ids if i not in m["prefix_lists"]]
        if missing:
            raise VpcError("InvalidPrefixListID.NotFound", f"The prefix list ID '{missing[0]}' does not exist.")
        rows = [pl for pl in rows if pl["id"] in ids]
    for name, vals in _filters(params).items():
        t = None
        if name.startswith("tag") :
            rows = [pl for pl in rows if _tag_filter_ok(pl.get("tags"), name, vals)]
        elif name == "prefix-list-id":
            rows = [pl for pl in rows if pl["id"] in vals]
        elif name == "prefix-list-name":
            rows = [pl for pl in rows if pl["name"] in vals]
        elif name == "owner-id":
            rows = [pl for pl in rows if OWNER_ID in vals]
        else:
            raise VpcError("InvalidParameterValue", f"The filter '{name}' is invalid")
    return _envelope("DescribeManagedPrefixLists", f"<prefixListSet>{''.join(_pl_xml(pl) for pl in rows)}</prefixListSet>")


def _get_managed_prefix_list_entries(store, params):
    m = _model(store)
    pl = m["prefix_lists"].get(str(params.get("PrefixListId", "")))
    if pl is None:
        raise VpcError("InvalidPrefixListID.NotFound", f"The prefix list ID '{params.get('PrefixListId', '')}' does not exist.")
    want = int(params["TargetVersion"]) if params.get("TargetVersion") else pl["version"]
    hist = pl.get("history", {})
    entries = hist.get(str(want), pl["entries"]) if want != pl["version"] else pl["entries"]
    items = "".join(f"<item><cidr>{_xml_escape(e['cidr'])}</cidr><description>{_xml_escape(e.get('description', ''))}</description></item>"
                    for e in entries)
    return _envelope("GetManagedPrefixListEntries", f"<entrySet>{items}</entrySet>")


def _modify_managed_prefix_list(store, params):
    m = _model(store)
    pl_id = str(params.get("PrefixListId", ""))
    pl = m["prefix_lists"].get(pl_id)
    if pl is None:
        raise VpcError("InvalidPrefixListID.NotFound", f"The prefix list ID '{pl_id}' does not exist.")
    cur = params.get("CurrentVersion")
    if cur and int(cur) != pl["version"]:
        raise VpcError("IncorrectState", f"The prefix list '{pl_id}' is at version {pl['version']}, not {cur}.")
    pl.setdefault("history", {})[str(pl["version"])] = [dict(e) for e in pl["entries"]]
    if params.get("PrefixListName"):
        pl["name"] = str(params["PrefixListName"])
    if params.get("MaxEntries"):
        pl["max_entries"] = int(params["MaxEntries"])
    add = []
    for i in sorted({k.split(".")[1] for k in params if k.startswith("AddEntry.") and len(k.split(".")) >= 3}, key=int):
        add.append({"cidr": str(params.get(f"AddEntry.{i}.Cidr", "")), "description": str(params.get(f"AddEntry.{i}.Description", ""))})
    rm = {str(v) for k, v in params.items() if k.startswith("RemoveEntry.") and k.endswith(".Cidr")}
    entries = [e for e in pl["entries"] if e["cidr"] not in rm] + [e for e in add if e["cidr"]]
    if len(entries) > pl["max_entries"]:
        raise VpcError("PrefixListMaxEntriesExceeded", f"The prefix list '{pl_id}' would exceed its maximum of {pl['max_entries']} entries.")
    if add or rm:
        pl["entries"] = entries
        pl["version"] += 1
    return _envelope("ModifyManagedPrefixList", f"<prefixList>{_pl_xml(pl)[len('<item>'):-len('</item>')]}</prefixList>")


def _delete_managed_prefix_list(store, params):
    pl_id = str(params.get("PrefixListId", ""))
    m = _model(store)
    pl = m["prefix_lists"].get(pl_id)
    if pl is None:
        raise VpcError("InvalidPrefixListID.NotFound", f"The prefix list ID '{pl_id}' does not exist.")
    pl["state"] = "delete-complete"
    m["prefix_lists"].pop(pl_id)
    return _envelope("DeleteManagedPrefixList", f"<prefixList>{_pl_xml(pl)[len('<item>'):-len('</item>')]}</prefixList>")


# ── VPC peering connections ──────────────────────────────────────────────
def _pcx_xml(pcx: dict) -> str:
    return ("<item>"
            f"<vpcPeeringConnectionId>{_xml_escape(pcx['id'])}</vpcPeeringConnectionId>"
            f"<requesterVpcInfo><vpcId>{_xml_escape(pcx['requester_vpc_id'])}</vpcId><ownerId>{OWNER_ID}</ownerId></requesterVpcInfo>"
            f"<accepterVpcInfo><vpcId>{_xml_escape(pcx['accepter_vpc_id'])}</vpcId><ownerId>{OWNER_ID}</ownerId></accepterVpcInfo>"
            f"<status><code>{_xml_escape(pcx['status'])}</code></status>"
            f"{_tags_xml(pcx.get('tags', {}))}"
            "</item>")


def _create_vpc_peering_connection(store, params):
    m = _model(store)
    vpc_id = str(params.get("VpcId", ""))
    peer_vpc_id = str(params.get("PeerVpcId", ""))
    if vpc_id not in m["vpcs"] or peer_vpc_id not in m["vpcs"]:
        raise VpcError("InvalidVpcID.NotFound", "VPC or peer VPC not found.")
    pcx_id = _rid("pcx")
    m["peering_connections"][pcx_id] = {"id": pcx_id, "requester_vpc_id": vpc_id, "accepter_vpc_id": peer_vpc_id,
                                        "status": "pending-acceptance", "tags": _parse_tag_specifications(params).get("vpc-peering-connection", {})}
    return _envelope("CreateVpcPeeringConnection", f"<vpcPeeringConnection>{_pcx_xml(m['peering_connections'][pcx_id])[len('<item>'):-len('</item>')]}</vpcPeeringConnection>")


def _describe_vpc_peering_connections(store, params):
    m = _model(store)
    return _envelope("DescribeVpcPeeringConnections", f"<vpcPeeringConnectionSet>{''.join(_pcx_xml(p) for p in m['peering_connections'].values())}</vpcPeeringConnectionSet>")


def _accept_vpc_peering_connection(store, params):
    m = _model(store)
    pcx_id = str(params.get("VpcPeeringConnectionId", ""))
    pcx = m["peering_connections"].get(pcx_id)
    if pcx is None:
        raise VpcError("InvalidVpcPeeringConnectionID.NotFound", f"The VPC peering connection '{pcx_id}' does not exist.")
    pcx["status"] = "active"
    return _envelope("AcceptVpcPeeringConnection", f"<vpcPeeringConnection>{_pcx_xml(pcx)[len('<item>'):-len('</item>')]}</vpcPeeringConnection>")


def _delete_vpc_peering_connection(store, params):
    pcx_id = str(params.get("VpcPeeringConnectionId", ""))
    m = _model(store)
    if pcx_id not in m["peering_connections"]:
        raise VpcError("InvalidVpcPeeringConnectionID.NotFound", f"The VPC peering connection '{pcx_id}' does not exist.")
    m["peering_connections"][pcx_id]["status"] = "deleted"
    m["peering_connections"].pop(pcx_id)
    return _envelope("DeleteVpcPeeringConnection", "<return>true</return>")


# ── VPC route servers ────────────────────────────────────────────────────
def _rs_xml(rs: dict) -> str:
    return ("<item>"
            f"<routeServerId>{_xml_escape(rs['id'])}</routeServerId><amazonSideAsn>{rs['asn']}</amazonSideAsn>"
            f"<state>{_xml_escape(rs['state'])}</state>"
            f"{_tags_xml(rs.get('tags', {}))}"
            "</item>")


def _create_route_server(store, params):
    m = _model(store)
    rs_id = _rid("rs")
    rs = {"id": rs_id, "asn": int(params.get("AmazonSideAsn", 64512) or 64512), "state": "available",
          "tags": _parse_tag_specifications(params).get("route-server", {})}
    m["route_servers"][rs_id] = rs
    return _envelope("CreateRouteServer", f"<routeServer>{_rs_xml(rs)[len('<item>'):-len('</item>')]}</routeServer>")


def _describe_route_servers(store, params):
    m = _model(store)
    return _envelope("DescribeRouteServers", f"<routeServerSet>{''.join(_rs_xml(rs) for rs in m['route_servers'].values())}</routeServerSet>")


def _delete_route_server(store, params):
    rs_id = str(params.get("RouteServerId", ""))
    m = _model(store)
    if rs_id not in m["route_servers"]:
        raise VpcError("InvalidRouteServerID.NotFound", f"The route server ID '{rs_id}' does not exist.")
    m["route_servers"].pop(rs_id)
    return _envelope("DeleteRouteServer", "<return>true</return>")


def _vpc_xml(v: dict, m: dict) -> str:
    main_rt = next((rt["id"] for rt in m["route_tables"].values() if rt["vpc_id"] == v["id"] and rt.get("main")), "")
    return ("<item>"
            f"<vpcId>{_xml_escape(v['id'])}</vpcId><cidrBlock>{_xml_escape(v['cidr'])}</cidrBlock>"
            f"<state>available</state><instanceTenancy>{_xml_escape(v.get('tenancy', 'default'))}</instanceTenancy>"
            f"<dhcpOptionsId>{_xml_escape(v.get('dhcp_options_id', ''))}</dhcpOptionsId>"
            f"<isDefault>{str(bool(v.get('default'))).lower()}</isDefault>"
            f"<mainRouteTableId>{_xml_escape(main_rt)}</mainRouteTableId>"
            f"<mainNetworkAclId>{_xml_escape(v.get('default_nacl', ''))}</mainNetworkAclId>"
            f"<ownerId>{OWNER_ID}</ownerId>"
            + _extras_core.cidr_assoc_xml(v) + _tags_xml(v.get('tags', {})) + "</item>")


def _describe_vpcs(store, params):
    m = _model(store)
    _ensure_default_network(m)
    ids = [v for k, v in params.items() if k.startswith("VpcId.")]
    rows = list(m["vpcs"].values())
    if ids:
        _require_ids(ids, rows, "InvalidVpcID.NotFound", "vpc")
        rows = [v for v in rows if v["id"] in ids]
    items = "".join(_vpc_xml(v, m) for v in rows)
    return _envelope("DescribeVpcs", f"<vpcSet>{items}</vpcSet>")


def _subnet_xml(s: dict) -> str:
    return ("<item>"
            f"<subnetId>{_xml_escape(s['id'])}</subnetId><vpcId>{_xml_escape(s['vpc_id'])}</vpcId>"
            f"<cidrBlock>{_xml_escape(s['cidr'])}</cidrBlock><availabilityZone>{_xml_escape(s.get('az', ''))}</availabilityZone>"
            f"<state>available</state><defaultForAz>{str(bool(s.get('default'))).lower()}</defaultForAz>"
            f"<mapPublicIpOnLaunch>{str(bool(s.get('map_public_ip'))).lower()}</mapPublicIpOnLaunch>"
            f"<availableIpAddressCount>{max(0, _subnet_capacity(s['cidr']) - 5)}</availableIpAddressCount>"
            f"<routeTableId>{_xml_escape(s.get('route_table') or '')}</routeTableId>"
            f"<networkAclId>{_xml_escape(s.get('nacl') or '')}</networkAclId>"
            f"<ownerId>{OWNER_ID}</ownerId>{_tags_xml(s.get('tags', {}))}"
            "</item>")


def _subnet_capacity(cidr: str) -> int:
    try:
        return ipaddress.ip_network(cidr, strict=False).num_addresses
    except ValueError:
        return 0


def _describe_subnets(store, params):
    m = _model(store)
    _ensure_default_network(m)
    ids = [v for k, v in params.items() if k.startswith("SubnetId.")]
    rows = list(m["subnets"].values())
    if ids:
        _require_ids(ids, rows, "InvalidSubnetID.NotFound", "subnet")
        rows = [s for s in rows if s["id"] in ids]
    items = "".join(_subnet_xml(s) for s in rows)
    return _envelope("DescribeSubnets", f"<subnetSet>{items}</subnetSet>")


# ── subnet CIDR reservations ────────────────────────────────────────────────
# AWS carves out a piece of a subnet's CIDR (e.g. for an on-prem range mapped into the
# subnet) so EC2 never auto-assigns an address from it; _allocate_private_ip enforces that.
def _scr_xml(r: dict) -> str:
    return ("<item>"
            f"<subnetCidrReservationId>{_xml_escape(r['id'])}</subnetCidrReservationId>"
            f"<subnetId>{_xml_escape(r['subnet_id'])}</subnetId><cidr>{_xml_escape(r['cidr'])}</cidr>"
            f"<reservationType>{_xml_escape(r['reservation_type'])}</reservationType>"
            f"<ownerId>{OWNER_ID}</ownerId><description>{_xml_escape(r.get('description', ''))}</description>"
            "</item>")


def _create_subnet_cidr_reservation(store, params):
    m = _model(store)
    subnet_id = str(params.get("SubnetId", ""))
    sn = m["subnets"].get(subnet_id)
    if sn is None:
        raise VpcError("InvalidSubnetID.NotFound", f"The subnet '{subnet_id}' does not exist.")
    cidr = str(params.get("Cidr", ""))
    subnet_net = ipaddress.ip_network(sn["cidr"], strict=False)
    try:
        res_net = ipaddress.ip_network(cidr, strict=False)
    except ValueError:
        raise VpcError("InvalidParameterValue", f"Invalid CIDR: {cidr}")
    if not (res_net.network_address >= subnet_net.network_address and res_net.broadcast_address <= subnet_net.broadcast_address):
        raise VpcError("InvalidParameterValue", f"CIDR {cidr} is not within the subnet's CIDR block {sn['cidr']}")
    used = _used_ips(m, subnet_id)
    if any(ipaddress.ip_address(ip) in res_net for ip in used if ip):
        raise VpcError("InvalidParameterValue", f"CIDR {cidr} overlaps an address already in use in subnet {subnet_id}")
    for other in m["subnet_cidr_reservations"].values():
        if other["subnet_id"] == subnet_id and res_net.overlaps(ipaddress.ip_network(other["cidr"], strict=False)):
            raise VpcError("InvalidParameterValue", f"CIDR {cidr} overlaps an existing reservation ({other['cidr']})")
    r_id = _rid("scr")
    reservation_type = str(params.get("ReservationType") or "explicit")
    r = {"id": r_id, "subnet_id": subnet_id, "cidr": cidr, "reservation_type": reservation_type,
         "description": str(params.get("Description", ""))}
    m["subnet_cidr_reservations"][r_id] = r
    return _envelope("CreateSubnetCidrReservation", f"<subnetCidrReservation>{_scr_xml(r)[len('<item>'):-len('</item>')]}</subnetCidrReservation>")


def _get_subnet_cidr_reservations(store, params):
    m = _model(store)
    subnet_id = str(params.get("SubnetId", ""))
    rows = [r for r in m["subnet_cidr_reservations"].values() if r["subnet_id"] == subnet_id]
    items = "".join(_scr_xml(r) for r in rows)
    return _envelope("GetSubnetCidrReservations", f"<subnetIpv4CidrReservationSet>{items}</subnetIpv4CidrReservationSet><subnetIpv6CidrReservationSet></subnetIpv6CidrReservationSet>")


def _delete_subnet_cidr_reservation(store, params):
    m = _model(store)
    r_id = str(params.get("SubnetCidrReservationId", ""))
    r = m["subnet_cidr_reservations"].get(r_id)
    if r is None:
        raise VpcError("InvalidParameterValue", f"The subnet CIDR reservation '{r_id}' does not exist.")
    m["subnet_cidr_reservations"].pop(r_id)
    return _envelope("DeleteSubnetCidrReservation", f"<deletedSubnetCidrReservation>{_scr_xml(r)[len('<item>'):-len('</item>')]}</deletedSubnetCidrReservation>")


# ── data plane: reachability analyzer ──────────────────────────────────────
# ── reachability: ONE evaluator (core/netsim) for the analyzer verb, Reachability Analyzer
#    (Network Insights paths/analyses) and the offline packet enforcer ─────────────────────
def _netsim():
    try:
        from core.netsim import evaluate as ev, from_aws as fa, model as nm
    except ImportError:                                  # pragma: no cover - flat layout
        from netsim import evaluate as ev, from_aws as fa, model as nm   # type: ignore
    return ev, fa, nm


def _find_subnet_for_ip(m, ip):
    for sn in m["subnets"].values():
        try:
            if ipaddress.ip_address(ip) in ipaddress.ip_network(sn["cidr"], strict=False):
                return sn
        except ValueError:
            continue
    return None


_CODE_TEXT = {
    "NO_ROUTE": "no route to the destination", "BLACKHOLE_ROUTE": "route is a blackhole",
    "INGRESS_DENIED": "destination security group ingress does not allow it",
    "EGRESS_DENIED": "source security group egress does not allow it",
    "ACL_INGRESS_DENIED": "destination subnet NACL blocks ingress", "ACL_EGRESS_DENIED": "source subnet NACL blocks egress",
    "ACL_RETURN_DENIED": "subnet NACL blocks the return traffic (stateless)",
    "NO_PUBLIC_IP": "no public IPv4 address for internet gateway egress",
    "IGW_DETACHED": "route to a detached internet gateway (blackhole)",
    "NAT_UNAVAILABLE": "NAT gateway unavailable", "NAT_NO_IGW_ROUTE": "NAT gateway's subnet has no route to an internet gateway",
    "NAT_PRIVATE": "private NAT gateway cannot reach the internet",
    "PEERING_INACTIVE": "VPC peering connection not active", "PEERING_NOT_TRANSITIVE": "VPC peering is not transitive",
    "PEERING_NO_RETURN_ROUTE": "no return route over the VPC peering connection",
    "TGW_NOT_ATTACHED": "the VPC has no available attachment to the transit gateway",
    "TGW_NO_ASSOCIATION": "the attachment is not associated with a transit gateway route table",
    "TGW_NO_ROUTE": "the transit gateway route table has no route to the destination",
    "TGW_BLACKHOLE_ROUTE": "the transit gateway route is a blackhole",
    "TGW_NO_RETURN_ROUTE": "no return route in the destination attachment's transit gateway route table",
    "TGW_NO_VPC_RETURN_ROUTE": "no return route over the transit gateway in the destination VPC's route table",
    "VGW_NOT_ATTACHED": "the virtual private gateway is not attached to the VPC",
    "VGW_NO_VPN_ROUTE": "no VPN connection on the virtual private gateway has a route to the destination",
    "PRIVATE_DEST_VIA_GATEWAY": "private destination is not routable via a gateway",
    "SOURCE_DEST_CHECK": "appliance has source/destination check enabled",
    "NOT_PUBLIC": "destination has no public IPv4 address", "NO_DESTINATION": "no network interface at the destination",
    "UNSUPPORTED_TARGET": "route target type is not simulated",
    "BLOCKED_PUBLIC_ACCESS": "VPC Block Public Access blocks this internet gateway path",
    "NETWORK_FIREWALL_DROP": "an AWS Network Firewall endpoint on the path drops the packet",
}
# Reachability Analyzer explanation codes (closest native code; others pass the netsim code through)
_EXPLANATION_CODE = {
    "INGRESS_DENIED": "ENI_SG_RULES_MISMATCH", "EGRESS_DENIED": "ENI_SG_RULES_MISMATCH",
    "ACL_INGRESS_DENIED": "SUBNET_ACL_RESTRICTION", "ACL_EGRESS_DENIED": "SUBNET_ACL_RESTRICTION",
    "ACL_RETURN_DENIED": "SUBNET_ACL_RESTRICTION", "NO_ROUTE": "NO_ROUTE_TO_DESTINATION",
    "PRIVATE_DEST_VIA_GATEWAY": "NO_ROUTE_TO_DESTINATION", "BLACKHOLE_ROUTE": "NO_ROUTE_TO_DESTINATION",
    "TGW_NOT_ATTACHED": "NO_ROUTE_TO_DESTINATION", "TGW_NO_ASSOCIATION": "NO_ROUTE_TO_DESTINATION", "TGW_NO_ROUTE": "NO_ROUTE_TO_DESTINATION",
    "TGW_BLACKHOLE_ROUTE": "NO_ROUTE_TO_DESTINATION", "VGW_NOT_ATTACHED": "NO_ROUTE_TO_DESTINATION",
    "VGW_NO_VPN_ROUTE": "NO_ROUTE_TO_DESTINATION",
}


def _endpoint_ref(m, topo, ep: dict, nm):
    """Resolve an analyzer endpoint {instance_id | eni_id | ip [+ security_group_ids]} to a netsim
    interface id, or to a plain IP string (= outside the VPCs). A bare in-subnet IP that is no
    interface becomes a synthetic interface carrying the given SGs (the legacy verb's contract)."""
    if ep.get("instance_id"):
        _find_instance(m, ep["instance_id"])
        return _netsim()[1].primary_eni(ep["instance_id"])
    if ep.get("eni_id"):
        if ep["eni_id"] not in topo.interfaces:
            raise VpcError("InvalidNetworkInterfaceID.NotFound", f"The networkInterface ID '{ep['eni_id']}' does not exist")
        return ep["eni_id"]
    ip = ep.get("ip", "")
    hit = topo.iface_by_ip(ip)
    if hit is not None and hit.ip == ip:
        return hit.id
    sn = _find_subnet_for_ip(m, ip)
    if sn is not None and sn["id"] in topo.subnets:
        sgs = list(ep.get("security_group_ids") or [])
        iid = f"ip:{ip}"
        topo.add(nm.Interface(id=iid, subnet=sn["id"], ip=ip, groups=sgs, rulesets=sgs))
        return iid
    return ip


def _push_nat_metrics(store, nat_id: str, now: float) -> None:
    """The one CloudWatch metric family Vyomi can honestly derive for a NAT gateway: each time
    the shared reachability evaluator actually traverses it with a passing verdict is a real,
    non-synthetic unit of activity (AnalyzeReachability / Reachability Analyzer / Network Access
    Analyzer all funnel through reach() below) — never a random background series."""
    cw = getattr(store, "cw_store", None)
    if cw is None:
        return
    dims = [{"Name": "NatGatewayId", "Value": nat_id}]
    for name, val, unit in (("ActiveConnectionCount", 1.0, "Count"), ("ConnectionEstablishedCount", 1.0, "Count"),
                            ("BytesOutToDestination", 84.0, "Bytes"), ("PacketsOutToDestination", 1.0, "Count")):
        _cw_core.ingest_internal_metric(cw, "AWS/NATGateway", name, dims, val, unit=unit, ts=now)


def reach(store, source: dict, dest: dict, port, protocol: str = "tcp", src_port=None):
    """netsim Verdict for two analyzer endpoints (dicts, see _endpoint_ref)."""
    ev, fa, nm = _netsim()
    m = _model(store)
    topo = fa.from_aws(m)
    src = _endpoint_ref(m, topo, source, nm)
    dst = _endpoint_ref(m, topo, dest, nm)
    v = ev.reach(topo, src, dst, protocol, int(port) if port not in (None, "") else None, src_port)
    now = time.time()
    for h in v.hops:
        if h.component == "nat-gateway" and h.decision == "pass" and h.id in m["nat_gateways"]:
            _push_nat_metrics(store, h.id, now)
    return v


def analyze_reachability(store, source: dict, dest: dict, port: int, protocol: str = "tcp") -> dict:
    """Evaluate whether `source` can reach `dest` on `port` with the shared netsim evaluator
    (routes, IGW/NAT/peering semantics, SGs, stateless NACLs incl. the ephemeral return path).
    source/dest: {ip, security_group_ids?} | {instance_id} | {eni_id}.
    Returns {reachable, reason, path: [step strings], code, hops: [...]}"""
    m = _model(store)
    if not (source.get("instance_id") or source.get("eni_id")) and _find_subnet_for_ip(m, source.get("ip", "")) is None:
        return {"reachable": False, "reason": "source IP is not in any subnet", "path": [], "code": "NO_SOURCE", "hops": []}
    v = reach(store, source, dest, port, protocol)
    path = [f"{h.component} {h.id}: {h.decision}" + (f" ({h.detail})" if h.detail else "") for h in v.hops]
    reason = "path is open" if v.reachable else f"{_CODE_TEXT.get(v.code, v.code)} — {v.reason}"
    return {"reachable": v.reachable, "reason": reason, "path": path, "code": v.code,
            "hops": [h.__dict__ for h in v.hops]}


def _analyze_reachability_action(store, params):
    """Simulator data-plane verb: AnalyzeReachability. Endpoints via Source.Ip /
    Source.SecurityGroupId.N / Source.InstanceId / Source.NetworkInterfaceId (same for Destination)."""
    def endpoint(prefix):
        sgs = [v for k, v in params.items() if k.startswith(f"{prefix}.SecurityGroupId")]
        return {"ip": params.get(f"{prefix}.Ip", ""), "security_group_ids": sgs,
                "instance_id": params.get(f"{prefix}.InstanceId", ""), "eni_id": params.get(f"{prefix}.NetworkInterfaceId", "")}
    result = analyze_reachability(store, endpoint("Source"), endpoint("Destination"),
                                  int(params.get("DestinationPort", 0) or 0),
                                  str(params.get("Protocol", "tcp")))
    steps = "".join(f"<item>{_xml_escape(s)}</item>" for s in result["path"])
    return _envelope("AnalyzeReachability",
                     f"<reachable>{str(result['reachable']).lower()}</reachable>"
                     f"<reason>{_xml_escape(result['reason'])}</reason>"
                     f"<code>{_xml_escape(result['code'])}</code>"
                     f"<path>{steps}</path>")


# ── VPC Reachability Analyzer (native EC2 API: Network Insights paths + analyses) ──
def _nip_xml(p: dict) -> str:
    return ("<item>"
            f"<networkInsightsPathId>{p['id']}</networkInsightsPathId>"
            f"<networkInsightsPathArn>arn:aws:ec2:us-east-1:{OWNER_ID}:network-insights-path/{p['id']}</networkInsightsPathArn>"
            f"<createdDate>{p['created']}</createdDate><source>{_xml_escape(p['source'])}</source>"
            f"<destination>{_xml_escape(p.get('destination', ''))}</destination>"
            + (f"<sourceIp>{_xml_escape(p['source_ip'])}</sourceIp>" if p.get("source_ip") else "")
            + (f"<destinationIp>{_xml_escape(p['destination_ip'])}</destinationIp>" if p.get("destination_ip") else "")
            + f"<protocol>{_xml_escape(p['protocol'])}</protocol>"
            + (f"<destinationPort>{p['destination_port']}</destinationPort>" if p.get("destination_port") is not None else "")
            + f"{_tags_xml(p.get('tags', {}))}</item>")


def _create_network_insights_path(store, params):
    m = _model(store)
    src, dst = str(params.get("Source", "")), str(params.get("Destination", ""))
    if not src:
        raise VpcError("MissingParameter", "The request must contain the parameter Source")
    if not dst and not params.get("DestinationIp"):
        raise VpcError("MissingParameter", "The request must contain Destination or DestinationIp")
    pid = _rid("nip", 17)
    m.setdefault("insights_paths", {})[pid] = {
        "id": pid, "created": _now(), "source": src, "destination": dst,
        "source_ip": str(params.get("SourceIp") or ""), "destination_ip": str(params.get("DestinationIp") or ""),
        "protocol": str(params.get("Protocol") or "tcp").lower(),
        "destination_port": int(params["DestinationPort"]) if params.get("DestinationPort") else None,
        "tags": _parse_tag_specifications(params).get("network-insights-path", {})}
    return _envelope("CreateNetworkInsightsPath",
                     f"<networkInsightsPath>{_nip_xml(m['insights_paths'][pid])[6:-7]}</networkInsightsPath>")


def _describe_network_insights_paths(store, params):
    m = _model(store)
    ids = [v for k, v in params.items() if k.startswith("NetworkInsightsPathId.")]
    rows = [p for p in m.get("insights_paths", {}).values() if not ids or p["id"] in ids]
    return _envelope("DescribeNetworkInsightsPaths", f"<networkInsightsPathSet>{''.join(_nip_xml(p) for p in rows)}</networkInsightsPathSet>")


def _delete_network_insights_path(store, params):
    m = _model(store)
    pid = str(params.get("NetworkInsightsPathId", ""))
    if pid not in m.get("insights_paths", {}):
        raise VpcError("InvalidNetworkInsightsPathId.NotFound", f"The network insights path '{pid}' does not exist")
    if any(a["path_id"] == pid for a in m.get("insights_analyses", {}).values()):
        raise VpcError("DependencyViolation", f"Network insights path {pid} has analyses; delete them first")
    m["insights_paths"].pop(pid)
    return _envelope("DeleteNetworkInsightsPath", f"<networkInsightsPathId>{pid}</networkInsightsPathId>")


def _insights_endpoint(m, rid: str, ip: str) -> dict:
    if rid.startswith("i-"):
        return {"instance_id": rid}
    if rid.startswith("eni-"):
        inst = next((i for i in m["instances"].values() if _netsim()[1].primary_eni(i["id"]) == rid), None)
        return {"instance_id": inst["id"]} if inst else {"eni_id": rid}
    if rid.startswith("igw-"):
        if rid not in m["igws"]:
            raise VpcError("InvalidInternetGatewayID.NotFound", f"The internetGateway ID '{rid}' does not exist")
        return {"ip": ip or "198.51.100.1"}                    # "the internet" behind this IGW
    return {"ip": ip or rid}


def _start_network_insights_analysis(store, params):
    m = _model(store)
    pid = str(params.get("NetworkInsightsPathId", ""))
    p = m.get("insights_paths", {}).get(pid)
    if p is None:
        raise VpcError("InvalidNetworkInsightsPathId.NotFound", f"The network insights path '{pid}' does not exist")
    src = _insights_endpoint(m, p["source"], p.get("source_ip", ""))
    dst = _insights_endpoint(m, p.get("destination") or "", p.get("destination_ip", ""))
    if p["source"].startswith("igw-"):                   # inbound: internet → resource
        src = {"ip": p.get("source_ip") or "198.51.100.1"}
        if dst.get("instance_id"):
            inst = _find_instance(m, dst["instance_id"])
            dst = {"ip": inst.get("public_ip") or inst.get("private_ip", "")}
    v = reach(store, src, dst, p.get("destination_port"), p["protocol"])
    aid = _rid("nia", 17)
    m.setdefault("insights_analyses", {})[aid] = {
        "id": aid, "path_id": pid, "start": _now(), "status": "succeeded", "found": v.reachable,
        "code": v.code, "reason": v.reason, "blocked_by": v.blocked_by,
        "hops": [h.__dict__ for h in v.hops], "tags": _parse_tag_specifications(params).get("network-insights-analysis", {})}
    return _envelope("StartNetworkInsightsAnalysis",
                     f"<networkInsightsAnalysis>{_nia_xml(m['insights_analyses'][aid])[6:-7]}</networkInsightsAnalysis>")


def _nia_xml(a: dict) -> str:
    comps = "".join(
        f"<item><sequenceNumber>{n}</sequenceNumber><component><id>{_xml_escape(h['id'])}</id>"
        f"<name>{_xml_escape(h['component'])}</name></component></item>"
        for n, h in enumerate((h for h in a["hops"] if h["decision"] != "deny"), 1))
    expl = ""
    if not a["found"]:
        expl = (f"<item><explanationCode>{_EXPLANATION_CODE.get(a['code'], a['code'])}</explanationCode>"
                f"<component><id>{_xml_escape(a.get('blocked_by') or '')}</id></component>"
                f"<direction>{'ingress' if 'INGRESS' in a['code'] else 'egress'}</direction>"
                f"<state>{_xml_escape(a['code'])}</state>"
                f"<explanation>{_xml_escape(_CODE_TEXT.get(a['code'], a['code']) + ' — ' + a['reason'])}</explanation></item>")
    return ("<item>"
            f"<networkInsightsAnalysisId>{a['id']}</networkInsightsAnalysisId>"
            f"<networkInsightsAnalysisArn>arn:aws:ec2:us-east-1:{OWNER_ID}:network-insights-analysis/{a['id']}</networkInsightsAnalysisArn>"
            f"<networkInsightsPathId>{a['path_id']}</networkInsightsPathId><startDate>{a['start']}</startDate>"
            f"<status>{a['status']}</status><networkPathFound>{str(a['found']).lower()}</networkPathFound>"
            f"<forwardPathComponentSet>{comps}</forwardPathComponentSet><explanationSet>{expl}</explanationSet>"
            f"{_tags_xml(a.get('tags', {}))}</item>")


def _describe_network_insights_analyses(store, params):
    m = _model(store)
    ids = [v for k, v in params.items() if k.startswith("NetworkInsightsAnalysisId.")]
    pid = params.get("NetworkInsightsPathId")
    rows = [a for a in m.get("insights_analyses", {}).values()
            if (not ids or a["id"] in ids) and (not pid or a["path_id"] == pid)]
    return _envelope("DescribeNetworkInsightsAnalyses",
                     f"<networkInsightsAnalysisSet>{''.join(_nia_xml(a) for a in rows)}</networkInsightsAnalysisSet>")


def _delete_network_insights_analysis(store, params):
    m = _model(store)
    aid = str(params.get("NetworkInsightsAnalysisId", ""))
    if aid not in m.get("insights_analyses", {}):
        raise VpcError("InvalidNetworkInsightsAnalysisId.NotFound", f"The network insights analysis '{aid}' does not exist")
    m["insights_analyses"].pop(aid)
    return _envelope("DeleteNetworkInsightsAnalysis", f"<networkInsightsAnalysisId>{aid}</networkInsightsAnalysisId>")


# ── VPC/subnet Flow Logs (config + lifecycle; see core/netsim/flowlogs.py for the
#    real per-flow record renderer the offline Docker enforcer feeds — not wired to this
#    EC2 API yet, so DescribeFlowLogs always answers with an empty record stream) ──
_FLOW_RESOURCE_PREFIXES = {"VPC": ("vpc-", "vpcs"), "Subnet": ("subnet-", "subnets"), "NetworkInterface": ("eni-", "enis")}


def _flow_log_xml(f: dict) -> str:
    return ("<item>"
            f"<flowLogId>{f['id']}</flowLogId><flowLogStatus>{f['status']}</flowLogStatus>"
            f"<creationTime>{f['created']}</creationTime><resourceId>{f['resource_id']}</resourceId>"
            f"<trafficType>{f['traffic_type']}</trafficType><logDestinationType>{f['log_destination_type']}</logDestinationType>"
            + (f"<logGroupName>{_xml_escape(f['log_group_name'])}</logGroupName>" if f.get("log_group_name") else "")
            + (f"<logDestination>{_xml_escape(f['log_destination'])}</logDestination>" if f.get("log_destination") else "")
            + f"<logFormat>{_xml_escape(f['log_format'])}</logFormat>"
            + f"<deliverLogsStatus>{f['deliver_logs_status']}</deliverLogsStatus>"
            + (f"<deliverLogsPermissionArn>{_xml_escape(f['deliver_logs_permission_arn'])}</deliverLogsPermissionArn>" if f.get("deliver_logs_permission_arn") else "")
            + f"<maxAggregationInterval>{f['max_aggregation_interval']}</maxAggregationInterval>"
            + f"{_tags_xml(f.get('tags', {}))}</item>")


def _create_flow_logs(store, params):
    m = _model(store)
    rtype = str(params.get("ResourceType", "VPC"))
    if rtype not in _FLOW_RESOURCE_PREFIXES:
        raise VpcError("InvalidParameterValue", f"ResourceType '{rtype}' is not supported")
    prefix, coll_name = _FLOW_RESOURCE_PREFIXES[rtype]
    rids = [v for k, v in sorted(params.items()) if k.startswith("ResourceId.") or k.startswith("ResourceIds.")]
    if not rids:
        raise VpcError("MissingParameter", "The request must contain the parameter ResourceId")
    coll = m[coll_name]
    ids, unsuccessful = [], []
    for rid in rids:
        if not str(rid).startswith(prefix) or rid not in coll:
            unsuccessful.append((rid, "InvalidParameterValue", f"{rtype} '{rid}' does not exist"))
            continue
        fid = _rid("fl", 17)
        m.setdefault("flow_logs", {})[fid] = {
            "id": fid, "resource_id": rid, "resource_type": rtype, "status": "ACTIVE",
            "traffic_type": str(params.get("TrafficType", "ALL")),
            "log_destination_type": str(params.get("LogDestinationType", "cloud-watch-logs")),
            "log_group_name": str(params.get("LogGroupName", "")), "log_destination": str(params.get("LogDestination", "")),
            "log_format": str(params.get("LogFormat") or "${version} ${account-id} ${interface-id} ${srcaddr} ${dstaddr} ${srcport} ${dstport} ${protocol} ${packets} ${bytes} ${start} ${end} ${action} ${log-status}"),
            "deliver_logs_status": "SUCCESS", "deliver_logs_permission_arn": str(params.get("DeliverLogsPermissionArn", "")),
            "max_aggregation_interval": int(params.get("MaxAggregationInterval", 600) or 600),
            "created": _now(), "tags": _parse_tag_specifications(params).get("vpc-flow-log", {})}
        ids.append(fid)
    body = "<flowLogIdSet>" + "".join(f"<item>{i}</item>" for i in ids) + "</flowLogIdSet>"
    body += "<unsuccessful>" + "".join(
        f"<item><resourceId>{_xml_escape(str(rid))}</resourceId><error><code>{code}</code><message>{_xml_escape(msg)}</message></error></item>"
        for rid, code, msg in unsuccessful) + "</unsuccessful>"
    return _envelope("CreateFlowLogs", body)


def _describe_flow_logs(store, params):
    m = _model(store)
    ids = [v for k, v in params.items() if k.startswith("FlowLogId.")]
    rows = [f for f in m.get("flow_logs", {}).values() if not ids or f["id"] in ids]
    return _envelope("DescribeFlowLogs", f"<flowLogSet>{''.join(_flow_log_xml(f) for f in rows)}</flowLogSet>")


def _delete_flow_logs(store, params):
    m = _model(store)
    ids = [v for k, v in params.items() if k.startswith("FlowLogId.")]
    unsuccessful = []
    for fid in ids:
        if fid in m.get("flow_logs", {}):
            m["flow_logs"].pop(fid)
        else:
            unsuccessful.append(fid)
    body = "<unsuccessful>" + "".join(
        f"<item><resourceId>{fid}</resourceId><error><code>InvalidFlowLogId.NotFound</code><message>FlowLog '{fid}' does not exist</message></error></item>"
        for fid in unsuccessful) + "</unsuccessful>"
    return _envelope("DeleteFlowLogs", body)


# ── PrivateLink: VPC endpoints + endpoint services ──────────────────────
# Gateway endpoints (S3/DynamoDB) are REAL: CreateVpcEndpoint adds a route (dest = the
# service's prefix list CIDRs, target = the vpce- id) to every specified route table, and
# core/netsim (see GATEWAY_ENDPOINT in model.py/evaluate.py/enforce.py) treats that route as
# a live hop — the Reachability Analyzer and the offline packet enforcer both honor it.
# Interface endpoints get a real ENI + a resolvable private DNS name but no L7 proxying to a
# real target service (there is no second account/service running behind them) — "limited".
_GATEWAY_ENDPOINT_SERVICES = {
    "com.amazonaws.us-east-1.s3": {"pl": "pl-63a5400a", "cidrs": ["52.216.0.0/15", "3.5.0.0/19"]},
    "com.amazonaws.us-east-1.dynamodb": {"pl": "pl-02cd2c6b", "cidrs": ["3.218.182.0/24", "3.218.180.0/23"]},
}


def _vpce_xml(ep: dict) -> str:
    assocs = "".join(f"<item>{_xml_escape(rid)}</item>" for rid in ep.get("route_table_ids", []))
    subnets = "".join(f"<item>{_xml_escape(sid)}</item>" for sid in ep.get("subnet_ids", []))
    enis = "".join(f"<item>{_xml_escape(eid)}</item>" for eid in ep.get("eni_ids", []))
    dns = "".join(f"<item><dnsName>{_xml_escape(n)}</dnsName><hostedZoneId>Z1HUB23</hostedZoneId></item>" for n in ep.get("dns_names", []))
    return ("<item>"
            f"<vpcEndpointId>{_xml_escape(ep['id'])}</vpcEndpointId><vpcEndpointType>{_xml_escape(ep['type'])}</vpcEndpointType>"
            f"<vpcId>{_xml_escape(ep['vpc_id'])}</vpcId><serviceName>{_xml_escape(ep['service_name'])}</serviceName>"
            f"<state>{_xml_escape(ep['state'])}</state><privateDnsEnabled>{str(ep.get('private_dns_enabled', False)).lower()}</privateDnsEnabled>"
            f"<routeTableIdSet>{assocs}</routeTableIdSet><subnetIdSet>{subnets}</subnetIdSet>"
            f"<networkInterfaceIdSet>{enis}</networkInterfaceIdSet><dnsEntrySet>{dns}</dnsEntrySet>"
            f"<creationTimestamp>{_xml_escape(ep['created'])}</creationTimestamp>"
            f"<ownerId>{OWNER_ID}</ownerId>{_tags_xml(ep.get('tags', {}))}"
            "</item>")


def _create_vpc_endpoint(store, params):
    m = _model(store)
    vpc_id = str(params.get("VpcId", ""))
    if vpc_id not in m["vpcs"]:
        raise VpcError("InvalidVpcID.NotFound", f"VPC {vpc_id} not found.")
    service_name = str(params.get("ServiceName", ""))
    ep_type = str(params.get("VpcEndpointType") or "Gateway")
    ep_id = _rid("vpce")
    ep = {"id": ep_id, "vpc_id": vpc_id, "service_name": service_name, "type": ep_type, "state": "available",
          "created": _now(), "private_dns_enabled": str(params.get("PrivateDnsEnabled", "true")).lower() != "false",
          "tags": _parse_tag_specifications(params).get("vpc-endpoint", {}), "route_table_ids": [], "subnet_ids": [],
          "eni_ids": [], "dns_names": [], "policy_document": str(params.get("PolicyDocument") or "")}
    if ep_type == "Gateway":
        rt_ids = [v for k, v in sorted(params.items()) if k.startswith("RouteTableId.")]
        if not rt_ids:
            raise VpcError("MissingParameter", "A gateway endpoint needs at least one route table.")
        for rtid in rt_ids:
            if rtid not in m["route_tables"] or m["route_tables"][rtid]["vpc_id"] != vpc_id:
                raise VpcError("InvalidRouteTableID.NotFound", f"Route table {rtid} not found in {vpc_id}.")
        svc = _GATEWAY_ENDPOINT_SERVICES.get(service_name)
        cidrs = svc["cidrs"] if svc else ["0.0.0.0/32"]       # unknown service: harmless no-op CIDR
        ep["prefix_list_id"] = svc["pl"] if svc else _rid("pl")
        ep["route_table_ids"] = rt_ids
        for rtid in rt_ids:
            rt = m["route_tables"][rtid]
            for cidr in cidrs:
                if not any(r["dest"] == cidr for r in rt["routes"]):
                    rt["routes"].append({"dest": cidr, "target": ep_id})
    else:   # Interface (and GatewayLoadBalancer, modeled the same minimal way)
        sn_ids = [v for k, v in sorted(params.items()) if k.startswith("SubnetId.")]
        for sid in sn_ids:
            if sid not in m["subnets"] or m["subnets"][sid]["vpc_id"] != vpc_id:
                raise VpcError("InvalidSubnetID.NotFound", f"Subnet {sid} not found in {vpc_id}.")
            eni_id = _rid("eni")
            m["enis"][eni_id] = {"id": eni_id, "subnet_id": sid, "vpc_id": vpc_id,
                                 "private_ip": _allocate_private_ip(m, sid, ""), "sg_ids": [], "description": f"VPC Endpoint {ep_id}",
                                 "attachment": {}, "tags": {}}
            ep["eni_ids"].append(eni_id)
        ep["subnet_ids"] = sn_ids
        short = service_name.rsplit(".", 1)[-1]
        ep["dns_names"] = [f"{short}.{m['vpcs'][vpc_id].get('region', 'us-east-1')}.vpce.amazonaws.com"] if ep["private_dns_enabled"] else []
        svc_id = next((s["id"] for s in m["vpc_endpoint_services"].values() if s["service_name"] == service_name), None)
        if svc_id:
            conn_id = _rid("vpce-conn", 10)
            accept = not m["vpc_endpoint_services"][svc_id].get("acceptance_required", True)
            m["vpc_endpoint_connections"][conn_id] = {"id": conn_id, "service_id": svc_id, "endpoint_id": ep_id,
                                                      "state": "available" if accept else "pendingAcceptance"}
            ep["state"] = "available" if accept else "pendingAcceptance"
    m["vpc_endpoints"][ep_id] = ep
    return _envelope("CreateVpcEndpoint", f"<vpcEndpoint>{_vpce_xml(ep)[len('<item>'):-len('</item>')]}</vpcEndpoint>")


def _describe_vpc_endpoints(store, params):
    m = _model(store)
    ids = [v for k, v in params.items() if k.startswith("VpcEndpointId.")]
    rows = list(m["vpc_endpoints"].values())
    if ids:
        _require_ids(ids, rows, "InvalidVpcEndpointId.NotFound", "vpc endpoint")
        rows = [e for e in rows if e["id"] in ids]
    return _envelope("DescribeVpcEndpoints", f"<vpcEndpointSet>{''.join(_vpce_xml(e) for e in rows)}</vpcEndpointSet>")


def _delete_vpc_endpoints(store, params):
    m = _model(store)
    ids = [v for k, v in params.items() if k.startswith("VpcEndpointId.")]
    unsuccessful = []
    for eid in ids:
        ep = m["vpc_endpoints"].get(eid)
        if ep is None:
            unsuccessful.append((eid, "InvalidVpcEndpointId.NotFound", f"The VpcEndpoint ID '{eid}' does not exist"))
            continue
        for rtid in ep.get("route_table_ids", []):
            rt = m["route_tables"].get(rtid)
            if rt:
                rt["routes"] = [r for r in rt["routes"] if r.get("target") != eid]
        for eni_id in ep.get("eni_ids", []):
            m["enis"].pop(eni_id, None)
        for cid in [k for k, c in m["vpc_endpoint_connections"].items() if c["endpoint_id"] == eid]:
            m["vpc_endpoint_connections"].pop(cid)
        m["vpc_endpoints"].pop(eid)
    body = "<unsuccessful>" + "".join(
        f"<item><resourceId>{_xml_escape(rid)}</resourceId><error><code>{code}</code><message>{_xml_escape(msg)}</message></error></item>"
        for rid, code, msg in unsuccessful) + "</unsuccessful>"
    return _envelope("DeleteVpcEndpoints", body)


def _vpces_xml(svc: dict) -> str:
    princ = "".join(f"<item>{_xml_escape(p)}</item>" for p in svc.get("allowed_principals", []))
    return ("<item>"
            f"<serviceId>{_xml_escape(svc['id'])}</serviceId><serviceName>{_xml_escape(svc['service_name'])}</serviceName>"
            f"<serviceState>{_xml_escape(svc['state'])}</serviceState>"
            f"<acceptanceRequired>{str(svc.get('acceptance_required', True)).lower()}</acceptanceRequired>"
            f"<managesVpcEndpoints>false</managesVpcEndpoints>"
            f"<baseEndpointDnsNameSet><item>{_xml_escape(svc['service_name'])}</item></baseEndpointDnsNameSet>"
            f"<allowedPrincipalSet>{princ}</allowedPrincipalSet>"
            f"{_tags_xml(svc.get('tags', {}))}"
            "</item>")


def _create_vpc_endpoint_service_configuration(store, params):
    m = _model(store)
    nlb_arns = [v for k, v in sorted(params.items()) if k.startswith("NetworkLoadBalancerArn.") or k.startswith("GatewayLoadBalancerArn.")]
    if not nlb_arns:
        raise VpcError("MissingParameter", "An endpoint service needs at least one load balancer ARN.")
    svc_id = _rid("vpce-svc", 10)
    service_name = f"com.amazonaws.vpce.us-east-1.{svc_id}"
    svc = {"id": svc_id, "service_name": service_name, "state": "Available",
          "acceptance_required": str(params.get("AcceptanceRequired", "true")).lower() != "false",
          "load_balancer_arns": nlb_arns, "allowed_principals": [],
          "tags": _parse_tag_specifications(params).get("vpc-endpoint-service", {})}
    m["vpc_endpoint_services"][svc_id] = svc
    return _envelope("CreateVpcEndpointServiceConfiguration", f"<serviceConfiguration>{_vpces_xml(svc)[len('<item>'):-len('</item>')]}</serviceConfiguration>")


def _describe_vpc_endpoint_service_configurations(store, params):
    m = _model(store)
    ids = [v for k, v in params.items() if k.startswith("ServiceId.")]
    rows = list(m["vpc_endpoint_services"].values())
    if ids:
        rows = [s for s in rows if s["id"] in ids]
    return _envelope("DescribeVpcEndpointServiceConfigurations", f"<serviceConfigurationSet>{''.join(_vpces_xml(s) for s in rows)}</serviceConfigurationSet>")


def _delete_vpc_endpoint_service_configurations(store, params):
    m = _model(store)
    ids = [v for k, v in params.items() if k.startswith("ServiceId.")]
    unsuccessful = []
    for sid in ids:
        if sid in m["vpc_endpoint_services"]:
            m["vpc_endpoint_services"].pop(sid)
            for cid in [k for k, c in m["vpc_endpoint_connections"].items() if c["service_id"] == sid]:
                m["vpc_endpoint_connections"].pop(cid)
        else:
            unsuccessful.append(sid)
    body = "<unsuccessful>" + "".join(
        f"<item><resourceId>{_xml_escape(sid)}</resourceId><error><code>InvalidVpcEndpointServiceId.NotFound</code>"
        f"<message>The VpcEndpointService Id '{_xml_escape(sid)}' does not exist</message></error></item>" for sid in unsuccessful) + "</unsuccessful>"
    return _envelope("DeleteVpcEndpointServiceConfigurations", body)


def _modify_vpc_endpoint_service_permissions(store, params):
    m = _model(store)
    svc_id = str(params.get("ServiceId", ""))
    svc = m["vpc_endpoint_services"].get(svc_id)
    if svc is None:
        raise VpcError("InvalidVpcEndpointServiceId.NotFound", f"The VpcEndpointService Id '{svc_id}' does not exist")
    add = [v for k, v in params.items() if k.startswith("AddAllowedPrincipals.")]
    remove = [v for k, v in params.items() if k.startswith("RemoveAllowedPrincipals.")]
    for p in add:
        if p not in svc["allowed_principals"]:
            svc["allowed_principals"].append(p)
    svc["allowed_principals"] = [p for p in svc["allowed_principals"] if p not in remove]
    return _envelope("ModifyVpcEndpointServicePermissions", "<return>true</return>")


def _vpce_conn_xml(c: dict, m: dict) -> str:
    svc = m["vpc_endpoint_services"].get(c["service_id"], {})
    return ("<item>"
            f"<serviceId>{_xml_escape(c['service_id'])}</serviceId><vpcEndpointId>{_xml_escape(c['endpoint_id'])}</vpcEndpointId>"
            f"<vpcEndpointState>{_xml_escape(c['state'])}</vpcEndpointState>"
            f"<serviceName>{_xml_escape(svc.get('service_name', ''))}</serviceName>"
            "</item>")


def _describe_vpc_endpoint_connections(store, params):
    m = _model(store)
    return _envelope("DescribeVpcEndpointConnections",
                     f"<connectionSet>{''.join(_vpce_conn_xml(c, m) for c in m['vpc_endpoint_connections'].values())}</connectionSet>")


def _accept_vpc_endpoint_connections(store, params):
    m = _model(store)
    svc_id = str(params.get("ServiceId", ""))
    ep_ids = [v for k, v in params.items() if k.startswith("VpcEndpointId.")]
    unsuccessful = []
    for eid in ep_ids:
        conn = next((c for c in m["vpc_endpoint_connections"].values() if c["service_id"] == svc_id and c["endpoint_id"] == eid), None)
        if conn is None:
            unsuccessful.append(eid)
            continue
        conn["state"] = "available"
        if eid in m["vpc_endpoints"]:
            m["vpc_endpoints"][eid]["state"] = "available"
    body = "<unsuccessful>" + "".join(f"<item><resourceId>{_xml_escape(eid)}</resourceId></item>" for eid in unsuccessful) + "</unsuccessful>"
    return _envelope("AcceptVpcEndpointConnections", body)


def _reject_vpc_endpoint_connections(store, params):
    m = _model(store)
    svc_id = str(params.get("ServiceId", ""))
    ep_ids = [v for k, v in params.items() if k.startswith("VpcEndpointId.")]
    for eid in ep_ids:
        conn = next((c for c in m["vpc_endpoint_connections"].values() if c["service_id"] == svc_id and c["endpoint_id"] == eid), None)
        if conn is not None:
            conn["state"] = "rejected"
            m["vpc_endpoints"].pop(eid, None)
    return _envelope("RejectVpcEndpointConnections", "<unsuccessful></unsuccessful>")


# ── Network Access Analyzer ──────────────────────────────────────────────
# A real, bounded analyzer: a scope's match paths name source/destination resource ids (or
# leave either side empty = "every ENI" / "the internet"); StartNetworkInsightsAccessScopeAnalysis
# runs the SAME netsim evaluator as Reachability Analyzer over the resolved pairs, protocol=tcp
# port=None ("is there an UNRESTRICTED path" — the question real Network Access Analyzer answers
# for its built-in "internet-accessible resources" scope). Simplified vs. real AWS: match paths
# are resource-id lists, not the full path-statement language (resource-type/port-range filters).
def _parse_match_paths(params: dict) -> list:
    paths = []
    idxs = sorted({k.split(".")[1] for k in params if k.startswith("MatchPaths.") and len(k.split(".")) >= 3}, key=int)
    for i in idxs:
        src = [v for k, v in params.items() if k.startswith(f"MatchPaths.{i}.Source.ResourceStatement.Resources.")]
        dst = [v for k, v in params.items() if k.startswith(f"MatchPaths.{i}.Destination.ResourceStatement.Resources.")]
        paths.append({"source": src, "destination": dst})
    if not paths:
        paths = [{"source": [], "destination": []}]   # default: every ENI → the internet, unrestricted
    return paths


def _nias_xml(s: dict) -> str:
    return ("<item>"
            f"<networkInsightsAccessScopeId>{s['id']}</networkInsightsAccessScopeId>"
            f"<networkInsightsAccessScopeArn>arn:aws:ec2:us-east-1:{OWNER_ID}:network-insights-access-scope/{s['id']}</networkInsightsAccessScopeArn>"
            f"<createdDate>{s['created']}</createdDate>{_tags_xml(s.get('tags', {}))}</item>")


def _create_network_insights_access_scope(store, params):
    m = _model(store)
    sid = _rid("nis", 17)
    m["access_scopes"][sid] = {"id": sid, "created": _now(), "match_paths": _parse_match_paths(params),
                               "tags": _parse_tag_specifications(params).get("network-insights-access-scope", {})}
    s = m["access_scopes"][sid]
    return _envelope("CreateNetworkInsightsAccessScope",
                     f"<networkInsightsAccessScope>{_nias_xml(s)[6:-7]}</networkInsightsAccessScope>"
                     f"<networkInsightsAccessScopeContent><networkInsightsAccessScopeId>{sid}</networkInsightsAccessScopeId></networkInsightsAccessScopeContent>")


def _describe_network_insights_access_scopes(store, params):
    m = _model(store)
    ids = [v for k, v in params.items() if k.startswith("NetworkInsightsAccessScopeId.")]
    rows = [s for s in m["access_scopes"].values() if not ids or s["id"] in ids]
    return _envelope("DescribeNetworkInsightsAccessScopes", f"<networkInsightsAccessScopeSet>{''.join(_nias_xml(s) for s in rows)}</networkInsightsAccessScopeSet>")


def _delete_network_insights_access_scope(store, params):
    m = _model(store)
    sid = str(params.get("NetworkInsightsAccessScopeId", ""))
    if sid not in m["access_scopes"]:
        raise VpcError("InvalidParameterValue", f"The network insights access scope '{sid}' does not exist")
    m["access_scopes"].pop(sid)
    for aid in [k for k, a in m["access_scope_analyses"].items() if a["scope_id"] == sid]:
        m["access_scope_analyses"].pop(aid)
    return _envelope("DeleteNetworkInsightsAccessScope", f"<networkInsightsAccessScopeId>{sid}</networkInsightsAccessScopeId>")


def _all_enis(m: dict) -> list:
    """Every live interface id in the account — instances' primary ENIs + standalone ENIs."""
    ids = [_netsim()[1].primary_eni(i["id"]) for i in m["instances"].values() if i.get("state") in ("running", "pending")]
    ids += [e for e in m["enis"] if e not in ids]
    return ids


def _nia_analysis_xml(a: dict) -> str:
    return ("<item>"
            f"<networkInsightsAccessScopeAnalysisId>{a['id']}</networkInsightsAccessScopeAnalysisId>"
            f"<networkInsightsAccessScopeId>{a['scope_id']}</networkInsightsAccessScopeId>"
            f"<status>{a['status']}</status><startDate>{a['start']}</startDate><endDate>{a['start']}</endDate>"
            f"<findingsFound>{'true' if a['findings'] else 'false'}</findingsFound>{_tags_xml(a.get('tags', {}))}</item>")


def _start_network_insights_access_scope_analysis(store, params):
    m = _model(store)
    sid = str(params.get("NetworkInsightsAccessScopeId", ""))
    scope = m["access_scopes"].get(sid)
    if scope is None:
        raise VpcError("InvalidParameterValue", f"The network insights access scope '{sid}' does not exist")
    findings = []
    for path in scope["match_paths"]:
        sources = path["source"] or _all_enis(m)
        dests = path["destination"] or ["__internet__"]
        for src in sources[:100]:
            for dst in dests[:100]:
                try:
                    src_ep = _insights_endpoint(m, src, "")
                    dst_ep = {"ip": "198.51.100.1"} if dst == "__internet__" else _insights_endpoint(m, dst, "")
                except VpcError:
                    continue
                v = reach(store, src_ep, dst_ep, None, "tcp")
                if v.reachable:
                    findings.append({"id": _rid("nisf", 10), "source": src, "destination": dst,
                                     "hops": [h.__dict__ for h in v.hops]})
    aid = _rid("nisa", 17)
    m["access_scope_analyses"][aid] = {"id": aid, "scope_id": sid, "start": _now(), "status": "succeeded",
                                       "findings": findings, "tags": _parse_tag_specifications(params).get("network-insights-access-scope-analysis", {})}
    return _envelope("StartNetworkInsightsAccessScopeAnalysis",
                     f"<networkInsightsAccessScopeAnalysis>{_nia_analysis_xml(m['access_scope_analyses'][aid])[6:-7]}</networkInsightsAccessScopeAnalysis>")


def _describe_network_insights_access_scope_analyses(store, params):
    m = _model(store)
    ids = [v for k, v in params.items() if k.startswith("NetworkInsightsAccessScopeAnalysisId.")]
    sid = params.get("NetworkInsightsAccessScopeId")
    rows = [a for a in m["access_scope_analyses"].values() if (not ids or a["id"] in ids) and (not sid or a["scope_id"] == sid)]
    return _envelope("DescribeNetworkInsightsAccessScopeAnalyses",
                     f"<networkInsightsAccessScopeAnalysisSet>{''.join(_nia_analysis_xml(a) for a in rows)}</networkInsightsAccessScopeAnalysisSet>")


def _describe_network_insights_access_scope_analysis_findings(store, params):
    m = _model(store)
    aid = str(params.get("NetworkInsightsAccessScopeAnalysisId", ""))
    a = m["access_scope_analyses"].get(aid)
    if a is None:
        raise VpcError("InvalidParameterValue", f"The network insights access scope analysis '{aid}' does not exist")
    items = "".join(
        "<item>"
        f"<networkInsightsAccessScopeAnalysisId>{aid}</networkInsightsAccessScopeAnalysisId><findingId>{f['id']}</findingId>"
        "<findingComponentSet>"
        + "".join(f"<item><component><id>{_xml_escape(h['id'])}</id></component></item>" for h in f["hops"] if h["decision"] != "deny")
        + "</findingComponentSet></item>" for f in a["findings"])
    return _envelope("DescribeNetworkInsightsAccessScopeAnalysisFindings",
                     f"<analysisStatus>{a['status']}</analysisStatus><analysisFindingSet>{items}</analysisFindingSet>")


# ── AWS Verified Access ───────────────────────────────────────────────────
# Instances/trust-providers/groups/endpoints are real objects with a real policy EVALUATOR
# (VerifyAccessEndpointPolicy mirrors the actual AWS console's "Test policy" tool: it runs the
# Cedar-style policy text against user-supplied context attributes and returns allow/deny with
# the matched statement). What is NOT simulated: federating to a real external IdP or device-trust
# provider (Okta / Azure AD / IAM Identity Center / Jamf / CrowdStrike) — that needs a real third
# party, so trust providers here store their declared type but issue no real identity.
def _va_xml(tag: str, obj: dict, extra: str = "") -> str:
    return f"<item><{tag}>{_xml_escape(obj['id'])}</{tag}><creationTime>{_xml_escape(obj['created'])}</creationTime>{extra}{_tags_xml(obj.get('tags', {}))}</item>"


def _create_verified_access_instance(store, params):
    m = _model(store)
    vai_id = _rid("vai", 17)
    inst = {"id": vai_id, "created": _now(), "description": str(params.get("Description", "")),
           "trust_provider_ids": [], "tags": _parse_tag_specifications(params).get("verified-access-instance", {})}
    m["va_instances"][vai_id] = inst
    extra = f"<description>{_xml_escape(inst['description'])}</description><verifiedAccessTrustProviders/>"
    return _envelope("CreateVerifiedAccessInstance", f"<verifiedAccessInstance>{_va_xml('verifiedAccessInstanceId', inst, extra)[6:-7]}</verifiedAccessInstance>")


def _describe_verified_access_instances(store, params):
    m = _model(store)
    ids = [v for k, v in params.items() if k.startswith("VerifiedAccessInstanceId.")]
    rows = [i for i in m["va_instances"].values() if not ids or i["id"] in ids]
    items = "".join(_va_xml("verifiedAccessInstanceId", i,
                            f"<description>{_xml_escape(i['description'])}</description>"
                            f"<verifiedAccessTrustProviders>{''.join(f'<item><trustProviderId>{t}</trustProviderId></item>' for t in i['trust_provider_ids'])}</verifiedAccessTrustProviders>")
                    for i in rows)
    return _envelope("DescribeVerifiedAccessInstances", f"<verifiedAccessInstanceSet>{items}</verifiedAccessInstanceSet>")


def _delete_verified_access_instance(store, params):
    m = _model(store)
    vai_id = str(params.get("VerifiedAccessInstanceId", ""))
    if vai_id not in m["va_instances"]:
        raise VpcError("InvalidParameterValue", f"The Verified Access instance '{vai_id}' does not exist")
    if any(e["instance_id"] == vai_id for e in m["va_endpoints"].values()):
        raise VpcError("DependencyViolation", f"Verified Access instance '{vai_id}' has dependent endpoints")
    m["va_instances"].pop(vai_id)
    return _envelope("DeleteVerifiedAccessInstance", f"<verifiedAccessInstance><verifiedAccessInstanceId>{vai_id}</verifiedAccessInstanceId></verifiedAccessInstance>")


_VA_TRUST_TYPES = {"user", "device"}   # real AWS: user (IdP/OIDC/IAM Identity Center) | device (CrowdStrike/Jamf/custom)


def _create_verified_access_trust_provider(store, params):
    m = _model(store)
    ttype = str(params.get("TrustProviderType") or "user")
    if ttype not in _VA_TRUST_TYPES:
        raise VpcError("InvalidParameterValue", f"TrustProviderType must be one of {_VA_TRUST_TYPES}")
    tp_id = _rid("vatp", 17)
    tp = {"id": tp_id, "created": _now(), "trust_provider_type": ttype,
         "user_trust_provider_type": str(params.get("UserTrustProviderType", "")),
         "device_trust_provider_type": str(params.get("DeviceTrustProviderType", "")),
         "policy_reference_name": str(params.get("PolicyReferenceName", "")),
         "description": str(params.get("Description", "")), "tags": _parse_tag_specifications(params).get("verified-access-trust-provider", {})}
    m["va_trust_providers"][tp_id] = tp
    extra = (f"<trustProviderType>{ttype}</trustProviderType><description>{_xml_escape(tp['description'])}</description>"
            f"<policyReferenceName>{_xml_escape(tp['policy_reference_name'])}</policyReferenceName>")
    return _envelope("CreateVerifiedAccessTrustProvider", f"<verifiedAccessTrustProvider>{_va_xml('verifiedAccessTrustProviderId', tp, extra)[6:-7]}</verifiedAccessTrustProvider>")


def _describe_verified_access_trust_providers(store, params):
    m = _model(store)
    ids = [v for k, v in params.items() if k.startswith("VerifiedAccessTrustProviderId.")]
    rows = [t for t in m["va_trust_providers"].values() if not ids or t["id"] in ids]
    items = "".join(_va_xml("verifiedAccessTrustProviderId", t,
                            f"<trustProviderType>{t['trust_provider_type']}</trustProviderType>"
                            f"<description>{_xml_escape(t['description'])}</description>") for t in rows)
    return _envelope("DescribeVerifiedAccessTrustProviders", f"<verifiedAccessTrustProviderSet>{items}</verifiedAccessTrustProviderSet>")


def _delete_verified_access_trust_provider(store, params):
    m = _model(store)
    tp_id = str(params.get("VerifiedAccessTrustProviderId", ""))
    if tp_id not in m["va_trust_providers"]:
        raise VpcError("InvalidParameterValue", f"The Verified Access trust provider '{tp_id}' does not exist")
    if any(tp_id in i["trust_provider_ids"] for i in m["va_instances"].values()):
        raise VpcError("DependencyViolation", f"Trust provider '{tp_id}' is attached to an instance")
    m["va_trust_providers"].pop(tp_id)
    return _envelope("DeleteVerifiedAccessTrustProvider", f"<verifiedAccessTrustProvider><verifiedAccessTrustProviderId>{tp_id}</verifiedAccessTrustProviderId></verifiedAccessTrustProvider>")


def _attach_verified_access_trust_provider(store, params):
    m = _model(store)
    vai_id = str(params.get("VerifiedAccessInstanceId", ""))
    tp_id = str(params.get("VerifiedAccessTrustProviderId", ""))
    inst = m["va_instances"].get(vai_id)
    if inst is None or tp_id not in m["va_trust_providers"]:
        raise VpcError("InvalidParameterValue", "Verified Access instance or trust provider not found.")
    if tp_id not in inst["trust_provider_ids"]:
        inst["trust_provider_ids"].append(tp_id)
    return _envelope("AttachVerifiedAccessTrustProvider", "<return>true</return>")


def _detach_verified_access_trust_provider(store, params):
    m = _model(store)
    vai_id = str(params.get("VerifiedAccessInstanceId", ""))
    tp_id = str(params.get("VerifiedAccessTrustProviderId", ""))
    inst = m["va_instances"].get(vai_id)
    if inst is None:
        raise VpcError("InvalidParameterValue", "Verified Access instance not found.")
    inst["trust_provider_ids"] = [t for t in inst["trust_provider_ids"] if t != tp_id]
    return _envelope("DetachVerifiedAccessTrustProvider", "<return>true</return>")


def _create_verified_access_group(store, params):
    m = _model(store)
    vai_id = str(params.get("VerifiedAccessInstanceId", ""))
    if vai_id not in m["va_instances"]:
        raise VpcError("InvalidParameterValue", f"The Verified Access instance '{vai_id}' does not exist")
    g_id = _rid("vagr", 17)
    g = {"id": g_id, "created": _now(), "instance_id": vai_id, "description": str(params.get("Description", "")),
        "policy_document": str(params.get("PolicyDocument") or ""), "tags": _parse_tag_specifications(params).get("verified-access-group", {})}
    m["va_groups"][g_id] = g
    extra = f"<verifiedAccessInstanceId>{vai_id}</verifiedAccessInstanceId><description>{_xml_escape(g['description'])}</description>"
    return _envelope("CreateVerifiedAccessGroup", f"<verifiedAccessGroup>{_va_xml('verifiedAccessGroupId', g, extra)[6:-7]}</verifiedAccessGroup>")


def _describe_verified_access_groups(store, params):
    m = _model(store)
    ids = [v for k, v in params.items() if k.startswith("VerifiedAccessGroupId.")]
    rows = [g for g in m["va_groups"].values() if not ids or g["id"] in ids]
    items = "".join(_va_xml("verifiedAccessGroupId", g,
                           f"<verifiedAccessInstanceId>{g['instance_id']}</verifiedAccessInstanceId>"
                           f"<description>{_xml_escape(g['description'])}</description>") for g in rows)
    return _envelope("DescribeVerifiedAccessGroups", f"<verifiedAccessGroupSet>{items}</verifiedAccessGroupSet>")


def _delete_verified_access_group(store, params):
    m = _model(store)
    g_id = str(params.get("VerifiedAccessGroupId", ""))
    if g_id not in m["va_groups"]:
        raise VpcError("InvalidParameterValue", f"The Verified Access group '{g_id}' does not exist")
    if any(e["group_id"] == g_id for e in m["va_endpoints"].values()):
        raise VpcError("DependencyViolation", f"Verified Access group '{g_id}' has dependent endpoints")
    m["va_groups"].pop(g_id)
    return _envelope("DeleteVerifiedAccessGroup", f"<verifiedAccessGroup><verifiedAccessGroupId>{g_id}</verifiedAccessGroupId></verifiedAccessGroup>")


def _create_verified_access_endpoint(store, params):
    m = _model(store)
    g_id = str(params.get("VerifiedAccessGroupId", ""))
    g = m["va_groups"].get(g_id)
    if g is None:
        raise VpcError("InvalidParameterValue", f"The Verified Access group '{g_id}' does not exist")
    e_id = _rid("vae", 17)
    domain = str(params.get("ApplicationDomain") or f"{e_id}.verified-access.aws")
    e = {"id": e_id, "created": _now(), "group_id": g_id, "instance_id": g["instance_id"],
        "endpoint_type": str(params.get("EndpointType") or "network-interface"),
        "application_domain": domain, "domain_certificate_arn": str(params.get("DomainCertificateArn", "")),
        "endpoint_domain": f"{e_id}.edge.verified-access.aws", "status": "active",
        "policy_document": str(params.get("PolicyDocument") or ""),
        "tags": _parse_tag_specifications(params).get("verified-access-endpoint", {})}
    m["va_endpoints"][e_id] = e
    extra = (f"<verifiedAccessGroupId>{g_id}</verifiedAccessGroupId><endpointType>{_xml_escape(e['endpoint_type'])}</endpointType>"
            f"<applicationDomain>{_xml_escape(domain)}</applicationDomain><endpointDomain>{_xml_escape(e['endpoint_domain'])}</endpointDomain>"
            f"<status><code>{e['status']}</code></status>")
    return _envelope("CreateVerifiedAccessEndpoint", f"<verifiedAccessEndpoint>{_va_xml('verifiedAccessEndpointId', e, extra)[6:-7]}</verifiedAccessEndpoint>")


def _describe_verified_access_endpoints(store, params):
    m = _model(store)
    ids = [v for k, v in params.items() if k.startswith("VerifiedAccessEndpointId.")]
    rows = [e for e in m["va_endpoints"].values() if not ids or e["id"] in ids]
    items = "".join(_va_xml("verifiedAccessEndpointId", e,
                           f"<verifiedAccessGroupId>{e['group_id']}</verifiedAccessGroupId><endpointType>{_xml_escape(e['endpoint_type'])}</endpointType>"
                           f"<applicationDomain>{_xml_escape(e['application_domain'])}</applicationDomain>"
                           f"<endpointDomain>{_xml_escape(e['endpoint_domain'])}</endpointDomain><status><code>{e['status']}</code></status>") for e in rows)
    return _envelope("DescribeVerifiedAccessEndpoints", f"<verifiedAccessEndpointSet>{items}</verifiedAccessEndpointSet>")


def _delete_verified_access_endpoint(store, params):
    m = _model(store)
    e_id = str(params.get("VerifiedAccessEndpointId", ""))
    if e_id not in m["va_endpoints"]:
        raise VpcError("InvalidParameterValue", f"The Verified Access endpoint '{e_id}' does not exist")
    m["va_endpoints"].pop(e_id)
    return _envelope("DeleteVerifiedAccessEndpoint", f"<verifiedAccessEndpoint><verifiedAccessEndpointId>{e_id}</verifiedAccessEndpointId></verifiedAccessEndpoint>")


def _eval_va_policy(policy_document: str, context: dict) -> tuple[bool, str]:
    """A bounded Cedar-ish evaluator for the simulator's own policy tester (mirrors the real
    AWS console's "Test policy" action): the policy is a newline-separated list of statements
    `permit(context.<path> <op> <value>)`; op in (==, !=, has). No policy / blank = permit all
    (matches real Verified Access default of allow when a group has no restricting policy)."""
    stmts = [s.strip() for s in (policy_document or "").splitlines() if s.strip() and not s.strip().startswith("//")]
    if not stmts:
        return True, "no policy statements — default permit"
    import re as _re
    for stmt in stmts:
        mt = _re.match(r"^(permit|forbid)\s*\(\s*context\.([\w.]+)\s*(==|!=|has)\s*\"?([^)\"]*)\"?\s*\)\s*;?$", stmt)
        if not mt:
            continue
        action, path, op, val = mt.groups()
        cur = context
        for part in path.split("."):
            cur = cur.get(part) if isinstance(cur, dict) else None
        matched = (op == "has" and cur is not None) or (op == "==" and str(cur) == val) or (op == "!=" and str(cur) != val)
        if matched:
            return action == "permit", stmt
    return False, "no statement matched — default deny"


def _verify_access_endpoint_policy(store, params):
    m = _model(store)
    e_id = str(params.get("VerifiedAccessEndpointId", ""))
    e = m["va_endpoints"].get(e_id)
    if e is None:
        raise VpcError("InvalidParameterValue", f"The Verified Access endpoint '{e_id}' does not exist")
    g = m["va_groups"].get(e["group_id"], {})
    ctx_json = str(params.get("Context") or "{}")
    import json as _json
    try:
        context = _json.loads(ctx_json)
    except ValueError:
        context = {}
    policy = e.get("policy_document") or g.get("policy_document") or ""
    allowed, matched = _eval_va_policy(policy, context)
    return _envelope("VerifyAccessEndpointPolicy",
                     f"<policyAllowed>{str(allowed).lower()}</policyAllowed><evaluatedStatementSet>"
                     f"<item><statement>{_xml_escape(matched)}</statement></item></evaluatedStatementSet>")


# ── VPC console settings: Block Public Access + Local Zones opt-in ──────────
# Block Public Access is REAL: once internet_gateway_block_mode is bidirectional/ingress, netsim's
# internet_egress() (see the BPA check added there) refuses IGW routes for any VPC not in the
# exclusion list — an actual behaviour change, not stored config. Encryption-by-default already
# has a real implementation above (GetEbsEncryptionByDefault/…). "Console experiments" are, as in
# real AWS, display-only toggles with no backend effect — stored for parity, nothing more.
def _get_vpc_block_public_access_options(store, params):
    m = _model(store)
    bpa = m["account"]["vpc_block_public_access"]
    return _envelope("GetVpcBlockPublicAccessOptions",
                     f"<vpcBlockPublicAccessOptions><internetGatewayBlockMode>{_xml_escape(bpa['internet_gateway_block_mode'])}</internetGatewayBlockMode>"
                     f"<state>{'enabled' if bpa['internet_gateway_block_mode'] != 'off' else 'disabled'}</state></vpcBlockPublicAccessOptions>")


_BPA_MODES = {"off", "block-bidirectional", "block-ingress"}


def _modify_vpc_block_public_access_options(store, params):
    m = _model(store)
    mode = str(params.get("InternetGatewayBlockMode") or "off")
    if mode not in _BPA_MODES:
        raise VpcError("InvalidParameterValue", f"InternetGatewayBlockMode must be one of {_BPA_MODES}")
    m["account"]["vpc_block_public_access"]["internet_gateway_block_mode"] = mode
    return _envelope(
        "ModifyVpcBlockPublicAccessOptions",
        f"<vpcBlockPublicAccessOptions><internetGatewayBlockMode>{_xml_escape(mode)}</internetGatewayBlockMode>"
        f"<state>{'enabled' if mode != 'off' else 'disabled'}</state></vpcBlockPublicAccessOptions>")


def _bpa_excl_xml(x: dict) -> str:
    return (f"<item><resourceArn>{_xml_escape(x['resource_arn'])}</resourceArn>"
            f"<internetGatewayExclusionMode>{_xml_escape(x['mode'])}</internetGatewayExclusionMode>"
            f"<state>create-complete</state>{_tags_xml(x.get('tags', {}))}</item>")


def _create_vpc_block_public_access_exclusion(store, params):
    m = _model(store)
    rid = str(params.get("SubnetId") or params.get("VpcId") or "")
    if rid not in m["subnets"] and rid not in m["vpcs"]:
        raise VpcError("InvalidParameterValue", "SubnetId or VpcId must name an existing resource.")
    mode = str(params.get("InternetGatewayExclusionMode") or "allow-bidirectional")
    excl_id = _rid("vpcbpa-exclusion", 10)
    m["account"]["vpc_block_public_access_exclusions"][excl_id] = {
        "id": excl_id, "resource_arn": rid, "mode": mode, "tags": _parse_tag_specifications(params).get("vpc-block-public-access-exclusion", {})}
    x = m["account"]["vpc_block_public_access_exclusions"][excl_id]
    return _envelope("CreateVpcBlockPublicAccessExclusion", f"<vpcBlockPublicAccessExclusion>{_bpa_excl_xml(x)[6:-7]}</vpcBlockPublicAccessExclusion>")


def _describe_vpc_block_public_access_exclusions(store, params):
    m = _model(store)
    rows = list(m["account"]["vpc_block_public_access_exclusions"].values())
    return _envelope("DescribeVpcBlockPublicAccessExclusions", f"<vpcBlockPublicAccessExclusionSet>{''.join(_bpa_excl_xml(x) for x in rows)}</vpcBlockPublicAccessExclusionSet>")


def _delete_vpc_block_public_access_exclusion(store, params):
    m = _model(store)
    excl_id = str(params.get("ExclusionId", ""))
    x = m["account"]["vpc_block_public_access_exclusions"].pop(excl_id, None)
    if x is None:
        raise VpcError("InvalidParameterValue", f"The exclusion '{excl_id}' does not exist")
    return _envelope("DeleteVpcBlockPublicAccessExclusion", f"<vpcBlockPublicAccessExclusion>{_bpa_excl_xml(x)[6:-7]}</vpcBlockPublicAccessExclusion>")


OWNER_ID = "123456789012"
_AZS = ["us-east-1a", "us-east-1b", "us-east-1c"]
_STATE_CODE = {"pending": 0, "running": 16, "shutting-down": 32, "terminated": 48, "stopping": 64, "stopped": 80}

_INSTANCE_TYPES = {
    "c6i.large": dict(vcpu=2, mem=4.0, arch=["x86_64"], family="c6i", net="Up to 12.5 Gigabit", free_tier=False, hypervisor="nitro"),
    "t2.nano": dict(vcpu=1, mem=0.5, arch=["i386", "x86_64"], family="t2", net="Low", free_tier=False, hypervisor="xen", current_gen=False),
    "t2.medium": dict(vcpu=2, mem=4.0, arch=["x86_64"], family="t2", net="Low to Moderate", free_tier=False, hypervisor="xen", current_gen=False),
    "t3.nano": dict(vcpu=2, mem=0.5, arch=["x86_64"], family="t3", net="Up to 5 Gigabit", free_tier=False, hypervisor="nitro"),
    "t3a.nano": dict(vcpu=2, mem=0.5, arch=["x86_64"], family="t3a", net="Up to 5 Gigabit", free_tier=False, hypervisor="nitro"),
    "t3a.small": dict(vcpu=2, mem=2.0, arch=["x86_64"], family="t3a", net="Up to 5 Gigabit", free_tier=False, hypervisor="nitro"),
    "t3a.medium": dict(vcpu=2, mem=4.0, arch=["x86_64"], family="t3a", net="Up to 5 Gigabit", free_tier=False, hypervisor="nitro"),
    "t2.micro": dict(vcpu=1, mem=1.0, arch=["i386", "x86_64"], family="t2", net="Low to Moderate", free_tier=True, hypervisor="xen"),
    "t3.micro": dict(vcpu=2, mem=1.0, arch=["x86_64"], family="t3", net="Up to 5 Gigabit", free_tier=True, hypervisor="nitro"),
    "t3.small": dict(vcpu=2, mem=2.0, arch=["x86_64"], family="t3", net="Up to 5 Gigabit", free_tier=False, hypervisor="nitro"),
    "t3.medium": dict(vcpu=2, mem=4.0, arch=["x86_64"], family="t3", net="Up to 5 Gigabit", free_tier=False, hypervisor="nitro"),
    "t3.large": dict(vcpu=2, mem=8.0, arch=["x86_64"], family="t3", net="Up to 5 Gigabit", free_tier=False, hypervisor="nitro"),
    "t3a.micro": dict(vcpu=2, mem=1.0, arch=["x86_64"], family="t3a", net="Up to 5 Gigabit", free_tier=False, hypervisor="nitro"),
    "t4g.micro": dict(vcpu=2, mem=1.0, arch=["arm64"], family="t4g", net="Up to 5 Gigabit", free_tier=False, hypervisor="nitro"),
    "m5.large": dict(vcpu=2, mem=8.0, arch=["x86_64"], family="m5", net="Up to 10 Gigabit", free_tier=False, hypervisor="nitro"),
    "m5.xlarge": dict(vcpu=4, mem=16.0, arch=["x86_64"], family="m5", net="Up to 10 Gigabit", free_tier=False, hypervisor="nitro"),
    "m5.2xlarge": dict(vcpu=8, mem=32.0, arch=["x86_64"], family="m5", net="Up to 10 Gigabit", free_tier=False, hypervisor="nitro"),
    "m6g.large": dict(vcpu=2, mem=8.0, arch=["arm64"], family="m6g", net="Up to 10 Gigabit", free_tier=False, hypervisor="nitro"),
    "c5.large": dict(vcpu=2, mem=4.0, arch=["x86_64"], family="c5", net="Up to 10 Gigabit", free_tier=False, hypervisor="nitro"),
    "c5.xlarge": dict(vcpu=4, mem=8.0, arch=["x86_64"], family="c5", net="Up to 10 Gigabit", free_tier=False, hypervisor="nitro"),
    "c6g.large": dict(vcpu=2, mem=4.0, arch=["arm64"], family="c6g", net="Up to 10 Gigabit", free_tier=False, hypervisor="nitro"),
    "r5.large": dict(vcpu=2, mem=16.0, arch=["x86_64"], family="r5", net="Up to 10 Gigabit", free_tier=False, hypervisor="nitro"),
    "r5.xlarge": dict(vcpu=4, mem=32.0, arch=["x86_64"], family="r5", net="Up to 10 Gigabit", free_tier=False, hypervisor="nitro"),
    "t2.small": dict(vcpu=1, mem=2.0, arch=["x86_64"], family="t2", net="Low to Moderate", free_tier=False, hypervisor="xen", current_gen=False),
    "m4.large": dict(vcpu=2, mem=8.0, arch=["x86_64"], family="m4", net="Moderate", free_tier=False, hypervisor="xen", current_gen=False),
}

_QUICKSTART_AMIS = [
    {"name": "Amazon Linux 2023 kernel-6.18 AMI", "arch": "x86_64", "platform": ""},
    {"name": "Ubuntu Server 22.04 LTS (HVM)", "arch": "x86_64", "platform": ""},
    {"name": "Debian 12 (HVM)", "arch": "x86_64", "platform": ""},
    {"name": "Red Hat Enterprise Linux 9 (HVM)", "arch": "x86_64", "platform": ""},
    {"name": "SUSE Linux Enterprise Server 15 SP5 (HVM)", "arch": "x86_64", "platform": ""},
    {"name": "Microsoft Windows Server 2022 Base", "arch": "x86_64", "platform": "windows"},
]


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())


def _tags_xml(tags: dict) -> str:
    return "<tagSet>" + "".join(f"<item><key>{_xml_escape(k)}</key><value>{_xml_escape(v)}</value></item>" for k, v in (tags or {}).items()) + "</tagSet>"


def _ensure_default_network(m: dict) -> tuple[str, str, str]:
    """Lazily create the account's default VPC/subnets/IGW/security group (same
    bootstrap every AWS account gets), then return (vpc_id, a_subnet_id, default_sg_id)."""
    default_vpc = next((v for v in m["vpcs"].values() if v.get("default")), None)
    if default_vpc is None:
        vpc_id = _rid("vpc")
        nacl_id = _create_default_nacl(m, vpc_id)
        m["vpcs"][vpc_id] = {"id": vpc_id, "cidr": "172.31.0.0/16", "igw": None, "default": True,
                             "default_nacl": nacl_id, "tenancy": "default", "dhcp_options_id": _default_dhcp_options(m),
                             "enable_dns_hostnames": True, "enable_dns_support": True, "tags": {}}
        rt_id = _rid("rtb")
        m["route_tables"][rt_id] = {"id": rt_id, "vpc_id": vpc_id, "main": True,
                                    "routes": [{"dest": "172.31.0.0/16", "target": "local"}], "subnets": [], "tags": {}}
        for i, az in enumerate(_AZS):
            subnet_id = _rid("subnet")
            m["subnets"][subnet_id] = {"id": subnet_id, "vpc_id": vpc_id, "cidr": f"172.31.{i}.0/24",
                                       "az": az, "route_table": rt_id, "nacl": nacl_id, "default": True,
                                       "map_public_ip": True, "tags": {}}
            m["route_tables"][rt_id]["subnets"].append(subnet_id)
            m["nacls"][nacl_id]["subnets"].append(subnet_id)
        igw_id = _rid("igw")
        m["igws"][igw_id] = {"id": igw_id, "vpc_id": vpc_id, "tags": {}}
        m["vpcs"][vpc_id]["igw"] = igw_id
        m["route_tables"][rt_id]["routes"].append({"dest": "0.0.0.0/0", "target": igw_id})
        default_vpc = m["vpcs"][vpc_id]
    vpc_id = default_vpc["id"]
    subnet_id = next(s["id"] for s in m["subnets"].values() if s["vpc_id"] == vpc_id)
    default_sg = next((sg["id"] for sg in m["sgs"].values() if sg.get("vpc_id") == vpc_id and sg.get("is_default")), None)
    if default_sg is None:
        sg_id = _rid("sg")
        m["sgs"][sg_id] = {"id": sg_id, "vpc_id": vpc_id, "name": "default", "description": "default VPC security group",
                           "is_default": True, "tags": {},
                           "ingress": [{"protocol": "-1", "from_port": None, "to_port": None, "cidrs": [], "sgs": [sg_id], "rule_id": _rid("sgr", 8), "description": ""}],
                           "egress": [{"protocol": "-1", "from_port": None, "to_port": None, "cidrs": ["0.0.0.0/0"], "sgs": [], "rule_id": _rid("sgr", 8), "description": ""}]}
        default_sg = sg_id
    return vpc_id, subnet_id, default_sg


def _nano_images() -> bool:
    from core import compute_sizes as _cs
    return _cs.images_restricted()


def _nano_ami_specs() -> list:
    """Every Nano catalog image as an AMI spec (core/compute_sizes.py NANO_CATALOG): the runnable i386 ones + the listed-but-disabled Phase B ones."""
    from core import compute_sizes as _cs
    return [{"name": a["name"], "arch": a["arch"], "platform": a["platform"], "description": a["description"], "nano_key": a["key"]}
            for a in _cs.nano_image_specs("aws")]


def _nano_ami_spec(key: str = "alpine") -> dict:
    return next(sp for sp in _nano_ami_specs() if sp["nano_key"] == key)


def _ami_id_for(spec: dict) -> str:
    return "ami-" + uuid.uuid5(uuid.NAMESPACE_URL, "vyomi/quickstart-ami/" + spec["name"] + "/" + spec["arch"]).hex[:17]


def _seed_amis(m: dict) -> None:
    # Re-seed if the flag survived but the images did not (a half-restored model made RunInstances raise StopIteration).
    nano = _nano_images()
    specs = _nano_ami_specs() if nano else []
    if m["seeded_amis"] and any(i.get("source") == "quickstart" for i in m["images"].values()) and all(_ami_id_for(sp) in m["images"] for sp in specs):
        for sp in specs:        # a restored store keeps its image rows: refresh description + catalog key so they always state what the guest contains
            _n = m["images"].get(_ami_id_for(sp))
            if _n: _n["description"] = sp["description"]; _n["nano_key"] = sp["nano_key"]
        return
    m["seeded_amis"] = True
    for spec in (specs + _QUICKSTART_AMIS):
        # STABLE ids (like a real region's quickstart AMIs): a store that is re-created (Nano reload, worker restart, a model
        # restored without its images) must hand out the SAME ids, or a launch form that listed AMIs earlier gets
        # InvalidAMIID.NotFound on RunInstances.
        ami_id = "ami-" + uuid.uuid5(uuid.NAMESPACE_URL, "vyomi/quickstart-ami/" + spec["name"] + "/" + spec["arch"]).hex[:17]
        if ami_id in m["images"]:
            continue
        m["images"][ami_id] = {
            "id": ami_id, "name": spec["name"], "description": spec.get("description", spec["name"]), "owner_id": "amazon",
            "public": True, "state": "available", "architecture": spec["arch"], "platform": spec["platform"],
            "root_device_type": "ebs", "root_device_name": "/dev/xvda", "virtualization_type": "hvm",
            "creation_date": _now(), "source": "quickstart", "tags": {}, "launch_permissions": [],
            **({"nano_key": spec["nano_key"]} if spec.get("nano_key") else {}),
            "block_devices": [{"device_name": "/dev/xvda", "snapshot_id": "snap-" + uuid.uuid4().hex[:12],
                               "size": 8, "volume_type": "gp3", "delete_on_termination": True}],
        }


def _cloudshell_ami(m: dict, image_id: str):
    """The Google Cloud Shell AMI (core/compute_sizes.py CLOUDSHELL_IMAGE): created on first use, hidden from DescribeImages (no id filter), Nano only."""
    from core import compute_sizes as _cs
    c = _cs.CLOUDSHELL_IMAGE
    spec = {"name": c["aws"]["name"], "arch": c["arch"]}
    if not _nano_images() or image_id != _ami_id_for(spec):
        return None
    m["images"][image_id] = {
        "id": image_id, "name": c["aws"]["name"], "description": c["summary"], "owner_id": "amazon", "public": True, "state": "available",
        "architecture": c["arch"], "platform": "", "root_device_type": "ebs", "root_device_name": "/dev/xvda", "virtualization_type": "hvm",
        "creation_date": _now(), "source": "quickstart", "tags": {}, "launch_permissions": [], "nano_key": _cs.CLOUDSHELL_KEY, "hidden": True,
        "block_devices": [{"device_name": "/dev/xvda", "snapshot_id": "snap-" + uuid.uuid4().hex[:12], "size": 8, "volume_type": "gp3", "delete_on_termination": True}],
    }
    return m["images"][image_id]


def _default_ami_id(m: dict) -> str:
    _seed_amis(m)
    if _nano_images():          # Nano: Alpine is the default image (core/compute_sizes.py NANO_DEFAULT_KEY)
        return _ami_id_for(_nano_ami_spec())
    return next(i["id"] for i in m["images"].values() if i["name"].startswith("Amazon Linux"))


def _image_runs(image: dict) -> bool:
    """Nano boots 32-bit x86 only AND only the catalog images flagged runnable. Everything else (Mesh / offline) runs as before."""
    if not _nano_images():
        return True
    from core import compute_sizes as _cs
    k = image.get("nano_key")
    if k == _cs.CLOUDSHELL_KEY:
        return True                                          # runs in the user's Cloud Shell (remote), not in this tab; the portal gates who may start one
    if str(image.get("architecture")) != "i386":
        return False
    return _cs.nano_image_runnable(k) if k else True        # a customer AMI copied/created from a Nano VM has no catalog key


def _image_reason(image: dict) -> str:
    from core import compute_sizes as _cs
    return _cs.nano_image_reason(image.get("nano_key"))


def _taggable_collections(m: dict) -> list:
    return [m["instances"], m["volumes"], m["snapshots"], m["images"], m["sgs"],
            m["addresses"], m["enis"], m["placement_groups"], m["launch_templates"], m["key_pairs"],
            m["vpcs"], m["subnets"], m["route_tables"], m["igws"], m["nacls"], m["nat_gateways"],
            m["eigws"], m["dhcp_options"], m["prefix_lists"], m["peering_connections"], m["route_servers"],
            m.get("tgws", {}), m.get("tgw_attachments", {}), m.get("tgw_rts", {}),
            m.get("customer_gateways", {}), m.get("vgws", {}), m.get("vpn_connections", {}), m.get("cvpn_endpoints", {}),
            m.get("vpn_concentrators", {}), m.get("tm_targets", {}), m.get("tm_filters", {}), m.get("tm_sessions", {}),
            m.get("tgw_policy_tables", {}), m.get("tgw_multicast_domains", {}), m.get("tgw_metering_policies", {}),
            m.get("flow_logs", {}), m.get("insights_paths", {}), m.get("insights_analyses", {})]


def _find_resource(m: dict, rid: str):
    for coll in _taggable_collections(m):
        if rid in coll:
            return coll[rid]
    return None


def _parse_flat_tags(params: dict, prefix: str = "Tag") -> dict:
    """Flattened Query-wire tags: Tag.1.Key / Tag.1.Value."""
    tags = {}
    idxs = sorted({k.split(".")[1] for k in params if k.startswith(f"{prefix}.") and len(k.split(".")) >= 3}, key=int)
    for i in idxs:
        key = params.get(f"{prefix}.{i}.Key")
        if key:
            tags[str(key)] = str(params.get(f"{prefix}.{i}.Value", ""))
    return tags


def _parse_tag_specifications(params: dict) -> dict:
    """TagSpecification.N.ResourceType + .Tag.M.Key/.Value -> {resource_type: {key: value}}."""
    import re as _re
    types = {}
    for k, v in params.items():
        mm = _re.match(r"TagSpecification\.(\d+)\.ResourceType$", k)
        if mm:
            types[mm.group(1)] = str(v)
    out = {}
    for idx, rtype in types.items():
        tags = {}
        tidxs = sorted({k.split(".")[3] for k in params if k.startswith(f"TagSpecification.{idx}.Tag.")}, key=int)
        for ti in tidxs:
            key = params.get(f"TagSpecification.{idx}.Tag.{ti}.Key")
            if key:
                tags[str(key)] = str(params.get(f"TagSpecification.{idx}.Tag.{ti}.Value", ""))
        out[rtype] = tags
    return out


def _pseudo_ip(n: int, base=(10, 0, 1)) -> str:
    return f"{base[0]}.{base[1]}.{base[2]}.{10 + (n % 240)}"


def _used_ips(m: dict, subnet_id: str) -> set:
    used = set()
    for i in m["instances"].values():
        if i.get("subnet_id") == subnet_id and i.get("state") != "terminated":
            used.add(i.get("private_ip"))
    for e in m["enis"].values():
        if e.get("subnet_id") == subnet_id:
            used.add(e.get("private_ip"))
    for g in m["nat_gateways"].values():
        if g.get("subnet_id") == subnet_id:
            used.add(g.get("private_ip"))
    return used


def _allocate_private_ip(m: dict, subnet_id: str, requested: str = "") -> str:
    """A private IPv4 from the SUBNET's own CIDR, like EC2: the first four addresses (network,
    VPC router, DNS, reserved) and the last (broadcast) are never handed out; a requested
    address must be inside the subnet, not reserved and not in use."""
    sn = m["subnets"].get(subnet_id)
    if sn is None:
        return requested or _pseudo_ip(len(m["instances"]))
    net = ipaddress.ip_network(sn["cidr"], strict=False)
    used = _used_ips(m, subnet_id)
    reserved = [ipaddress.ip_network(r["cidr"], strict=False) for r in m["subnet_cidr_reservations"].values()
                if r["subnet_id"] == subnet_id]
    first, last = int(net.network_address) + 4, int(net.broadcast_address) - 1
    if requested:
        try:
            ip = ipaddress.ip_address(requested)
        except ValueError:
            raise VpcError("InvalidParameterValue", f"Invalid IPv4 address: {requested}")
        if ip not in net:
            raise VpcError("InvalidParameterValue", f"Address {requested} does not fall within the subnet's address range")
        if not first <= int(ip) <= last:
            raise VpcError("InvalidParameterValue", f"Address {requested} is reserved by AWS in subnet {subnet_id}")
        if any(ip in r for r in reserved):
            raise VpcError("InvalidParameterValue", f"Address {requested} is in a reserved CIDR block in subnet {subnet_id}")
        if requested in used:
            raise VpcError("InvalidIPAddress.InUse", f"Address {requested} is in use.")
        return requested
    for n in range(first, last + 1):
        cand_ip = ipaddress.ip_address(n)
        cand = str(cand_ip)
        if cand not in used and not any(cand_ip in r for r in reserved):
            return cand
    raise VpcError("InsufficientFreeAddressesInSubnet", f"There are not enough free addresses in subnet '{subnet_id}' to satisfy the requested number of instances.")


def _bool_param(params: dict, key: str):
    v = params.get(key)
    return None if v is None or v == "" else str(v).lower() == "true"


def _pseudo_public_ip(n: int) -> str:
    return f"54.{(n * 7) % 220 + 10}.{(n * 13) % 250}.{(n * 29) % 250}"


# ── instances ───────────────────────────────────────────────────────────
def _instance_xml(inst: dict) -> str:
    bdm = "".join(
        f"<item><deviceName>{_xml_escape(bd['device_name'])}</deviceName>"
        f"<ebs><volumeId>{_xml_escape(bd['volume_id'])}</volumeId><status>attached</status>"
        f"<deleteOnTermination>{str(bd.get('delete_on_termination', True)).lower()}</deleteOnTermination></ebs></item>"
        for bd in inst.get("block_devices", []))
    sgs = "".join(f"<item><groupId>{_xml_escape(g)}</groupId><groupName>{_xml_escape(g)}</groupName></item>" for g in inst.get("sg_ids", []))
    partition_xml = f"<partitionNumber>{inst['partition_number']}</partitionNumber>" if inst.get("partition_number") else ""
    return (
        "<item>"
        f"<instanceId>{_xml_escape(inst['id'])}</instanceId>"
        f"<imageId>{_xml_escape(inst['image_id'])}</imageId>"
        f"<instanceState><code>{_STATE_CODE.get(inst['state'], 0)}</code><name>{_xml_escape(inst['state'])}</name></instanceState>"
        f"<privateDnsName>{_xml_escape(inst.get('private_dns', ''))}</privateDnsName>"
        f"<dnsName>{_xml_escape(inst.get('public_dns', ''))}</dnsName>"
        f"<instanceType>{_xml_escape(inst['instance_type'])}</instanceType>"
        f"<launchTime>{_xml_escape(inst['launch_time'])}</launchTime>"
        f"<placement><availabilityZone>{_xml_escape(inst['az'])}</availabilityZone><tenancy>{_xml_escape(inst.get('tenancy', 'default'))}</tenancy>"
        f"<groupName>{_xml_escape(inst.get('placement_group', ''))}</groupName>{partition_xml}"
        f"{('<hostId>' + _xml_escape(inst['host_id']) + '</hostId>') if inst.get('host_id') else ''}</placement>"
        f"<platform>{_xml_escape(inst.get('platform', ''))}</platform>"
        f"<platformDetails>{_xml_escape(inst.get('platform_details', 'Linux/UNIX'))}</platformDetails>"
        f"<privateIpAddress>{_xml_escape(inst.get('private_ip', ''))}</privateIpAddress>"
        f"<ipAddress>{_xml_escape(inst.get('public_ip', ''))}</ipAddress>"
        f"<groupSet>{sgs}</groupSet>"
        f"<keyName>{_xml_escape(inst.get('key_name', ''))}</keyName>"
        f"<monitoring><state>{'enabled' if inst.get('monitoring') else 'disabled'}</state></monitoring>"
        f"<subnetId>{_xml_escape(inst.get('subnet_id', ''))}</subnetId>"
        f"<vpcId>{_xml_escape(inst.get('vpc_id', ''))}</vpcId>"
        f"<architecture>{_xml_escape(inst.get('architecture', 'x86_64'))}</architecture>"
        f"<rootDeviceType>{_xml_escape(inst.get('root_device_type', 'ebs'))}</rootDeviceType>"
        f"<rootDeviceName>{_xml_escape(inst.get('root_device_name', '/dev/xvda'))}</rootDeviceName>"
        f"<blockDeviceMapping>{bdm}</blockDeviceMapping>"
        f"<virtualizationType>{_xml_escape(inst.get('virtualization_type', 'hvm'))}</virtualizationType>"
        f"<hypervisor>{_xml_escape(inst.get('hypervisor', 'nitro'))}</hypervisor>"
        f"<ebsOptimized>{str(inst.get('ebs_optimized', True)).lower()}</ebsOptimized>"
        f"<sourceDestCheck>{str(inst.get('source_dest_check', True)).lower()}</sourceDestCheck>"
        f"<disableApiTermination>{str(inst.get('termination_protection', False)).lower()}</disableApiTermination>"
        f"<disableApiStop>{str(inst.get('stop_protection', False)).lower()}</disableApiStop>"
        f"<instanceInitiatedShutdownBehavior>{_xml_escape(inst.get('shutdown_behavior', 'stop'))}</instanceInitiatedShutdownBehavior>"
        f"<iamInstanceProfile><arn>{_xml_escape(inst.get('iam_instance_profile', ''))}</arn></iamInstanceProfile>"
        f"<creditSpecification><cpuCredits>{_xml_escape(inst.get('credit_spec', 'standard'))}</cpuCredits></creditSpecification>"
        f"<hibernationOptions><configured>{str(inst.get('hibernation', False)).lower()}</configured></hibernationOptions>"
        f"<metadataOptions><httpTokens>{_xml_escape(inst.get('metadata_tokens', 'required'))}</httpTokens>"
        f"<httpEndpoint>{_xml_escape(inst.get('metadata_endpoint', 'enabled'))}</httpEndpoint></metadataOptions>"
        f"{('<instanceLifecycle>spot</instanceLifecycle><spotInstanceRequestId>' + _xml_escape(inst.get('spot_request_id', '')) + '</spotInstanceRequestId>') if inst.get('lifecycle') == 'spot' else ''}"
        f"{('<capacityReservationId>' + _xml_escape(inst['capacity_reservation_id']) + '</capacityReservationId>') if inst.get('capacity_reservation_id') else ''}"
        f"<usageOperation>{_xml_escape(inst.get('usage_operation', 'RunInstances'))}</usageOperation>"
        f"{_tags_xml(inst.get('tags', {}))}"
        "</item>"
    )


def _image_provider(image: dict) -> str:
    owner = image.get("owner_id", "")
    if owner == "amazon":
        return "amazon"
    if owner == OWNER_ID:
        return "self"
    return "aws-marketplace"


def _check_allowed_images(m: dict, image: dict) -> None:
    acct = m["account"]
    if not acct["allowed_images_enabled"]:
        return
    criteria = acct["allowed_images_criteria"]
    provider = _image_provider(image)
    if not any(provider in c.get("providers", []) for c in criteria):
        raise VpcError("UnauthorizedImage",
                        f"The image '{image['id']}' is not on the account's allowed AMIs list "
                        f"(provider '{provider}' doesn't match any configured image criteria).")


def _launch_one(m: dict, params: dict, tag_specs: dict, idx: int) -> dict:
    _check_instance_type_runs(str(params.get("InstanceType") or "t3.micro"))
    image_id = str(params.get("ImageId") or _default_ami_id(m))
    image = m["images"].get(image_id)
    if image is None:
        image = _cloudshell_ami(m, image_id)
    if image is None:
        raise VpcError("InvalidAMIID.NotFound", f"The image id '[{image_id}]' does not exist.")
    if not _image_runs(image):
        from core import compute_sizes as _cs
        raise VpcError("Unsupported", f"The architecture '{image.get('architecture')}' of the specified AMI ({image_id}) is not supported on this substrate. "
                       + _cs.image_rejection("aws", image_id), 400)
    _check_allowed_images(m, image)
    from core import compute_sizes as _cs
    if _cs.windows_blocked(image.get("platform") == "windows" or "windows" in str(image.get("name", "")).lower()):
        raise VpcError("UnsupportedOperation", f"The image '{image_id}' is a Windows image. " + _cs.windows_rejection())
    vpc_id, default_subnet, default_sg = _ensure_default_network(m)
    subnet_id = str(params.get("SubnetId") or params.get("NetworkInterface.1.SubnetId") or default_subnet)
    subnet = m["subnets"].get(subnet_id)
    if params.get("SubnetId") and subnet is None:
        raise VpcError("InvalidSubnetID.NotFound", f"The subnet ID '{subnet_id}' does not exist")
    if subnet is not None:
        vpc_id = subnet["vpc_id"]
    az = str(params.get("Placement.AvailabilityZone") or (subnet or {}).get("az") or _AZS[idx % len(_AZS)])
    sg_ids = [v for k, v in params.items() if k.startswith("SecurityGroupId.")] or \
             [v for k, v in params.items() if k.startswith("SecurityGroupIds.")] or \
             [v for k, v in params.items() if k.startswith("NetworkInterface.1.SecurityGroupId.")] or \
             [_vpc_default_sg(m, vpc_id, default_sg)]
    for sgid in sg_ids:
        sg = m["sgs"].get(sgid)
        if sg is None:
            raise VpcError("InvalidGroup.NotFound", f"The security group '{sgid}' does not exist.")
        if sg["vpc_id"] != vpc_id and vpc_id not in sg.get("vpc_associations", []):
            raise VpcError("InvalidParameterValue",
                            f"Security group {sgid} and subnet/VPC {vpc_id} belong to different networks "
                            f"(associate it with this VPC first — AssociateSecurityGroupVpc).")
    group_name = str(params.get("Placement.GroupName") or "")
    partition_number = None
    if group_name:
        pg = next((p for p in m["placement_groups"].values() if p["name"] == group_name), None)
        if pg is None:
            raise VpcError("InvalidPlacementGroup.Unknown", f"The placement group '{group_name}' is unknown.")
        members = [i for i in m["instances"].values() if i.get("placement_group") == group_name and i["state"] in ("pending", "running")]
        if pg["strategy"] == "spread":
            in_az = sum(1 for i in members if i["az"] == az)
            if in_az >= 7:
                raise VpcError("InsufficientInstanceCapacity",
                                f"Insufficient capacity to launch instance into spread placement group '{group_name}': "
                                f"a spread placement group supports a maximum of 7 running instances per Availability Zone.")
        elif pg["strategy"] == "partition":
            partition_count = pg.get("partition_count") or 2
            partition_number = (len(members) % partition_count) + 1
    instance_id = "i-" + uuid.uuid4().hex[:17]
    n = len(m["instances"]) + idx
    requested_ip = str(params.get("PrivateIpAddress") or params.get("NetworkInterface.1.PrivateIpAddress") or "")
    private_ip = _allocate_private_ip(m, subnet_id, requested_ip if idx == 0 else "")
    # EC2 rule: a public IPv4 only when the launch asks for one (AssociatePublicIpAddress on the
    # primary interface) or, absent that, when the subnet has MapPublicIpOnLaunch (default VPC: on).
    assoc = _bool_param(params, "NetworkInterface.1.AssociatePublicIpAddress")
    auto_public = assoc if assoc is not None else bool((subnet or {}).get("map_public_ip"))
    public_ip = _pseudo_public_ip(n) if auto_public else ""
    tags = dict(tag_specs.get("instance", {}))
    size = int(params.get("BlockDeviceMapping.1.Ebs.VolumeSize") or image.get("block_devices", [{}])[0].get("size", 8))
    vol_type = str(params.get("BlockDeviceMapping.1.Ebs.VolumeType") or "gp3")
    encrypted = str(params.get("BlockDeviceMapping.1.Ebs.Encrypted", "")).lower() == "true" or m["account"]["ebs_encryption_by_default"]
    volume_id = _rid("vol")
    m["volumes"][volume_id] = {
        "id": volume_id, "size": size, "type": vol_type, "iops": 3000 if vol_type == "gp3" else None,
        "throughput": 125 if vol_type == "gp3" else None, "az": az, "state": "in-use", "snapshot_id": "",
        "encrypted": encrypted, "kms_key_id": m["account"]["ebs_default_kms_key_id"] if encrypted else "",
        "multi_attach": False, "created": _now(), "tags": {},
        "attachments": [{"instance_id": instance_id, "device": "/dev/xvda", "delete_on_termination": True, "attach_time": _now()}],
    }
    instance_type = str(params.get("InstanceType") or "t3.micro")
    family = instance_type.split(".")[0]
    default_credits = m["account"]["default_credit_specification"].get(family, "standard")
    inst = {
        "id": instance_id, "image_id": image_id, "state": "running", "instance_type": instance_type,
        "launch_time": _now(), "az": az, "vpc_id": vpc_id, "subnet_id": subnet_id, "sg_ids": sg_ids,
        "private_ip": private_ip, "public_ip": public_ip, "auto_public_ip": auto_public, "source_dest_check": True,
        "public_dns": f"ec2-{public_ip.replace('.', '-')}.compute-1.amazonaws.com" if public_ip else "",
        "private_dns": f"ip-{private_ip.replace('.', '-')}.ec2.internal",
        "key_name": str(params.get("KeyName") or ""), "monitoring": str(params.get("Monitoring.Enabled", "")).lower() == "true",
        "architecture": image.get("architecture", "x86_64"), "root_device_type": "ebs", "root_device_name": "/dev/xvda",
        "virtualization_type": image.get("virtualization_type", "hvm"), "hypervisor": "nitro",
        "platform": image.get("platform", ""), "platform_details": "Windows" if image.get("platform") == "windows" else "Linux/UNIX",
        "ebs_optimized": True, "termination_protection": str(params.get("DisableApiTermination", "")).lower() == "true",
        "stop_protection": False, "shutdown_behavior": str(params.get("InstanceInitiatedShutdownBehavior") or "stop"),
        "tenancy": str(params.get("Placement.Tenancy") or "default"), "placement_group": group_name, "partition_number": partition_number,
        "iam_instance_profile": str(params.get("IamInstanceProfile.Name") or params.get("IamInstanceProfile.Arn") or ""),
        "credit_spec": str(params.get("CreditSpecification.CpuCredits") or default_credits),
        "hibernation": str(params.get("HibernationOptions.Configured", "")).lower() == "true",
        "auto_recovery": str(params.get("MaintenanceOptions.AutoRecovery") or "default"),
        "hostname_type": str(params.get("PrivateDnsNameOptions.HostnameType") or "ip-name"),
        "metadata_tokens": str(params.get("MetadataOptions.HttpTokens") or "required"),
        "metadata_endpoint": str(params.get("MetadataOptions.HttpEndpoint") or "enabled"),
        "user_data": str(params.get("UserData") or ""), "block_devices": [{"device_name": "/dev/xvda", "volume_id": volume_id, "delete_on_termination": True}],
        "tags": tags,
    }
    if tags.get("Name"):
        inst["name"] = tags["Name"]
    m["instances"][instance_id] = inst
    return inst


def _run_instances(store, params):
    m = _model(store)
    tag_specs = _parse_tag_specifications(params)
    count = max(1, int(params.get("MaxCount") or params.get("MinCount") or 1))
    insts = [_launch_one(m, params, tag_specs, i) for i in range(count)]
    items = "".join(_instance_xml(i) for i in insts)
    return _envelope("RunInstances",
                      f"<reservationId>{_rid('r')}</reservationId><ownerId>{OWNER_ID}</ownerId>"
                      f"<groupSet/><instancesSet>{items}</instancesSet>")


def _find_instance(m, instance_id) -> dict:
    inst = m["instances"].get(str(instance_id))
    if inst is None:
        raise VpcError("InvalidInstanceID.NotFound", f"The instance ID '{instance_id}' does not exist.", 400)
    return inst


def register_external_instance(m: dict, ext: dict) -> dict:
    """Shadow-register an instance that ANOTHER engine launched (the appliance's runtime-backed RunInstances keeps its Docker/LXD
    instances in server.py's ec2_state) so core operations that name it (AttachVolume, DetachVolume, CreateImage, ModifyInstanceAttribute,
    AssociateAddress, tags...) work instead of answering InvalidInstanceID.NotFound. Idempotent: re-registering refreshes state/network
    fields. The root volume reuses the legacy synthetic id `vol-<suffix>` so both listings agree. (endurance F18)"""
    iid = str(ext["instance_id"])
    sn = m["subnets"].get(str(ext.get("subnet_id") or ""), {})
    inst = m["instances"].get(iid)
    fresh = inst is None
    root_vol = "vol-" + iid[2:]
    if fresh:
        inst = {
            "id": iid, "image_id": str(ext.get("ami") or ""), "instance_type": str(ext.get("instance_type") or "t3.micro"),
            "launch_time": str(ext.get("created") or _now()), "source_dest_check": True, "architecture": "x86_64",
            "root_device_type": "ebs", "root_device_name": "/dev/xvda", "virtualization_type": "hvm", "hypervisor": "nitro",
            "platform": "", "platform_details": "Linux/UNIX", "ebs_optimized": True, "termination_protection": False, "stop_protection": False,
            "shutdown_behavior": "stop", "tenancy": "default", "placement_group": "", "partition_number": None, "credit_spec": "standard",
            "hibernation": False, "auto_recovery": "default", "hostname_type": "ip-name", "metadata_tokens": "required",
            "metadata_endpoint": "enabled", "monitoring": False, "auto_public_ip": bool(ext.get("public_ip")), "external": True,
            "block_devices": [{"device_name": "/dev/xvda", "volume_id": root_vol, "delete_on_termination": True}],
        }
        m["instances"][iid] = inst
    priv, pub = str(ext.get("private_ip") or ""), str(ext.get("public_ip") or "")
    inst.update({
        "state": str(ext.get("state") or "running"), "az": str(ext.get("az") or sn.get("az") or _AZS[0]),
        "vpc_id": str(ext.get("vpc_id") or sn.get("vpc_id") or ""), "subnet_id": str(ext.get("subnet_id") or ""),
        "sg_ids": list(ext.get("security_group_ids") or []), "private_ip": priv, "public_ip": pub,
        "private_dns": f"ip-{priv.replace('.', '-')}.ec2.internal" if priv else "",
        "public_dns": f"ec2-{pub.replace('.', '-')}.compute-1.amazonaws.com" if pub else "",
        "key_name": str(ext.get("key_pair") or ""),
        "iam_instance_profile": str(ext.get("iam_instance_profile") or inst.get("iam_instance_profile", "")),
        "user_data": str(ext.get("user_data_b64") or ext.get("user_data") or inst.get("user_data", "")),
        "tags": dict(ext["tags"] if "tags" in ext else (inst.get("tags") or {})),
    })
    if ext.get("name") and not inst["tags"].get("Name"):
        inst["tags"]["Name"] = str(ext["name"])
    if inst["tags"].get("Name"):
        inst["name"] = inst["tags"]["Name"]
    if root_vol not in m["volumes"]:
        m["volumes"][root_vol] = {
            "id": root_vol, "size": int(ext.get("storage_gb") or 8), "type": "gp3", "iops": 3000, "throughput": 125, "az": inst["az"],
            "state": "in-use", "snapshot_id": "", "encrypted": False, "kms_key_id": "", "multi_attach": False, "created": inst["launch_time"],
            "tags": {}, "attachments": [{"instance_id": iid, "device": "/dev/xvda", "delete_on_termination": True, "attach_time": inst["launch_time"]}],
        }
    return inst


def _describe_instances(store, params):
    m = _model(store)
    ids = [v for k, v in params.items() if k.startswith("InstanceId.") or k.startswith("InstanceIds.")]
    _require_ids(ids, [{"id": i} for i in m["instances"]], "InvalidInstanceID.NotFound", "instance")
    rows = [m["instances"][i] for i in ids if i in m["instances"]] if ids else list(m["instances"].values())
    items = "".join(f"<item><reservationId>{_rid('r')}</reservationId><ownerId>{OWNER_ID}</ownerId>"
                     f"<groupSet/><instancesSet>{_instance_xml(r)}</instancesSet></item>" for r in rows)
    return _envelope("DescribeInstances", f"<reservationSet>{items}</reservationSet>")


def _instance_state_change(store, params, action, target_state):
    m = _model(store)
    ids = [v for k, v in params.items() if k.startswith("InstanceId.")]
    force = str(params.get("Force", "")).lower() == "true"
    items = []
    for iid in ids:
        inst = _find_instance(m, iid)
        prev = inst["state"]
        if action == "terminate" and inst.get("termination_protection") and not force:
            raise VpcError("OperationNotPermitted", f"The instance '{iid}' may not be terminated. Modify its 'disableApiTermination' instance attribute and try again.")
        if action == "stop" and inst.get("stop_protection") and not force:
            raise VpcError("OperationNotPermitted", f"The instance '{iid}' may not be stopped. Modify its 'disableApiStop' instance attribute and try again.")
        inst["state"] = target_state
        if action == "stop":
            inst["public_ip"] = "" if not inst.get("elastic_ip") else inst["public_ip"]
            if not inst.get("elastic_ip"):
                inst["public_dns"] = ""
        if action == "start":
            n = len(m["instances"])
            if not inst.get("elastic_ip") and inst.get("auto_public_ip", True):
                inst["public_ip"] = _pseudo_public_ip(n)
                inst["public_dns"] = f"ec2-{inst['public_ip'].replace('.', '-')}.compute-1.amazonaws.com"
        if action == "terminate":
            for bd in inst.get("block_devices", []):
                vol = m["volumes"].get(bd["volume_id"])
                if vol and bd.get("delete_on_termination", True):
                    m["volumes"].pop(bd["volume_id"], None)
                elif vol:
                    vol["attachments"] = []
                    vol["state"] = "available"
        items.append(f"<item><instanceId>{_xml_escape(iid)}</instanceId>"
                     f"<previousState><code>{_STATE_CODE.get(prev, 0)}</code><name>{_xml_escape(prev)}</name></previousState>"
                     f"<currentState><code>{_STATE_CODE.get(inst['state'], 0)}</code><name>{_xml_escape(inst['state'])}</name></currentState></item>")
    tag = {"stop": "StoppingInstances", "start": "StartingInstances", "terminate": "TerminatingInstances"}[action]
    return _envelope(action.capitalize() + "Instances", f"<{tag}>{''.join(items)}</{tag}>")


def _reboot_instances(store, params):
    m = _model(store)
    for k, v in params.items():
        if k.startswith("InstanceId."):
            _find_instance(m, v)
    return _envelope("RebootInstances", "<return>true</return>")


def apply_alarm_action(store, instance_id: str, action: str) -> bool:
    """Called by cloudwatch_core when a CloudWatch alarm fires an EC2 action ARN
    (arn:aws:automate:<region>:ec2:stop|terminate|reboot — see
    aws.cloudwatch.alarms.actions.ec2). Reuses the same state-change path RunInstances'
    StopInstances/TerminateInstances/RebootInstances go through, so stop/termination
    protection is honoured exactly as it is for a direct API call: a protected instance's
    action fails, which the alarm records as a failed action, same as real AWS.
    A store may own instances outside this model (the offline appliance's EC2 runtime): its
    `runtime_alarm_action(instance_id, action)` hook answers for those (None = not one of them)."""
    hook = getattr(store, "runtime_alarm_action", None)
    if callable(hook):
        res = hook(instance_id, action)
        if res is not None:
            return bool(res)
    m = _model(store)
    if instance_id not in m["instances"]:
        return False
    try:
        if action == "stop":
            _instance_state_change(store, {"InstanceId.1": instance_id}, "stop", "stopped")
        elif action == "terminate":
            _instance_state_change(store, {"InstanceId.1": instance_id}, "terminate", "terminated")
        elif action == "reboot":
            _reboot_instances(store, {"InstanceId.1": instance_id})
        else:
            return False
    except VpcError:
        return False
    return True


def launch_for_autoscaling(store, az: str | None = None, instance_type: str | None = None,
                            image_id: str | None = None, tags: dict | None = None,
                            subnet_id: str | None = None, security_group_ids: list | None = None,
                            key_name: str | None = None) -> str:
    """Called by autoscaling_core when a group scales out: launches one instance through
    the SAME `_launch_one` path RunInstances uses, so a scaled group's instances are
    indistinguishable from any other EC2 instance in the console (see
    aws.cloudwatch.alarms.actions.compute and ec2.auto-scaling)."""
    m = _model(store)
    params: dict = {}
    if image_id:
        params["ImageId"] = image_id
    if instance_type:
        params["InstanceType"] = instance_type
    if az:
        params["Placement.AvailabilityZone"] = az
    if subnet_id:
        params["SubnetId"] = subnet_id
    if key_name:
        params["KeyName"] = key_name
    for i, sgid in enumerate(security_group_ids or [], start=1):
        params[f"SecurityGroupIds.{i}"] = sgid
    inst = _launch_one(m, params, {"instance": dict(tags or {})}, 0)
    return inst["id"]


def resolve_launch_template(store, lt_id: str | None, lt_name: str | None, version: str | None) -> dict | None:
    """Auto Scaling groups and `aws ec2 run-instances --launch-template` both reference a
    template by id/name + version ($Latest/$Default/N) — resolve to its LaunchTemplateData
    dict (or None if not found), for callers (autoscaling_core) that need ImageId/InstanceType/
    SubnetId/SecurityGroupIds/KeyName without re-implementing the version lookup."""
    m = _model(store)
    lt = None
    if lt_id:
        lt = m["launch_templates"].get(str(lt_id))
    elif lt_name:
        lt = next((t for t in m["launch_templates"].values() if t["name"] == lt_name), None)
    if lt is None:
        return None
    v = str(version or "$Default")
    if v == "$Default":
        vnum = lt["default_version"]
    elif v == "$Latest":
        vnum = lt["latest_version"]
    else:
        try:
            vnum = int(v)
        except ValueError:
            return None
    ver = lt["versions"].get(vnum)
    return dict(ver["data"]) if ver else None


def terminate_for_autoscaling(store, instance_id: str) -> bool:
    """Called by autoscaling_core when a group scales in: reuses the same termination
    path TerminateInstances uses (see aws.cloudwatch.alarms.actions.compute)."""
    try:
        _instance_state_change(store, {"InstanceId.1": instance_id}, "terminate", "terminated")
        return True
    except VpcError:
        return False


def _modify_instance_attribute(store, params):
    m = _model(store)
    inst = _find_instance(m, params.get("InstanceId"))
    if "DisableApiTermination.Value" in params:
        inst["termination_protection"] = str(params["DisableApiTermination.Value"]).lower() == "true"
    if "DisableApiStop.Value" in params:
        inst["stop_protection"] = str(params["DisableApiStop.Value"]).lower() == "true"
    if "InstanceInitiatedShutdownBehavior.Value" in params:
        inst["shutdown_behavior"] = str(params["InstanceInitiatedShutdownBehavior.Value"])
    if "InstanceType.Value" in params:
        _check_instance_type_runs(str(params["InstanceType.Value"]))
        inst["instance_type"] = str(params["InstanceType.Value"])
    if "EbsOptimized.Value" in params:
        inst["ebs_optimized"] = str(params["EbsOptimized.Value"]).lower() == "true"
    sdc = _bool_param(params, "SourceDestCheck.Value")
    if sdc is not None:
        inst["source_dest_check"] = sdc
    groups = [v for k, v in params.items() if k.startswith("GroupId.")]
    if groups:
        inst["sg_ids"] = groups
    return _envelope("ModifyInstanceAttribute", "<return>true</return>")


def _modify_subnet_attribute(store, params):
    m = _model(store)
    sid = str(params.get("SubnetId", ""))
    sn = m["subnets"].get(sid)
    if sn is None:
        raise VpcError("InvalidSubnetID.NotFound", f"The subnet ID '{sid}' does not exist")
    v = _bool_param(params, "MapPublicIpOnLaunch.Value")
    if v is not None:
        sn["map_public_ip"] = v
    return _envelope("ModifySubnetAttribute", "<return>true</return>")


def _modify_network_interface_attribute(store, params):
    m = _model(store)
    eni_id = str(params.get("NetworkInterfaceId", ""))
    e = m["enis"].get(eni_id)
    if e is None:
        raise VpcError("InvalidNetworkInterfaceID.NotFound", f"The networkInterface ID '{eni_id}' does not exist")
    sdc = _bool_param(params, "SourceDestCheck.Value")
    if sdc is not None:
        e["source_dest_check"] = sdc
    if "Description.Value" in params:
        e["description"] = str(params["Description.Value"])
    groups = [v for k, v in params.items() if k.startswith("SecurityGroupId.")]
    if groups:
        e["sg_ids"] = groups
    return _envelope("ModifyNetworkInterfaceAttribute", "<return>true</return>")


def _monitor_instances(store, params, enabled):
    m = _model(store)
    items = []
    for k, v in params.items():
        if k.startswith("InstanceId."):
            inst = _find_instance(m, v)
            inst["monitoring"] = enabled
            items.append(f"<item><instanceId>{_xml_escape(v)}</instanceId><monitoring><state>{'enabled' if enabled else 'disabled'}</state></monitoring></item>")
    tag = "instancesSet"
    return _envelope("MonitorInstances" if enabled else "UnmonitorInstances", f"<{tag}>{''.join(items)}</{tag}>")


def _instance_status_xml(inst: dict) -> str:
    ok = inst["state"] == "running"
    status = "ok" if ok else "not-applicable"
    details = ("<details><item><name>reachability</name><status>passed</status></item></details>" if ok else "")
    return ("<item>"
            f"<instanceId>{_xml_escape(inst['id'])}</instanceId>"
            f"<availabilityZone>{_xml_escape(inst['az'])}</availabilityZone>"
            f"<instanceState><code>{_STATE_CODE.get(inst['state'], 0)}</code><name>{_xml_escape(inst['state'])}</name></instanceState>"
            f"<systemStatus><status>{status}</status>{details}</systemStatus>"
            f"<instanceStatus><status>{status}</status>{details}</instanceStatus>"
            f"{_ec2ops.events_xml(inst)}"
            "</item>")


_STATUS_METRICS = ("StatusCheckFailed", "StatusCheckFailed_Instance", "StatusCheckFailed_System")


def _push_status_metrics(store, inst: dict, now: float) -> None:
    """Publish the one CloudWatch metric family Vyomi can honestly derive from an instance's
    own lifecycle state (see ec2.instances.monitoring / ec2.instances.alarms-metrics): a
    running instance always passes, so each point is 0. The 'detailed monitoring' flag sets
    how often a poll is allowed to record a fresh point (1 vs 5 minutes), same as AWS's basic
    vs detailed monitoring granularity — there's no background ticker, so a point lands only
    when something (DescribeInstanceStatus) actually asks."""
    cw = getattr(store, "cw_store", None)
    if cw is None or inst.get("state") != "running":
        return
    period = 60.0 if inst.get("monitoring") else 300.0
    if now - (inst.get("_last_metric_ts") or 0.0) < period:
        return
    inst["_last_metric_ts"] = now
    dims = [{"Name": "InstanceId", "Value": inst["id"]}]
    for name in _STATUS_METRICS:
        _cw_core.ingest_internal_metric(cw, "AWS/EC2", name, dims, 0.0, unit="Count", ts=now)


def _describe_instance_status(store, params):
    m = _model(store)
    ids = [v for k, v in params.items() if k.startswith("InstanceId.")]
    include_all = str(params.get("IncludeAllInstances", "")).lower() == "true"
    rows = [m["instances"][i] for i in ids if i in m["instances"]] if ids else list(m["instances"].values())
    if not include_all:
        rows = [r for r in rows if r["state"] == "running"]
    now = time.time()
    for r in rows:
        _push_status_metrics(store, r, now)
    return _envelope("DescribeInstanceStatus", f"<instanceStatusSet>{''.join(_instance_status_xml(r) for r in rows)}</instanceStatusSet>")


# ── AMIs ────────────────────────────────────────────────────────────────
def _image_xml(img: dict) -> str:
    bdm = "".join(f"<item><deviceName>{_xml_escape(bd['device_name'])}</deviceName>"
                  f"<ebs><snapshotId>{_xml_escape(bd['snapshot_id'])}</snapshotId><volumeSize>{bd['size']}</volumeSize>"
                  f"<volumeType>{_xml_escape(bd['volume_type'])}</volumeType>"
                  f"<deleteOnTermination>{str(bd.get('delete_on_termination', True)).lower()}</deleteOnTermination></ebs></item>"
                  for bd in img.get("block_devices", []))
    perms = "".join(f"<item><userId>{_xml_escape(u)}</userId></item>" for u in img.get("launch_permissions", []))
    return ("<item>"
            f"<imageId>{_xml_escape(img['id'])}</imageId><imageType>machine</imageType>"
            f"<name>{_xml_escape(img['name'])}</name><description>{_xml_escape(img.get('description', ''))}</description>"
            f"<imageOwnerId>{_xml_escape(img['owner_id'])}</imageOwnerId>"
            + (f"<imageOwnerAlias>{_xml_escape(img['owner_id'])}</imageOwnerAlias>" if img["owner_id"] in ("amazon", "aws-marketplace") else "")
            + (f"<productCodes><item><productCode>{_xml_escape(img['product_code'])}</productCode><type>marketplace</type></item></productCodes>" if img.get("product_code") else "")
            + f"<isPublic>{str(img.get('public', False)).lower()}</isPublic>"
            f"<imageState>{_xml_escape(img['state'])}</imageState><architecture>{_xml_escape(img['architecture'])}</architecture>"
            f"<platformDetails>{_xml_escape('Windows' if img.get('platform') == 'windows' else 'Linux/UNIX')}</platformDetails>"
            f"<rootDeviceType>{_xml_escape(img['root_device_type'])}</rootDeviceType><rootDeviceName>{_xml_escape(img['root_device_name'])}</rootDeviceName>"
            f"<virtualizationType>{_xml_escape(img['virtualization_type'])}</virtualizationType>"
            f"<creationDate>{_xml_escape(img['creation_date'])}</creationDate>"
            f"<blockDeviceMapping>{bdm}</blockDeviceMapping><launchPermission>{perms}</launchPermission>"
            f"{_tags_xml(img.get('tags', {}))}"
            "</item>")


def _create_image(store, params):
    m = _model(store)
    inst = _find_instance(m, params.get("InstanceId"))
    image_id = "ami-" + uuid.uuid4().hex[:17]
    bds = []
    for bd in inst.get("block_devices", []):
        vol = m["volumes"].get(bd["volume_id"], {})
        snap_id = _rid("snap")
        m["snapshots"][snap_id] = {"id": snap_id, "volume_id": bd["volume_id"], "volume_size": vol.get("size", 8),
                                   "description": f"Created by CreateImage({inst['id']}) for {image_id}",
                                   "state": "completed", "progress": "100%", "started": _now(),
                                   "encrypted": vol.get("encrypted", False), "kms_key_id": vol.get("kms_key_id", ""),
                                   "owner_id": OWNER_ID, "tags": {}}
        bds.append({"device_name": bd["device_name"], "snapshot_id": snap_id, "size": vol.get("size", 8),
                    "volume_type": vol.get("type", "gp3"), "delete_on_termination": True})
    m["images"][image_id] = {
        "id": image_id, "name": str(params.get("Name") or f"image-{image_id}"), "description": str(params.get("Description") or ""),
        "owner_id": OWNER_ID, "public": False, "state": "available", "architecture": inst.get("architecture", "x86_64"),
        "platform": inst.get("platform", ""), "root_device_type": "ebs", "root_device_name": inst.get("root_device_name", "/dev/xvda"),
        "virtualization_type": inst.get("virtualization_type", "hvm"), "creation_date": _now(), "source": inst["id"],
        "tags": _parse_tag_specifications(params).get("image", {}), "launch_permissions": [], "block_devices": bds,
    }
    return _envelope("CreateImage", f"<imageId>{_xml_escape(image_id)}</imageId>")


def _describe_images(store, params):
    m = _model(store)
    _seed_amis(m)
    ids = [v for k, v in params.items() if k.startswith("ImageId.")]
    owners = [v for k, v in params.items() if k.startswith("Owner.")]
    rows = list(m["images"].values())
    if not ids:
        rows = [i for i in rows if not i.get("hidden")]        # the Google Cloud Shell AMI is offered only by the launch form of a Google sign-in user
    if ids:
        _require_ids(ids, rows, "InvalidAMIID.NotFound", "image")
        rows = [i for i in rows if i["id"] in ids]
    if owners:
        rows = [i for i in rows if ("self" in owners and i["owner_id"] == OWNER_ID) or i["owner_id"] in owners]
    # Nano lists every image and flags the ones its VM cannot boot (vyomiRunnable=false); RunInstances still refuses them
    items = "".join(_image_xml(i)[:-len("</item>")] + (f"<vyomiSubstrate>nano</vyomiSubstrate><vyomiRunnable>{str(_image_runs(i)).lower()}</vyomiRunnable>" + (f"<vyomiReason>{_xml_escape(_image_reason(i))}</vyomiReason>" if _image_reason(i) else "") if _nano_images() else "") + "</item>" for i in rows)
    return _envelope("DescribeImages", f"<imagesSet>{items}</imagesSet>")


def _deregister_image(store, params):
    m = _model(store)
    image_id = str(params.get("ImageId"))
    if image_id not in m["images"]:
        raise VpcError("InvalidAMIID.NotFound", f"The image id '[{image_id}]' does not exist.")
    m["images"].pop(image_id)
    return _envelope("DeregisterImage", "<return>true</return>")


def _copy_image(store, params):
    m = _model(store)
    src = m["images"].get(str(params.get("SourceImageId")))
    if src is None:
        raise VpcError("InvalidAMIID.NotFound", "Source AMI not found.")
    image_id = "ami-" + uuid.uuid4().hex[:17]
    m["images"][image_id] = {**src, "id": image_id, "name": str(params.get("Name") or f"{src['name']} - copy"),
                             "owner_id": OWNER_ID, "public": False, "source": src["id"], "creation_date": _now(), "tags": {}}
    return _envelope("CopyImage", f"<imageId>{_xml_escape(image_id)}</imageId>")


def _modify_image_attribute(store, params):
    m = _model(store)
    img = m["images"].get(str(params.get("ImageId")))
    if img is None:
        raise VpcError("InvalidAMIID.NotFound", "AMI not found.")
    for k, v in params.items():
        if k.startswith("LaunchPermission.Add.") and k.endswith(".UserId"):
            if v not in img["launch_permissions"]:
                img["launch_permissions"].append(str(v))
        if k.startswith("LaunchPermission.Remove.") and k.endswith(".UserId") and v in img["launch_permissions"]:
            img["launch_permissions"].remove(str(v))
    return _envelope("ModifyImageAttribute", "<return>true</return>")


# ── EBS volumes & snapshots ────────────────────────────────────────────
def _volume_xml(v: dict) -> str:
    atts = "".join(f"<item><volumeId>{_xml_escape(v['id'])}</volumeId><instanceId>{_xml_escape(a['instance_id'])}</instanceId>"
                   f"<device>{_xml_escape(a['device'])}</device><status>attached</status>"
                   f"<attachTime>{_xml_escape(a['attach_time'])}</attachTime>"
                   f"<deleteOnTermination>{str(a.get('delete_on_termination', True)).lower()}</deleteOnTermination></item>" for a in v.get("attachments", []))
    return ("<item>"
            f"<volumeId>{_xml_escape(v['id'])}</volumeId><size>{v['size']}</size><volumeType>{_xml_escape(v['type'])}</volumeType>"
            f"<snapshotId>{_xml_escape(v.get('snapshot_id', ''))}</snapshotId><availabilityZone>{_xml_escape(v['az'])}</availabilityZone>"
            f"<status>{_xml_escape(v['state'])}</status><createTime>{_xml_escape(v['created'])}</createTime>"
            f"<encrypted>{str(v.get('encrypted', False)).lower()}</encrypted><kmsKeyId>{_xml_escape(v.get('kms_key_id', ''))}</kmsKeyId>"
            f"<iops>{v.get('iops') or ''}</iops><throughput>{v.get('throughput') or ''}</throughput>"
            f"<multiAttachEnabled>{str(v.get('multi_attach', False)).lower()}</multiAttachEnabled>"
            f"<attachmentSet>{atts}</attachmentSet>{_tags_xml(v.get('tags', {}))}"
            "</item>")


def _create_volume(store, params):
    m = _model(store)
    vol_id = _rid("vol")
    encrypted = str(params.get("Encrypted", "")).lower() == "true" or m["account"]["ebs_encryption_by_default"]
    vol_type = str(params.get("VolumeType") or "gp3")
    snap_id = str(params.get("SnapshotId") or "")
    size = int(params.get("Size") or (m["snapshots"].get(snap_id, {}).get("volume_size", 8) if snap_id else 8))
    m["volumes"][vol_id] = {
        "id": vol_id, "size": size, "type": vol_type,
        "iops": int(params["Iops"]) if params.get("Iops") else (3000 if vol_type == "gp3" else None),
        "throughput": int(params["Throughput"]) if params.get("Throughput") else (125 if vol_type == "gp3" else None),
        "az": str(params.get("AvailabilityZone") or _AZS[0]), "state": "available", "snapshot_id": snap_id,
        "encrypted": encrypted, "kms_key_id": str(params.get("KmsKeyId") or (m["account"]["ebs_default_kms_key_id"] if encrypted else "")),
        "multi_attach": str(params.get("MultiAttachEnabled", "")).lower() == "true", "created": _now(),
        "tags": _parse_tag_specifications(params).get("volume", {}), "attachments": [],
    }
    return _envelope("CreateVolume", _volume_xml(m["volumes"][vol_id]).replace("<item>", "").replace("</item>", ""))


def _find_volume(m, vid) -> dict:
    vol = m["volumes"].get(str(vid))
    if vol is None:
        raise VpcError("InvalidVolume.NotFound", f"The volume '{vid}' does not exist.")
    return vol


def _describe_volumes(store, params):
    m = _model(store)
    ids = [v for k, v in params.items() if k.startswith("VolumeId.")]
    _require_ids(ids, [{"id": i} for i in m["volumes"]], "InvalidVolume.NotFound", "volume")
    rows = [m["volumes"][i] for i in ids if i in m["volumes"]] if ids else list(m["volumes"].values())
    return _envelope("DescribeVolumes", f"<volumeSet>{''.join(_volume_xml(v) for v in rows)}</volumeSet>")


def _attach_volume(store, params):
    m = _model(store)
    vol = _find_volume(m, params.get("VolumeId"))
    inst = _find_instance(m, params.get("InstanceId"))
    device = str(params.get("Device") or "/dev/sdf")
    att = {"instance_id": inst["id"], "device": device, "delete_on_termination": False, "attach_time": _now()}
    vol["attachments"].append(att)
    vol["state"] = "in-use"
    inst["block_devices"].append({"device_name": device, "volume_id": vol["id"], "delete_on_termination": False})
    return _envelope("AttachVolume", f"<volumeId>{_xml_escape(vol['id'])}</volumeId><instanceId>{_xml_escape(inst['id'])}</instanceId>"
                                     f"<device>{_xml_escape(device)}</device><status>attached</status>")


def _detach_volume(store, params):
    m = _model(store)
    vol = _find_volume(m, params.get("VolumeId"))
    instance_id = params.get("InstanceId")
    removed = None
    for a in list(vol["attachments"]):
        if instance_id is None or a["instance_id"] == str(instance_id):
            vol["attachments"].remove(a)
            removed = a
            inst = m["instances"].get(a["instance_id"])
            if inst:
                inst["block_devices"] = [bd for bd in inst["block_devices"] if bd["volume_id"] != vol["id"]]
            break
    if not vol["attachments"]:
        vol["state"] = "available"
    return _envelope("DetachVolume", f"<volumeId>{_xml_escape(vol['id'])}</volumeId>"
                                     f"<instanceId>{_xml_escape((removed or {}).get('instance_id', ''))}</instanceId>"
                                     f"<device>{_xml_escape((removed or {}).get('device', ''))}</device><status>detached</status>")


def _delete_volume(store, params):
    m = _model(store)
    vol = _find_volume(m, params.get("VolumeId"))
    if vol["attachments"]:
        raise VpcError("VolumeInUse", f"Volume {vol['id']} is currently attached to an instance.")
    m["volumes"].pop(vol["id"])
    return _envelope("DeleteVolume", "<return>true</return>")


def _modify_volume(store, params):
    m = _model(store)
    vol = _find_volume(m, params.get("VolumeId"))
    if params.get("Size"):
        vol["size"] = int(params["Size"])
    if params.get("VolumeType"):
        vol["type"] = str(params["VolumeType"])
    if params.get("Iops"):
        vol["iops"] = int(params["Iops"])
    if params.get("Throughput"):
        vol["throughput"] = int(params["Throughput"])
    return _envelope("ModifyVolume", f"<volumeModification><volumeId>{_xml_escape(vol['id'])}</volumeId>"
                                     f"<modificationState>completed</modificationState><targetSize>{vol['size']}</targetSize>"
                                     f"<targetVolumeType>{_xml_escape(vol['type'])}</targetVolumeType></volumeModification>")


def _snapshot_xml(s: dict) -> str:
    return ("<item>"
            f"<snapshotId>{_xml_escape(s['id'])}</snapshotId><volumeId>{_xml_escape(s['volume_id'])}</volumeId>"
            f"<volumeSize>{s['volume_size']}</volumeSize><description>{_xml_escape(s.get('description', ''))}</description>"
            f"<status>{_xml_escape(s['state'])}</status><progress>{_xml_escape(s['progress'])}</progress>"
            f"<startTime>{_xml_escape(s['started'])}</startTime><ownerId>{_xml_escape(s['owner_id'])}</ownerId>"
            f"<encrypted>{str(s.get('encrypted', False)).lower()}</encrypted><kmsKeyId>{_xml_escape(s.get('kms_key_id', ''))}</kmsKeyId>"
            f"{_tags_xml(s.get('tags', {}))}"
            "</item>")


def _create_snapshot(store, params):
    m = _model(store)
    vol = _find_volume(m, params.get("VolumeId"))
    snap_id = _rid("snap")
    m["snapshots"][snap_id] = {"id": snap_id, "volume_id": vol["id"], "volume_size": vol["size"],
                               "description": str(params.get("Description") or ""), "state": "completed", "progress": "100%",
                               "started": _now(), "encrypted": vol.get("encrypted", False), "kms_key_id": vol.get("kms_key_id", ""),
                               "owner_id": OWNER_ID, "tags": _parse_tag_specifications(params).get("snapshot", {})}
    vol["snapshot_id"] = snap_id
    return _envelope("CreateSnapshot", _snapshot_xml(m["snapshots"][snap_id]).replace("<item>", "").replace("</item>", ""))


def _describe_snapshots(store, params):
    m = _model(store)
    ids = [v for k, v in params.items() if k.startswith("SnapshotId.")]
    owners = [v for k, v in params.items() if k.startswith("Owner.")]
    _require_ids(ids, [{"id": i} for i in m["snapshots"]], "InvalidSnapshot.NotFound", "snapshot")
    rows = [m["snapshots"][i] for i in ids if i in m["snapshots"]] if ids else list(m["snapshots"].values())
    if owners:
        rows = [s for s in rows if ("self" in owners and s["owner_id"] == OWNER_ID) or s["owner_id"] in owners]
    return _envelope("DescribeSnapshots", f"<snapshotSet>{''.join(_snapshot_xml(s) for s in rows)}</snapshotSet>")


def _delete_snapshot(store, params):
    m = _model(store)
    sid = str(params.get("SnapshotId"))
    if sid not in m["snapshots"]:
        raise VpcError("InvalidSnapshot.NotFound", f"The snapshot '{sid}' does not exist.")
    m["snapshots"].pop(sid)
    return _envelope("DeleteSnapshot", "<return>true</return>")


def _copy_snapshot(store, params):
    m = _model(store)
    src = m["snapshots"].get(str(params.get("SourceSnapshotId")))
    if src is None:
        raise VpcError("InvalidSnapshot.NotFound", "Source snapshot not found.")
    snap_id = _rid("snap")
    m["snapshots"][snap_id] = {**src, "id": snap_id, "description": str(params.get("Description") or f"Copy of {src['id']}"),
                               "started": _now(), "owner_id": OWNER_ID, "tags": {}}
    return _envelope("CopySnapshot", f"<snapshotId>{_xml_escape(snap_id)}</snapshotId>")


# ── key pairs ───────────────────────────────────────────────────────────
def _keypair_fingerprint(seed: str) -> str:
    import hashlib
    h = hashlib.sha256(seed.encode()).hexdigest()[:40]
    return ":".join(h[i:i + 2] for i in range(0, 40, 2))


def _keypair_xml(kp: dict) -> str:
    return ("<item>"
            f"<keyName>{_xml_escape(kp['name'])}</keyName><keyPairId>{_xml_escape(kp['id'])}</keyPairId>"
            f"<keyFingerprint>{_xml_escape(kp['fingerprint'])}</keyFingerprint><keyType>{_xml_escape(kp['type'])}</keyType>"
            f"<createTime>{_xml_escape(kp['created'])}</createTime>{_tags_xml(kp.get('tags', {}))}"
            "</item>")


def _create_key_pair(store, params):
    m = _model(store)
    name = str(params.get("KeyName"))
    if any(kp["name"] == name for kp in m["key_pairs"].values()):
        raise VpcError("InvalidKeyPair.Duplicate", f"The keypair '{name}' already exists.")
    kp_id = _rid("key")
    material = "-----BEGIN RSA PRIVATE KEY-----\n" + uuid.uuid4().hex + uuid.uuid4().hex + "\n-----END RSA PRIVATE KEY-----"
    kp = {"id": kp_id, "name": name, "type": str(params.get("KeyType") or "rsa"),
          "fingerprint": _keypair_fingerprint(kp_id), "created": _now(), "tags": _parse_tag_specifications(params).get("key-pair", {})}
    m["key_pairs"][kp_id] = kp
    return _envelope("CreateKeyPair", f"<keyName>{_xml_escape(name)}</keyName><keyPairId>{_xml_escape(kp_id)}</keyPairId>"
                                      f"<keyFingerprint>{_xml_escape(kp['fingerprint'])}</keyFingerprint>"
                                      f"<keyMaterial>{_xml_escape(material)}</keyMaterial>")


def _import_key_pair(store, params):
    m = _model(store)
    name = str(params.get("KeyName"))
    if any(kp["name"] == name for kp in m["key_pairs"].values()):
        raise VpcError("InvalidKeyPair.Duplicate", f"The keypair '{name}' already exists.")
    kp_id = _rid("key")
    material = str(params.get("PublicKeyMaterial") or "")
    kp = {"id": kp_id, "name": name, "type": "rsa", "fingerprint": _keypair_fingerprint(material or kp_id),
          "created": _now(), "tags": _parse_tag_specifications(params).get("key-pair", {})}
    m["key_pairs"][kp_id] = kp
    return _envelope("ImportKeyPair", f"<keyName>{_xml_escape(name)}</keyName><keyPairId>{_xml_escape(kp_id)}</keyPairId>"
                                      f"<keyFingerprint>{_xml_escape(kp['fingerprint'])}</keyFingerprint>")


def _describe_key_pairs(store, params):
    m = _model(store)
    names = [v for k, v in params.items() if k.startswith("KeyName.")]
    have = {kp["name"] for kp in m["key_pairs"].values()}
    missing = [n for n in names if n not in have]
    if missing:
        raise VpcError("InvalidKeyPair.NotFound", f"The key pair '{', '.join(missing)}' does not exist")
    rows = [kp for kp in m["key_pairs"].values() if not names or kp["name"] in names]
    return _envelope("DescribeKeyPairs", f"<keySet>{''.join(_keypair_xml(kp) for kp in rows)}</keySet>")


def _delete_key_pair(store, params):
    m = _model(store)
    name = params.get("KeyName")
    kp_id = params.get("KeyPairId")
    target = next((k for k, kp in m["key_pairs"].items() if (name and kp["name"] == name) or (kp_id and k == kp_id)), None)
    if target:
        m["key_pairs"].pop(target)
    return _envelope("DeleteKeyPair", "<return>true</return>")


# ── elastic IPs ─────────────────────────────────────────────────────────
def _address_xml(a: dict) -> str:
    return ("<item>"
            f"<publicIp>{_xml_escape(a['public_ip'])}</publicIp><allocationId>{_xml_escape(a['allocation_id'])}</allocationId>"
            f"<domain>{_xml_escape(a['domain'])}</domain><instanceId>{_xml_escape(a.get('instance_id', ''))}</instanceId>"
            f"<associationId>{_xml_escape(a.get('association_id', ''))}</associationId>"
            f"<networkInterfaceId>{_xml_escape(a.get('network_interface_id', ''))}</networkInterfaceId>"
            f"<privateIpAddress>{_xml_escape(a.get('private_ip', ''))}</privateIpAddress>"
            f"<networkBorderGroup>{_xml_escape(a.get('network_border_group', 'us-east-1'))}</networkBorderGroup>"
            f"{_tags_xml(a.get('tags', {}))}"
            "</item>")


def _allocate_address(store, params):
    m = _model(store)
    alloc_id = _rid("eipalloc")
    n = len(m["addresses"])
    a = {"allocation_id": alloc_id, "public_ip": _pseudo_public_ip(n + 1000), "domain": "vpc",
         "instance_id": "", "association_id": "", "network_interface_id": "", "private_ip": "",
         "network_border_group": str(params.get("NetworkBorderGroup") or "us-east-1"),
         "tags": _parse_tag_specifications(params).get("elastic-ip", {})}
    m["addresses"][alloc_id] = a
    return _envelope("AllocateAddress", f"<publicIp>{_xml_escape(a['public_ip'])}</publicIp><allocationId>{_xml_escape(alloc_id)}</allocationId><domain>vpc</domain>")


def _describe_addresses(store, params):
    m = _model(store)
    rows = list(m["addresses"].values())
    alloc = [v for k, v in params.items() if k.startswith("AllocationId.")]
    ips = [v for k, v in params.items() if k.startswith("PublicIp.")]
    missing = [a for a in alloc if a not in {r["allocation_id"] for r in rows}]
    if missing:
        raise VpcError("InvalidAllocationID.NotFound", f"The allocation ID '{', '.join(missing)}' does not exist")
    missing = [a for a in ips if a not in {r["public_ip"] for r in rows}]
    if missing:
        raise VpcError("InvalidAddress.NotFound", f"Address '{', '.join(missing)}' not found.")
    if alloc:
        rows = [r for r in rows if r["allocation_id"] in alloc]
    if ips:
        rows = [r for r in rows if r["public_ip"] in ips]
    return _envelope("DescribeAddresses", f"<addressesSet>{''.join(_address_xml(a) for a in rows)}</addressesSet>")


def _associate_address(store, params):
    m = _model(store)
    a = m["addresses"].get(str(params.get("AllocationId")))
    if a is None:
        raise VpcError("InvalidAllocationID.NotFound", "Elastic IP allocation not found.")
    inst = _find_instance(m, params.get("InstanceId"))
    a["instance_id"] = inst["id"]
    a["association_id"] = _rid("eipassoc")
    a["private_ip"] = inst.get("private_ip", "")
    inst["public_ip"] = a["public_ip"]
    inst["public_dns"] = f"ec2-{a['public_ip'].replace('.', '-')}.compute-1.amazonaws.com"
    inst["elastic_ip"] = a["allocation_id"]
    return _envelope("AssociateAddress", f"<associationId>{_xml_escape(a['association_id'])}</associationId>")


def _disassociate_address(store, params):
    m = _model(store)
    assoc_id = params.get("AssociationId")
    a = next((x for x in m["addresses"].values() if x.get("association_id") == assoc_id), None)
    if a is None:
        raise VpcError("InvalidAssociationID.NotFound", "Association not found.")
    inst = m["instances"].get(a["instance_id"])
    if inst:
        inst["public_ip"] = ""
        inst.pop("elastic_ip", None)
    a["instance_id"] = ""; a["association_id"] = ""; a["private_ip"] = ""
    return _envelope("DisassociateAddress", "<return>true</return>")


def _release_address(store, params):
    m = _model(store)
    alloc_id = str(params.get("AllocationId"))
    a = m["addresses"].get(alloc_id)
    if a is None:
        raise VpcError("InvalidAllocationID.NotFound", "Elastic IP allocation not found.")
    if a.get("instance_id"):
        raise VpcError("AuthFailure", "Address is still associated; disassociate it first.")
    m["addresses"].pop(alloc_id)
    return _envelope("ReleaseAddress", "<return>true</return>")


# ── network interfaces ─────────────────────────────────────────────────
def _eni_xml(e: dict) -> str:
    sgs = "".join(f"<item><groupId>{_xml_escape(g)}</groupId></item>" for g in e.get("sg_ids", []))
    att = e.get("attachment") or {}
    att_xml = f"<attachment><instanceId>{_xml_escape(att.get('instance_id', ''))}</instanceId><deviceIndex>{att.get('device_index', 0)}</deviceIndex><status>{'attached' if att else 'detached'}</status></attachment>" if att else ""
    return ("<item>"
            f"<networkInterfaceId>{_xml_escape(e['id'])}</networkInterfaceId><subnetId>{_xml_escape(e['subnet_id'])}</subnetId>"
            f"<vpcId>{_xml_escape(e['vpc_id'])}</vpcId><availabilityZone>{_xml_escape(e['az'])}</availabilityZone>"
            f"<description>{_xml_escape(e.get('description', ''))}</description><status>{_xml_escape(e['status'])}</status>"
            f"<privateIpAddress>{_xml_escape(e['private_ip'])}</privateIpAddress><association><publicIp>{_xml_escape(e.get('public_ip', ''))}</publicIp></association>"
            f"<groupSet>{sgs}</groupSet>{att_xml}<sourceDestCheck>{str(e.get('source_dest_check', True)).lower()}</sourceDestCheck>"
            f"{_tags_xml(e.get('tags', {}))}"
            "</item>")


def _create_network_interface(store, params):
    m = _model(store)
    subnet_id = str(params.get("SubnetId"))
    subnet = m["subnets"].get(subnet_id)
    if subnet is None:
        raise VpcError("InvalidSubnetID.NotFound", f"The subnet '{subnet_id}' does not exist.")
    eni_id = _rid("eni")
    sgs = [v for k, v in params.items() if k.startswith("SecurityGroupId.")]
    n = len(m["enis"])
    e = {"id": eni_id, "subnet_id": subnet_id, "vpc_id": subnet["vpc_id"], "az": subnet.get("az", _AZS[0]),
         "description": str(params.get("Description") or ""), "status": "available",
         "private_ip": _allocate_private_ip(m, subnet_id, str(params.get("PrivateIpAddress") or "")), "public_ip": "",
         "sg_ids": sgs or [_vpc_default_sg(m, subnet["vpc_id"], "")], "attachment": None, "source_dest_check": True,
         "tags": _parse_tag_specifications(params).get("network-interface", {})}
    m["enis"][eni_id] = e
    return _envelope("CreateNetworkInterface", _eni_xml(e).replace("<item>", "<networkInterface>").replace("</item>", "</networkInterface>"))


def _describe_network_interfaces(store, params):
    m = _model(store)
    return _envelope("DescribeNetworkInterfaces", f"<networkInterfaceSet>{''.join(_eni_xml(e) for e in m['enis'].values())}</networkInterfaceSet>")


def _delete_network_interface(store, params):
    m = _model(store)
    eni_id = str(params.get("NetworkInterfaceId"))
    e = m["enis"].get(eni_id)
    if e is None:
        raise VpcError("InvalidNetworkInterfaceID.NotFound", f"The network interface '{eni_id}' does not exist.")
    if e.get("attachment"):
        raise VpcError("InvalidParameterValue", "Network interface is attached; detach it first.")
    m["enis"].pop(eni_id)
    return _envelope("DeleteNetworkInterface", "<return>true</return>")


def _attach_network_interface(store, params):
    m = _model(store)
    e = m["enis"].get(str(params.get("NetworkInterfaceId")))
    if e is None:
        raise VpcError("InvalidNetworkInterfaceID.NotFound", "Network interface not found.")
    inst = _find_instance(m, params.get("InstanceId"))
    att_id = _rid("eni-attach")
    e["attachment"] = {"id": att_id, "instance_id": inst["id"], "device_index": int(params.get("DeviceIndex") or 1)}
    e["status"] = "in-use"
    return _envelope("AttachNetworkInterface", f"<attachmentId>{_xml_escape(att_id)}</attachmentId>")


def _detach_network_interface(store, params):
    m = _model(store)
    att_id = params.get("AttachmentId")
    e = next((x for x in m["enis"].values() if (x.get("attachment") or {}).get("id") == att_id), None)
    if e is None:
        raise VpcError("InvalidAttachmentID.NotFound", "Attachment not found.")
    e["attachment"] = None
    e["status"] = "available"
    return _envelope("DetachNetworkInterface", "<return>true</return>")


# ── security groups: describe / delete / revoke (create + authorize already above) ──
def _perm_xml(p: dict) -> str:
    cidrs = "".join(f"<item><cidrIp>{_xml_escape(c)}</cidrIp></item>" for c in p.get("cidrs", []))
    groups = "".join(f"<item><groupId>{_xml_escape(g)}</groupId></item>" for g in p.get("sgs", []))
    ports = f"<fromPort>{p['from_port']}</fromPort><toPort>{p['to_port']}</toPort>" if p.get("from_port") is not None else ""
    return (f"<item><ipProtocol>{_xml_escape(p['protocol'])}</ipProtocol>{ports}"
            f"<ipRanges>{cidrs}</ipRanges><groups>{groups}</groups>"
            f"<securityGroupRuleId>{_xml_escape(p.get('rule_id', ''))}</securityGroupRuleId>"
            f"<description>{_xml_escape(p.get('description', ''))}</description></item>")


def _find_sg(m, group_id) -> dict:
    sg = m["sgs"].get(str(group_id))
    if sg is None:
        raise VpcError("InvalidGroup.NotFound", f"The security group '{group_id}' does not exist.")
    return sg


def _sg_xml(sg: dict) -> str:
    ingress = "".join(_perm_xml(p) for p in sg.get("ingress", []))
    egress = "".join(_perm_xml(p) for p in sg.get("egress", []))
    return ("<item>"
            f"<groupId>{_xml_escape(sg['id'])}</groupId><groupName>{_xml_escape(sg.get('name', ''))}</groupName>"
            f"<groupDescription>{_xml_escape(sg.get('description', ''))}</groupDescription><vpcId>{_xml_escape(sg['vpc_id'])}</vpcId>"
            f"<ownerId>{OWNER_ID}</ownerId><ipPermissions>{ingress}</ipPermissions><ipPermissionsEgress>{egress}</ipPermissionsEgress>"
            f"{_tags_xml(sg.get('tags', {}))}"
            "</item>")


def _describe_security_groups(store, params):
    m = _model(store)
    _ensure_default_network(m)
    ids = [v for k, v in params.items() if k.startswith("GroupId.")]
    names = [v for k, v in params.items() if k.startswith("GroupName.")]
    rows = list(m["sgs"].values())
    missing = [i for i in ids if i not in m["sgs"]]
    if missing:
        raise VpcError("InvalidGroup.NotFound", f"The security group '{missing[0]}' does not exist")
    if ids:
        rows = [sg for sg in rows if sg["id"] in ids]
    elif names:
        rows = [sg for sg in rows if sg.get("name") in names]
    flt = {}
    for k, v in params.items():
        mt = re.match(r"Filter\.(\d+)\.Name$", k)
        if mt:
            flt[v] = {params[x] for x in params if x.startswith(f"Filter.{mt.group(1)}.Value.")}
    if "group-id" in flt:
        rows = [sg for sg in rows if sg["id"] in flt["group-id"]]
    if "group-name" in flt:
        rows = [sg for sg in rows if sg.get("name") in flt["group-name"]]
    if "vpc-id" in flt:
        rows = [sg for sg in rows if sg.get("vpc_id") in flt["vpc-id"]]
    return _envelope("DescribeSecurityGroups", f"<securityGroupInfo>{''.join(_sg_xml(sg) for sg in rows)}</securityGroupInfo>")


def _delete_security_group(store, params):
    m = _model(store)
    sg = _find_sg(m, params.get("GroupId"))
    if sg.get("is_default"):
        raise VpcError("CannotDelete", "The default security group cannot be deleted.")
    for inst in m["instances"].values():
        if sg["id"] in inst.get("sg_ids", []) and inst.get("state") != "terminated":   # a terminated instance no longer holds its groups (matches the subnet/VPC checks)
            raise VpcError("DependencyViolation", f"resource {sg['id']} has a dependent object (in use by {inst['id']}).")
    _check_no_active_share(store, "security-group", sg["id"])
    m["sgs"].pop(sg["id"])
    return _envelope("DeleteSecurityGroup", "<return>true</return>")


def _revoke(store, params, direction):
    m = _model(store)
    sg = _find_sg(m, params.get("GroupId"))
    key = "ingress" if direction == "ingress" else "egress"
    rule_ids = [v for k, v in params.items() if k.startswith("SecurityGroupRuleId.")]
    if rule_ids:
        for v in _sg_rule_views(sg, set(rule_ids), direction=key):   # remove just the addressed target of a permission
            p = v["perm"]
            (p["cidrs"] if v["kind"] == "cidr" else p["sgs"]).remove(v["value"])
        sg[key] = [r for r in sg[key] if r.get("cidrs") or r.get("sgs")]
    else:
        perms = _parse_ip_permissions(params)
        if not perms and params.get("IpProtocol"):
            perms = [{"protocol": str(params["IpProtocol"]), "from_port": int(params.get("FromPort", 0) or 0),
                     "to_port": int(params.get("ToPort", 0) or 0),
                     "cidrs": [params["CidrIp"]] if params.get("CidrIp") else [],
                     "sgs": [params["SourceSecurityGroupId"]] if params.get("SourceSecurityGroupId") else []}]

        _hit = _perm_match
        sg[key] = [r for r in sg[key] if not any(_hit(r, p) for p in perms)]
    action = "RevokeSecurityGroupIngress" if direction == "ingress" else "RevokeSecurityGroupEgress"
    return _envelope(action, "<return>true</return>")


# ── security group VPC associations (AssociateSecurityGroupVpc) ────────────
# The real AWS RAM service shares resources ACROSS accounts; Vyomi simulates one
# account, so there is no second principal to share with (ec2.security-groups.sharing
# limitation). What IS a real, same-account AWS feature — and what AWS's own console
# surfaces under this same "sharing" workflow — is making a security group created in
# one VPC usable by ENIs/instances in ANOTHER VPC, without copying its rules. We model
# that for real: RunInstances enforces it (see _launch_one), so a security group from a
# foreign VPC is genuinely rejected unless associated first.
def _sgvpc_assoc_xml(sg: dict, vpc_id: str, state: str) -> str:
    return ("<item>"
            f"<groupId>{_xml_escape(sg['id'])}</groupId><vpcId>{_xml_escape(vpc_id)}</vpcId>"
            f"<state>{_xml_escape(state)}</state>"
            "</item>")


def _associate_security_group_vpc(store, params):
    m = _model(store)
    sg = _find_sg(m, params.get("GroupId"))
    vpc_id = str(_req(params, "VpcId"))
    if vpc_id not in m["vpcs"]:
        raise VpcError("InvalidVpcID.NotFound", f"VPC {vpc_id} not found.")
    if vpc_id == sg["vpc_id"]:
        raise VpcError("InvalidParameterValue", "The security group already belongs to this VPC.")
    assoc = sg.setdefault("vpc_associations", [])
    if vpc_id not in assoc:
        assoc.append(vpc_id)
    return _envelope("AssociateSecurityGroupVpc", _sgvpc_assoc_xml(sg, vpc_id, "associated"))


def _disassociate_security_group_vpc(store, params):
    m = _model(store)
    sg = _find_sg(m, params.get("GroupId"))
    vpc_id = str(_req(params, "VpcId"))
    assoc = sg.setdefault("vpc_associations", [])
    for inst in m["instances"].values():
        if inst.get("vpc_id") == vpc_id and sg["id"] in inst.get("sg_ids", []) and inst["state"] != "terminated":
            raise VpcError("DependencyViolation",
                            f"resource {sg['id']} has a dependent object in VPC {vpc_id} (in use by {inst['id']}).")
    if vpc_id in assoc:
        assoc.remove(vpc_id)
    return _envelope("DisassociateSecurityGroupVpc", _sgvpc_assoc_xml(sg, vpc_id, "disassociated"))


def _describe_security_group_vpc_associations(store, params):
    m = _model(store)
    group_ids = [v for k, v in params.items() if k.startswith("GroupId.")]
    vpc_ids = [v for k, v in params.items() if k.startswith("VpcId.")]
    rows = []
    for sg in m["sgs"].values():
        if group_ids and sg["id"] not in group_ids:
            continue
        for vpc_id in sg.get("vpc_associations", []):
            if vpc_ids and vpc_id not in vpc_ids:
                continue
            rows.append(_sgvpc_assoc_xml(sg, vpc_id, "associated"))
    return _envelope("DescribeSecurityGroupVpcAssociations", f"<securityGroupVpcAssociationSet>{''.join(rows)}</securityGroupVpcAssociationSet>")


def _req(params, key):
    v = params.get(key)
    if v is None or v == "":
        raise VpcError("MissingParameter", f"The request must contain the parameter {key}.")
    return v


# ── placement groups ────────────────────────────────────────────────────
def _pg_xml(pg: dict) -> str:
    return ("<item>"
            f"<groupName>{_xml_escape(pg['name'])}</groupName><groupId>{_xml_escape(pg['id'])}</groupId>"
            f"<strategy>{_xml_escape(pg['strategy'])}</strategy><state>{_xml_escape(pg['state'])}</state>"
            f"<partitionCount>{pg.get('partition_count') or 0}</partitionCount><groupArn>{_xml_escape(pg['arn'])}</groupArn>"
            f"{_tags_xml(pg.get('tags', {}))}"
            "</item>")


def _create_placement_group(store, params):
    m = _model(store)
    name = str(params.get("GroupName") or f"pg-{uuid.uuid4().hex[:6]}")
    pg_id = _rid("pg")
    strategy = str(params.get("Strategy") or "cluster")
    partition_count = int(params["PartitionCount"]) if params.get("PartitionCount") else (2 if strategy == "partition" else None)
    pg = {"id": pg_id, "name": name, "strategy": strategy, "state": "available",
          "partition_count": partition_count,
          "arn": f"arn:aws:ec2:us-east-1:{OWNER_ID}:placement-group/{name}", "tags": _parse_tag_specifications(params).get("placement-group", {})}
    m["placement_groups"][pg_id] = pg
    return _envelope("CreatePlacementGroup", _pg_xml(pg).replace("<item>", "").replace("</item>", ""))


def _describe_placement_groups(store, params):
    m = _model(store)
    return _envelope("DescribePlacementGroups", f"<placementGroupSet>{''.join(_pg_xml(pg) for pg in m['placement_groups'].values())}</placementGroupSet>")


def _delete_placement_group(store, params):
    m = _model(store)
    name = str(params.get("GroupName"))
    target = next((k for k, pg in m["placement_groups"].items() if pg["name"] == name), None)
    if target is None:
        raise VpcError("InvalidPlacementGroup.Unknown", f"The placement group '{name}' is unknown.")
    in_use = any(i.get("placement_group") == name and i["state"] in ("pending", "running", "stopping", "stopped") for i in m["instances"].values())
    if in_use:
        raise VpcError("InvalidPlacementGroup.InUse", f"The placement group '{name}' has running or stopped instances in it and cannot be deleted.")
    m["placement_groups"].pop(target)
    return _envelope("DeletePlacementGroup", "<return>true</return>")


# ── launch templates ────────────────────────────────────────────────────
def _lt_data(params: dict) -> dict:
    return {k[len("LaunchTemplateData."):]: v for k, v in params.items() if k.startswith("LaunchTemplateData.")}


def _lt_xml(lt: dict) -> str:
    return ("<item>"
            f"<launchTemplateId>{_xml_escape(lt['id'])}</launchTemplateId><launchTemplateName>{_xml_escape(lt['name'])}</launchTemplateName>"
            f"<defaultVersionNumber>{lt['default_version']}</defaultVersionNumber><latestVersionNumber>{lt['latest_version']}</latestVersionNumber>"
            f"<createTime>{_xml_escape(lt['create_time'])}</createTime><createdBy>{_xml_escape(lt['created_by'])}</createdBy>"
            f"{_tags_xml(lt.get('tags', {}))}"
            "</item>")


def _lt_version_data_xml(data: dict) -> str:
    out = []
    if data.get("ImageId"):
        out.append(f"<imageId>{_xml_escape(data['ImageId'])}</imageId>")
    if data.get("InstanceType"):
        out.append(f"<instanceType>{_xml_escape(data['InstanceType'])}</instanceType>")
    if data.get("KeyName"):
        out.append(f"<keyName>{_xml_escape(data['KeyName'])}</keyName>")
    if data.get("SubnetId"):
        out.append(f"<networkInterfaceSet><item><subnetId>{_xml_escape(data['SubnetId'])}</subnetId></item></networkInterfaceSet>")
    sg_ids = [v for k, v in data.items() if k.startswith(("SecurityGroupIds.", "SecurityGroupId."))]   # SDK sends SecurityGroupId.N (F30)
    if sg_ids:
        out.append("<securityGroupIdSet>" + "".join(f"<item>{_xml_escape(g)}</item>" for g in sg_ids) + "</securityGroupIdSet>")
    if data.get("UserData"):
        out.append(f"<userData>{_xml_escape(data['UserData'])}</userData>")
    if data.get("InstanceInitiatedShutdownBehavior"):
        out.append(f"<instanceInitiatedShutdownBehavior>{_xml_escape(data['InstanceInitiatedShutdownBehavior'])}</instanceInitiatedShutdownBehavior>")
    if "DisableApiTermination" in data:
        out.append(f"<disableApiTermination>{str(data['DisableApiTermination']).lower()}</disableApiTermination>")
    name = data.get("IamInstanceProfile.Name")
    if name:
        out.append(f"<iamInstanceProfile><name>{_xml_escape(name)}</name></iamInstanceProfile>")
    bdm = "".join(
        f"<item><deviceName>{_xml_escape(v)}</deviceName></item>"
        for k, v in data.items() if k.endswith(".DeviceName") and k.startswith("BlockDeviceMapping."))
    if bdm:
        out.append(f"<blockDeviceMappingSet>{bdm}</blockDeviceMappingSet>")
    specs = []
    for k, v in sorted(data.items()):
        mm = re.match(r"^TagSpecification\.(\d+)\.ResourceType$", k)
        if mm:
            tags = "".join(f"<item><key>{_xml_escape(str(tv))}</key><value>{_xml_escape(str(data.get(f'TagSpecification.{mm.group(1)}.Tag.{tm.group(1)}.Value', '')))}</value></item>"
                           for tk, tv in sorted(data.items())
                           for tm in [re.match(rf"^TagSpecification\.{mm.group(1)}\.Tag\.(\d+)\.Key$", tk)] if tm)
            specs.append(f"<item><resourceType>{_xml_escape(str(v))}</resourceType><tagSet>{tags}</tagSet></item>")
    if specs:
        out.append("<tagSpecificationSet>" + "".join(specs) + "</tagSpecificationSet>")
    return "".join(out)


def _ltv_xml(lt: dict, v: dict) -> str:
    return ("<item>"
            f"<launchTemplateId>{_xml_escape(lt['id'])}</launchTemplateId><launchTemplateName>{_xml_escape(lt['name'])}</launchTemplateName>"
            f"<versionNumber>{v['version']}</versionNumber><versionDescription>{_xml_escape(v.get('description', ''))}</versionDescription>"
            f"<createTime>{_xml_escape(v.get('create_time') or lt['create_time'])}</createTime><createdBy>{_xml_escape(lt['created_by'])}</createdBy>"
            f"<defaultVersion>{str(v['version'] == lt['default_version']).lower()}</defaultVersion>"
            f"<launchTemplateData>{_lt_version_data_xml(v.get('data', {}))}</launchTemplateData>"
            "</item>")


def _find_launch_template(m, params) -> dict:
    lt_id = params.get("LaunchTemplateId")
    name = params.get("LaunchTemplateName")
    target = next((lt for lt in m["launch_templates"].values() if (lt_id and lt["id"] == lt_id) or (name and lt["name"] == name)), None)
    if target is None:
        raise VpcError("InvalidLaunchTemplateId.NotFound", "Launch template not found.")
    # Nano persists state as JSON, which turns the int version keys into strings
    if any(not isinstance(k, int) for k in target["versions"]):
        target["versions"] = {int(k): v for k, v in target["versions"].items()}
    return target


def _create_launch_template(store, params):
    m = _model(store)
    name = str(params.get("LaunchTemplateName"))
    if any(lt["name"] == name for lt in m["launch_templates"].values()):
        raise VpcError("InvalidLaunchTemplateName.AlreadyExistsException", f"Launch template name '{name}' already in use.")
    lt_id = _rid("lt")
    lt = {"id": lt_id, "name": name, "default_version": 1, "latest_version": 1, "create_time": _now(),
          "created_by": f"arn:aws:iam::{OWNER_ID}:root", "tags": _parse_tag_specifications(params).get("launch-template", {}),
          "versions": {1: {"version": 1, "description": str(params.get("VersionDescription") or ""), "data": _lt_data(params), "create_time": _now()}}}
    m["launch_templates"][lt_id] = lt
    return _envelope("CreateLaunchTemplate", _lt_xml(lt).replace("<item>", "<launchTemplate>").replace("</item>", "</launchTemplate>"))


def _describe_launch_templates(store, params):
    m = _model(store)
    ids = [v for k, v in params.items() if k.startswith("LaunchTemplateId.")]
    names = [v for k, v in params.items() if k.startswith("LaunchTemplateName.")]
    rows = list(m["launch_templates"].values())
    if ids:
        rows = [lt for lt in rows if lt["id"] in ids]
    elif names:
        rows = [lt for lt in rows if lt["name"] in names]
    return _envelope("DescribeLaunchTemplates", f"<launchTemplates>{''.join(_lt_xml(lt) for lt in rows)}</launchTemplates>")


def _delete_launch_template(store, params):
    m = _model(store)
    lt_id = params.get("LaunchTemplateId")
    name = params.get("LaunchTemplateName")
    target = next((k for k, lt in m["launch_templates"].items() if (lt_id and k == lt_id) or (name and lt["name"] == name)), None)
    if target is None:
        raise VpcError("InvalidLaunchTemplateId.NotFound", "Launch template not found.")
    lt = m["launch_templates"].pop(target)
    return _envelope("DeleteLaunchTemplate", _lt_xml(lt).replace("<item>", "<launchTemplate>").replace("</item>", "</launchTemplate>"))


def _create_launch_template_version(store, params):
    m = _model(store)
    lt = _find_launch_template(m, params)
    source_version = params.get("SourceVersion")
    base_data = {}
    if source_version is not None:
        sv = lt["versions"].get(int(source_version))
        if sv is None:
            raise VpcError("InvalidLaunchTemplateId.VersionNotFound", f"Launch template version '{source_version}' is unknown.")
        base_data = dict(sv["data"])
    new_data = {**base_data, **_lt_data(params)}
    version_num = lt["latest_version"] + 1
    v = {"version": version_num, "description": str(params.get("VersionDescription") or ""), "data": new_data, "create_time": _now()}
    lt["versions"][version_num] = v
    lt["latest_version"] = version_num
    return _envelope("CreateLaunchTemplateVersion", _ltv_xml(lt, v).replace("<item>", "<launchTemplateVersion>").replace("</item>", "</launchTemplateVersion>"))


def _describe_launch_template_versions(store, params):
    m = _model(store)
    lt = _find_launch_template(m, params)
    versions = [lt["versions"][k] for k in sorted(lt["versions"])]
    wanted = [v for k, v in params.items() if k.startswith("LaunchTemplateVersion.")]
    if wanted:
        # real EC2 accepts the symbolic tokens $Latest / $Default as well as version numbers (endurance F500)
        sym = {"$Latest": str(lt["latest_version"]), "$Default": str(lt.get("default_version", 1))}
        wanted = [sym.get(w, w) for w in wanted]
        versions = [v for v in versions if str(v["version"]) in wanted]
    else:
        min_v, max_v = params.get("MinVersion"), params.get("MaxVersion")
        if min_v is not None:
            versions = [v for v in versions if v["version"] >= int(min_v)]
        if max_v is not None:
            versions = [v for v in versions if v["version"] <= int(max_v)]
    return _envelope("DescribeLaunchTemplateVersions", f"<launchTemplateVersionSet>{''.join(_ltv_xml(lt, v) for v in versions)}</launchTemplateVersionSet>")


def _modify_launch_template(store, params):
    m = _model(store)
    lt = _find_launch_template(m, params)
    default_version = params.get("DefaultVersion")
    if default_version is not None:
        v = int(default_version)
        if v not in lt["versions"]:
            raise VpcError("InvalidLaunchTemplateId.VersionNotFound", f"Launch template version '{default_version}' is unknown.")
        lt["default_version"] = v
    return _envelope("ModifyLaunchTemplate", _lt_xml(lt).replace("<item>", "<launchTemplate>").replace("</item>", "</launchTemplate>"))


# ── tags (generic, any resource) ────────────────────────────────────────
def _create_tags(store, params):
    m = _model(store)
    ids = [v for k, v in params.items() if k.startswith("ResourceId.")]
    tags = _parse_flat_tags(params)
    for rid in ids:
        res = _find_resource(m, rid)
        if res is None:
            raise VpcError("InvalidID", f"The ID '{rid}' is not valid.")
        res.setdefault("tags", {}).update(tags)
        if rid in m["instances"] and tags.get("Name"):
            res["name"] = tags["Name"]
    return _envelope("CreateTags", "<return>true</return>")


def _delete_tags(store, params):
    m = _model(store)
    ids = [v for k, v in params.items() if k.startswith("ResourceId.")]
    keys = [v for k, v in params.items() if k.startswith("Tag.") and k.endswith(".Key")]
    for rid in ids:
        res = _find_resource(m, rid)
        if res is None:
            continue
        tags = res.get("tags", {})
        for key in (keys or list(tags.keys())):
            tags.pop(key, None)
    return _envelope("DeleteTags", "<return>true</return>")


def _describe_tags(store, params):
    m = _model(store)
    rows = []
    for coll in _taggable_collections(m):
        for rid, res in coll.items():
            for k, v in (res.get("tags") or {}).items():
                rows.append((rid, k, v))
    items = "".join(f"<item><resourceId>{_xml_escape(rid)}</resourceId><key>{_xml_escape(k)}</key><value>{_xml_escape(v)}</value></item>" for rid, k, v in rows)
    return _envelope("DescribeTags", f"<tagSet>{items}</tagSet>")


# ── instance types / availability zones / EBS defaults ─────────────────
def _instance_type_xml(name: str, spec: dict, extra: str = "") -> str:
    return ("<item>"
            f"<instanceType>{_xml_escape(name)}</instanceType><currentGeneration>{str(spec.get('current_gen', True)).lower()}</currentGeneration>"
            f"<freeTierEligible>{str(spec['free_tier']).lower()}</freeTierEligible><bareMetal>false</bareMetal>"
            f"<hypervisor>{_xml_escape(spec['hypervisor'])}</hypervisor>"
            f"<vCpuInfo><defaultVCpus>{spec['vcpu']}</defaultVCpus></vCpuInfo>"
            f"<memoryInfo><sizeInMiB>{int(spec['mem'] * 1024)}</sizeInMiB></memoryInfo>"
            f"<instanceStorageInfo><encryptionSupport>unsupported</encryptionSupport></instanceStorageInfo>"
            f"<processorInfo><supportedArchitectures>{''.join(f'<item>{a}</item>' for a in spec['arch'])}</supportedArchitectures></processorInfo>"
            f"<networkInfo><networkPerformance>{_xml_escape(spec['net'])}</networkPerformance></networkInfo>"
            f"<ebsInfo><ebsOptimizedSupport>default</ebsOptimizedSupport></ebsInfo>"
            f"{extra}</item>")


def _check_instance_type_runs(itype: str) -> None:
    """Nano / Mesh: a size the substrate cannot run is refused with EC2's own `Unsupported` (400, not retried by SDKs)."""
    from core import compute_sizes as _cs
    if itype and not _cs.is_allowed("aws", itype):
        raise VpcError("Unsupported", f"Your requested instance type ({itype}) is not supported on this substrate. " + _cs.rejection("aws", itype), 400)


def _describe_instance_types(store, params):
    from core import compute_sizes as _cs
    types = [v for k, v in params.items() if k.startswith("InstanceType.")]
    ok = _cs.allowed_names("aws")          # None on an unrestricted appliance; the Nano / Mesh runnable set otherwise
    nano = _cs.lists_all()                 # Nano lists every type and flags the ones its VM cannot run (vyomiRunnable=false)
    rows = {k: v for k, v in _INSTANCE_TYPES.items() if (not types or k in types) and (ok is None or nano or k in ok)}
    sub = _cs.substrate()

    def _mark(k):
        if ok is None:
            return ""
        return f"<vyomiSubstrate>{sub}</vyomiSubstrate>" + (f"<vyomiRunnable>{str(k in ok).lower()}</vyomiRunnable>" if nano else "")
    if nano:      # the in-browser guest is 32-bit x86 (i386)
        rows = {k: (dict(v, arch=list(v["arch"]) + ["i386"]) if k in ok else v) for k, v in rows.items()}
    return _envelope("DescribeInstanceTypes", f"<instanceTypeSet>{''.join(_instance_type_xml(k, v, _mark(k)) for k, v in rows.items())}</instanceTypeSet>")


def _describe_availability_zones(store, params):
    items = "".join(f"<item><zoneName>{az}</zoneName><zoneId>{'use1-az' + str(i + 1)}</zoneId><state>available</state>"
                     f"<regionName>us-east-1</regionName></item>" for i, az in enumerate(_AZS))
    return _envelope("DescribeAvailabilityZones", f"<availabilityZoneInfo>{items}</availabilityZoneInfo>")


def _get_ebs_encryption_by_default(store, params):
    m = _model(store)
    return _envelope("GetEbsEncryptionByDefault", f"<ebsEncryptionByDefault>{str(m['account']['ebs_encryption_by_default']).lower()}</ebsEncryptionByDefault>")


def _set_ebs_encryption_by_default(store, params, enabled):
    m = _model(store)
    m["account"]["ebs_encryption_by_default"] = enabled
    action = "EnableEbsEncryptionByDefault" if enabled else "DisableEbsEncryptionByDefault"
    return _envelope(action, f"<ebsEncryptionByDefault>{str(enabled).lower()}</ebsEncryptionByDefault>")


def _get_ebs_default_kms_key_id(store, params):
    m = _model(store)
    return _envelope("GetEbsDefaultKmsKeyId", f"<kmsKeyId>{_xml_escape(m['account']['ebs_default_kms_key_id'])}</kmsKeyId>")


def _modify_ebs_default_kms_key_id(store, params):
    m = _model(store)
    m["account"]["ebs_default_kms_key_id"] = str(params.get("KmsKeyId") or "alias/aws/ebs")
    return _envelope("ModifyEbsDefaultKmsKeyId", f"<kmsKeyId>{_xml_escape(m['account']['ebs_default_kms_key_id'])}</kmsKeyId>")


def _reset_ebs_default_kms_key_id(store, params):
    m = _model(store)
    m["account"]["ebs_default_kms_key_id"] = "alias/aws/ebs"
    return _envelope("ResetEbsDefaultKmsKeyId", "<kmsKeyId>alias/aws/ebs</kmsKeyId>")


# ── Allowed AMIs (account setting, EC2 Settings > Allowed AMIs) ─────────────
def _allowed_images_xml(acct: dict) -> str:
    criteria = "".join(
        "<item><imageProviders>" + "".join(f"<item>{_xml_escape(p)}</item>" for p in c.get("providers", [])) + "</imageProviders></item>"
        for c in acct["allowed_images_criteria"])
    return (f"<allowedImagesSettingsState>{'enabled' if acct['allowed_images_enabled'] else 'disabled'}</allowedImagesSettingsState>"
            f"<imageCriteria>{criteria}</imageCriteria>")


def _get_allowed_images_settings(store, params):
    return _envelope("GetAllowedImagesSettings", _allowed_images_xml(_model(store)["account"]))


def _set_allowed_images_settings(store, params, enabled):
    acct = _model(store)["account"]
    acct["allowed_images_enabled"] = enabled
    action = "EnableAllowedImagesSettings" if enabled else "DisableAllowedImagesSettings"
    return _envelope(action, f"<allowedImagesSettingsState>{'enabled' if enabled else 'disabled'}</allowedImagesSettingsState>")


def _replace_image_criteria_in_allowed_images_settings(store, params):
    acct = _model(store)["account"]
    criteria = []
    i = 1
    while f"ImageCriteria.{i}.ImageProviders.1" in params or any(k.startswith(f"ImageCriteria.{i}.ImageProviders.") for k in params):
        providers = [v for k, v in params.items() if k.startswith(f"ImageCriteria.{i}.ImageProviders.")]
        if not providers:
            break
        criteria.append({"providers": providers})
        i += 1
    acct["allowed_images_criteria"] = criteria
    return _envelope("ReplaceImageCriteriaInAllowedImagesSettings", "<return>true</return>")


# ── EC2 Serial Console access (account setting) ─────────────────────────────
def _get_serial_console_access_status(store, params):
    enabled = _model(store)["account"]["serial_console_enabled"]
    return _envelope("GetSerialConsoleAccessStatus", f"<serialConsoleAccessEnabled>{str(enabled).lower()}</serialConsoleAccessEnabled>")


def _set_serial_console_access(store, params, enabled):
    _model(store)["account"]["serial_console_enabled"] = enabled
    action = "EnableSerialConsoleAccess" if enabled else "DisableSerialConsoleAccess"
    return _envelope(action, f"<serialConsoleAccessEnabled>{str(enabled).lower()}</serialConsoleAccessEnabled>")


# ── Default credit specification (account setting, per T-family) ────────────
def _get_default_credit_specification(store, params):
    family = str(_req(params, "InstanceFamily"))
    spec = _model(store)["account"]["default_credit_specification"].get(family, "standard")
    return _envelope("GetDefaultCreditSpecification",
                      f"<instanceFamilyCreditSpecification><instanceFamily>{_xml_escape(family)}</instanceFamily>"
                      f"<cpuCredits>{_xml_escape(spec)}</cpuCredits></instanceFamilyCreditSpecification>")


def _modify_default_credit_specification(store, params):
    family = str(_req(params, "InstanceFamily"))
    credits = str(_req(params, "CpuCredits"))
    _model(store)["account"]["default_credit_specification"][family] = credits
    return _envelope("ModifyDefaultCreditSpecification",
                      f"<instanceFamilyCreditSpecification><instanceFamily>{_xml_escape(family)}</instanceFamily>"
                      f"<cpuCredits>{_xml_escape(credits)}</cpuCredits></instanceFamilyCreditSpecification>")


# ── dispatch (EC2 Query protocol) ──────────────────────────────────────────
# ── Transit gateways (control plane + route-table semantics) ──────────────────────────
# Real state: gateways with a default association/propagation route table, VPC attachments,
# TGW route tables with static + PROPAGATED routes (a propagation copies the attached VPC's
# CIDRs into the table and follows later attach/detach), blackhole routes when an attachment
# disappears, one-association-per-attachment, dependency checks on delete. Packet forwarding
# through a TGW is not evaluated by the Reachability Analyzer (see aws.vpc.transit-gateway).
def _tg(m):
    return m.setdefault("tgws", {}), m.setdefault("tgw_attachments", {}), m.setdefault("tgw_rts", {})


def _now_utc():
    import datetime as _dt
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _x(tag, v):
    return f"<{tag}>{_xml_escape(str(v))}</{tag}>"


def _filters(params):
    out = {}
    for k, v in params.items():
        mm = re.match(r"Filter\.(\d+)\.Name$", k)
        if mm:
            out[v] = [params[kk] for kk in sorted(params) if kk.startswith(f"Filter.{mm.group(1)}.Value.")]
    return out


def _tg_ids(params, prefix):
    return [v for k, v in params.items() if k.startswith(prefix + ".")]


def _tgw_opts(tg):
    o = tg["options"]
    return ("<options>" + _x("amazonSideAsn", o["asn"]) + _x("autoAcceptSharedAttachments", o["auto_accept"])
            + _x("defaultRouteTableAssociation", o["def_assoc"]) + _x("defaultRouteTablePropagation", o["def_prop"])
            + _x("vpnEcmpSupport", o["vpn_ecmp"]) + _x("dnsSupport", o["dns"]) + _x("multicastSupport", o["multicast"])
            + (_x("associationDefaultRouteTableId", tg["assoc_rt"]) if tg.get("assoc_rt") else "")
            + (_x("propagationDefaultRouteTableId", tg["prop_rt"]) if tg.get("prop_rt") else "") + "</options>")


def _tgw_xml(tg):
    return ("<item>" + _x("transitGatewayId", tg["id"]) + _x("transitGatewayArn", f"arn:aws:ec2:us-east-1:{OWNER_ID}:transit-gateway/{tg['id']}")
            + _x("state", tg["state"]) + _x("ownerId", OWNER_ID) + _x("description", tg.get("description", ""))
            + _x("creationTime", tg["created"]) + _tgw_opts(tg) + _tags_xml(tg.get("tags", {})) + "</item>")


def _att_xml(a, tgws):
    return ("<item>" + _x("transitGatewayAttachmentId", a["id"]) + _x("transitGatewayId", a["tgw_id"])
            + _x("transitGatewayOwnerId", OWNER_ID) + _x("resourceOwnerId", OWNER_ID) + _x("resourceType", a["resource_type"])
            + _x("resourceId", a["resource_id"]) + _x("state", a["state"])
            + ("<association>" + _x("transitGatewayRouteTableId", a["assoc_rt"]) + _x("state", "associated") + "</association>" if a.get("assoc_rt") else "")
            + _x("creationTime", a["created"]) + _tags_xml(a.get("tags", {})) + "</item>")


def _vpc_att_xml(a):
    return ("<item>" + _x("transitGatewayAttachmentId", a["id"]) + _x("transitGatewayId", a["tgw_id"]) + _x("vpcId", a["resource_id"])
            + _x("vpcOwnerId", OWNER_ID) + _x("state", a["state"])
            + "<subnetIds>" + "".join(f"<item>{_xml_escape(x)}</item>" for x in a["subnet_ids"]) + "</subnetIds>"
            + _x("creationTime", a["created"]) + "<options>" + _x("dnsSupport", "enable") + _x("ipv6Support", "disable")
            + _x("applianceModeSupport", a.get("appliance_mode", "disable")) + "</options>" + _tags_xml(a.get("tags", {})) + "</item>")


def _rt_tg_xml(rt):
    return ("<item>" + _x("transitGatewayRouteTableId", rt["id"]) + _x("transitGatewayId", rt["tgw_id"]) + _x("state", "available")
            + _x("defaultAssociationRouteTable", str(rt["def_assoc"]).lower()) + _x("defaultPropagationRouteTable", str(rt["def_prop"]).lower())
            + _x("creationTime", rt["created"]) + _tags_xml(rt.get("tags", {})) + "</item>")


def _tgw_route_xml(r):
    atts = ""
    if r.get("attachment_id"):
        atts = ("<transitGatewayAttachments><item>" + _x("resourceId", r.get("resource_id", "")) + _x("transitGatewayAttachmentId", r["attachment_id"])
                + _x("resourceType", "vpc") + "</item></transitGatewayAttachments>")
    return "<item>" + _x("destinationCidrBlock", r["cidr"]) + atts + _x("type", r["type"]) + _x("state", r["state"]) + "</item>"


def _need_tgw(m, tid):
    tgws, _, _ = _tg(m)
    if tid not in tgws or tgws[tid]["state"] == "deleted":
        raise VpcError("InvalidTransitGatewayID.NotFound", f"The transit gateway ID '{tid}' does not exist.")
    return tgws[tid]


def _need_tgw_rt(m, rid):
    _, _, rts = _tg(m)
    if rid not in rts:
        raise VpcError("InvalidRouteTableID.NotFound", f"The transit gateway route table '{rid}' does not exist.")
    return rts[rid]


def _need_att(m, aid):
    _, atts, _ = _tg(m)
    if aid not in atts:
        raise VpcError("InvalidTransitGatewayAttachmentID.NotFound", f"The transit gateway attachment '{aid}' does not exist.")
    return atts[aid]


def _att_cidrs(m, att):
    v = m["vpcs"].get(att["resource_id"])
    return ([v["cidr"]] + list(v.get("secondary_cidrs", []))) if v else []


def _propagate(m, rt, att):
    """Copy the attached VPC's CIDRs into rt as propagated routes (a static route for the same CIDR wins)."""
    rt["propagations"][att["id"]] = "enabled"
    for c in _att_cidrs(m, att):
        if not any(r["cidr"] == c and r["type"] == "static" for r in rt["routes"]) and not any(r["cidr"] == c and r.get("attachment_id") == att["id"] for r in rt["routes"]):
            rt["routes"].append({"cidr": c, "type": "propagated", "state": "active", "attachment_id": att["id"], "resource_id": att["resource_id"]})


def _unpropagate(rt, att_id):
    rt["propagations"].pop(att_id, None)
    rt["routes"] = [r for r in rt["routes"] if not (r["type"] == "propagated" and r.get("attachment_id") == att_id)]


def _new_tgw_rt(m, tgw_id, def_assoc=False, def_prop=False, tags=None):
    _, _, rts = _tg(m)
    rid = _rid("tgw-rtb", 17)
    rts[rid] = {"id": rid, "tgw_id": tgw_id, "def_assoc": def_assoc, "def_prop": def_prop, "created": _now_utc(),
                "routes": [], "associations": {}, "propagations": {}, "tags": tags or {}}
    return rts[rid]


def _create_transit_gateway(store, params):
    m = _model(store)
    tgws, _, _ = _tg(m)
    asn = int(params.get("Options.AmazonSideAsn") or 64512)
    if not (64512 <= asn <= 65534 or 4200000000 <= asn <= 4294967294 or 1 <= asn <= 2147483647) or asn in (7224, 9059, 10124, 17943, 24940, 16509):
        raise VpcError("InvalidParameterValue", f"Value ({asn}) for parameter AmazonSideAsn is invalid.")
    def flag(k, d="enable"):
        v = str(params.get(f"Options.{k}") or d).lower()
        if v not in ("enable", "disable"):
            raise VpcError("InvalidParameterValue", f"Value ({v}) for parameter {k} is invalid. Must be enable or disable.")
        return v
    tid = _rid("tgw", 17)
    tg = {"id": tid, "state": "available", "description": str(params.get("Description") or ""), "created": _now_utc(),
          "options": {"asn": asn, "auto_accept": flag("AutoAcceptSharedAttachments", "disable"), "def_assoc": flag("DefaultRouteTableAssociation"),
                      "def_prop": flag("DefaultRouteTablePropagation"), "vpn_ecmp": flag("VpnEcmpSupport"), "dns": flag("DnsSupport"),
                      "multicast": flag("MulticastSupport", "disable")},
          "tags": _parse_tag_specifications(params).get("transit-gateway", {}), "assoc_rt": "", "prop_rt": ""}
    tgws[tid] = tg
    o = tg["options"]
    if o["def_assoc"] == "enable" or o["def_prop"] == "enable":
        rt = _new_tgw_rt(m, tid, o["def_assoc"] == "enable", o["def_prop"] == "enable")
        if o["def_assoc"] == "enable":
            tg["assoc_rt"] = rt["id"]
        if o["def_prop"] == "enable":
            tg["prop_rt"] = rt["id"]
    return _envelope("CreateTransitGateway", "<transitGateway>" + _tgw_xml(tg)[len("<item>"):-len("</item>")] + "</transitGateway>")


def _describe_transit_gateways(store, params):
    m = _model(store)
    tgws, _, _ = _tg(m)
    ids = _tg_ids(params, "TransitGatewayIds")
    rows = [t for t in tgws.values() if (not ids or t["id"] in ids)]
    f = _filters(params)
    if "state" in f:
        rows = [t for t in rows if t["state"] in f["state"]]
    if "transit-gateway-id" in f:
        rows = [t for t in rows if t["id"] in f["transit-gateway-id"]]
    for tid in ids:
        if tid not in tgws:
            raise VpcError("InvalidTransitGatewayID.NotFound", f"The transit gateway ID '{tid}' does not exist.")
    return _envelope("DescribeTransitGateways", "<transitGatewaySet>" + "".join(_tgw_xml(t) for t in rows) + "</transitGatewaySet>")


def _modify_transit_gateway(store, params):
    m = _model(store)
    tg = _need_tgw(m, str(params.get("TransitGatewayId", "")))
    if "Description" in params:
        tg["description"] = str(params["Description"])
    for k, ok in (("AutoAcceptSharedAttachments", "auto_accept"), ("DefaultRouteTableAssociation", "def_assoc"),
                  ("DefaultRouteTablePropagation", "def_prop"), ("VpnEcmpSupport", "vpn_ecmp"), ("DnsSupport", "dns")):
        v = params.get(f"Options.{k}")
        if v:
            if v not in ("enable", "disable"):
                raise VpcError("InvalidParameterValue", f"Value ({v}) for parameter {k} is invalid.")
            tg["options"][ok] = v
    for k, key in (("Options.AssociationDefaultRouteTableId", "assoc_rt"), ("Options.PropagationDefaultRouteTableId", "prop_rt")):
        if params.get(k):
            rt = _need_tgw_rt(m, str(params[k]))
            if rt["tgw_id"] != tg["id"]:
                raise VpcError("InvalidParameterValue", "The route table belongs to another transit gateway.")
            tg[key] = rt["id"]
    return _envelope("ModifyTransitGateway", "<transitGateway>" + _tgw_xml(tg)[len("<item>"):-len("</item>")] + "</transitGateway>")


def _delete_transit_gateway(store, params):
    m = _model(store)
    tg = _need_tgw(m, str(params.get("TransitGatewayId", "")))
    tgws, atts, rts = _tg(m)
    if any(a["tgw_id"] == tg["id"] for a in atts.values()):
        raise VpcError("IncorrectState", f"Transit gateway {tg['id']} has attachments and cannot be deleted.")
    for rid in [r for r, rt in rts.items() if rt["tgw_id"] == tg["id"]]:
        rts.pop(rid)
    tgws.pop(tg["id"])
    tg["state"] = "deleted"
    return _envelope("DeleteTransitGateway", "<transitGateway>" + _tgw_xml(tg)[len("<item>"):-len("</item>")] + "</transitGateway>")


def _create_tgw_vpc_attachment(store, params):
    m = _model(store)
    tg = _need_tgw(m, str(params.get("TransitGatewayId", "")))
    _, atts, rts = _tg(m)
    vpc_id = str(params.get("VpcId", ""))
    if vpc_id not in m["vpcs"]:
        raise VpcError("InvalidVpcID.NotFound", f"VPC {vpc_id} not found.")
    subnet_ids = _tg_ids(params, "SubnetIds")
    if not subnet_ids:
        raise VpcError("MissingParameter", "The request must contain the parameter SubnetIds.")
    azs = set()
    for sid in subnet_ids:
        sn = m["subnets"].get(sid)
        if sn is None or sn["vpc_id"] != vpc_id:
            raise VpcError("InvalidSubnetID.NotFound", f"The subnet ID '{sid}' does not exist in {vpc_id}.")
        if sn.get("az") in azs:
            raise VpcError("DuplicateSubnetsInSameZone", "Only one subnet per Availability Zone can be attached.")
        azs.add(sn.get("az"))
    if any(a["tgw_id"] == tg["id"] and a["resource_id"] == vpc_id for a in atts.values()):
        raise VpcError("DuplicateTransitGatewayAttachment", f"{vpc_id} is already attached to {tg['id']}.")
    aid = _rid("tgw-attach", 17)
    att = {"id": aid, "tgw_id": tg["id"], "resource_type": "vpc", "resource_id": vpc_id, "subnet_ids": subnet_ids, "state": "available",
           "assoc_rt": "", "created": _now_utc(), "tags": _parse_tag_specifications(params).get("transit-gateway-attachment", {}),
           "appliance_mode": str(params.get("Options.ApplianceModeSupport") or "disable")}
    atts[aid] = att
    if tg["options"]["def_assoc"] == "enable" and tg.get("assoc_rt") in rts:
        att["assoc_rt"] = tg["assoc_rt"]
        rts[tg["assoc_rt"]]["associations"][aid] = "associated"
    if tg["options"]["def_prop"] == "enable" and tg.get("prop_rt") in rts:
        _propagate(m, rts[tg["prop_rt"]], att)
    return _envelope("CreateTransitGatewayVpcAttachment", "<transitGatewayVpcAttachment>" + _vpc_att_xml(att)[len("<item>"):-len("</item>")] + "</transitGatewayVpcAttachment>")


def _describe_tgw_vpc_attachments(store, params):
    m = _model(store)
    _, atts, _ = _tg(m)
    ids = _tg_ids(params, "TransitGatewayAttachmentIds")
    f = _filters(params)
    rows = [a for a in atts.values() if a["resource_type"] == "vpc" and (not ids or a["id"] in ids)
            and (not f.get("transit-gateway-id") or a["tgw_id"] in f["transit-gateway-id"])
            and (not f.get("vpc-id") or a["resource_id"] in f["vpc-id"])]
    return _envelope("DescribeTransitGatewayVpcAttachments", "<transitGatewayVpcAttachments>" + "".join(_vpc_att_xml(a) for a in rows) + "</transitGatewayVpcAttachments>")


def _describe_tgw_attachments(store, params):
    m = _model(store)
    tgws, atts, _ = _tg(m)
    ids = _tg_ids(params, "TransitGatewayAttachmentIds")
    f = _filters(params)
    rows = [a for a in atts.values() if (not ids or a["id"] in ids)
            and (not f.get("transit-gateway-id") or a["tgw_id"] in f["transit-gateway-id"])
            and (not f.get("resource-id") or a["resource_id"] in f["resource-id"])
            and (not f.get("resource-type") or a["resource_type"] in f["resource-type"])
            and (not f.get("state") or a["state"] in f["state"])]
    return _envelope("DescribeTransitGatewayAttachments", "<transitGatewayAttachments>" + "".join(_att_xml(a, tgws) for a in rows) + "</transitGatewayAttachments>")


def _delete_tgw_vpc_attachment(store, params):
    m = _model(store)
    att = _need_att(m, str(params.get("TransitGatewayAttachmentId", "")))
    _, atts, rts = _tg(m)
    for rt in rts.values():
        rt["associations"].pop(att["id"], None)
        _unpropagate(rt, att["id"])
        for r in rt["routes"]:
            if r.get("attachment_id") == att["id"]:
                r["state"] = "blackhole"
    atts.pop(att["id"])
    att["state"] = "deleted"
    return _envelope("DeleteTransitGatewayVpcAttachment", "<transitGatewayVpcAttachment>" + _vpc_att_xml(att)[len("<item>"):-len("</item>")] + "</transitGatewayVpcAttachment>")


def _modify_tgw_vpc_attachment(store, params):
    m = _model(store)
    att = _need_att(m, str(params.get("TransitGatewayAttachmentId", "")))
    add, rem = _tg_ids(params, "AddSubnetIds"), _tg_ids(params, "RemoveSubnetIds")
    for sid in add:
        sn = m["subnets"].get(sid)
        if sn is None or sn["vpc_id"] != att["resource_id"]:
            raise VpcError("InvalidSubnetID.NotFound", f"The subnet ID '{sid}' does not exist in {att['resource_id']}.")
    ids = [x for x in att["subnet_ids"] if x not in rem] + [x for x in add if x not in att["subnet_ids"]]
    if not ids:
        raise VpcError("InvalidParameterValue", "An attachment must keep at least one subnet.")
    att["subnet_ids"] = ids
    if params.get("Options.ApplianceModeSupport"):
        att["appliance_mode"] = str(params["Options.ApplianceModeSupport"])
    return _envelope("ModifyTransitGatewayVpcAttachment", "<transitGatewayVpcAttachment>" + _vpc_att_xml(att)[len("<item>"):-len("</item>")] + "</transitGatewayVpcAttachment>")


def _create_tgw_route_table(store, params):
    m = _model(store)
    tg = _need_tgw(m, str(params.get("TransitGatewayId", "")))
    rt = _new_tgw_rt(m, tg["id"], tags=_parse_tag_specifications(params).get("transit-gateway-route-table", {}))
    return _envelope("CreateTransitGatewayRouteTable", "<transitGatewayRouteTable>" + _rt_tg_xml(rt)[len("<item>"):-len("</item>")] + "</transitGatewayRouteTable>")


def _describe_tgw_route_tables(store, params):
    m = _model(store)
    _, _, rts = _tg(m)
    ids = _tg_ids(params, "TransitGatewayRouteTableIds")
    f = _filters(params)
    rows = [r for r in rts.values() if (not ids or r["id"] in ids) and (not f.get("transit-gateway-id") or r["tgw_id"] in f["transit-gateway-id"])]
    return _envelope("DescribeTransitGatewayRouteTables", "<transitGatewayRouteTables>" + "".join(_rt_tg_xml(r) for r in rows) + "</transitGatewayRouteTables>")


def _delete_tgw_route_table(store, params):
    m = _model(store)
    rt = _need_tgw_rt(m, str(params.get("TransitGatewayRouteTableId", "")))
    tgws, _, rts = _tg(m)
    if rt["associations"]:
        raise VpcError("IncorrectState", f"Transit gateway route table {rt['id']} has associations and cannot be deleted.")
    for tg in tgws.values():
        if rt["id"] in (tg.get("assoc_rt"), tg.get("prop_rt")):
            tg["assoc_rt" if tg.get("assoc_rt") == rt["id"] else "prop_rt"] = ""
    rts.pop(rt["id"])
    return _envelope("DeleteTransitGatewayRouteTable", "<transitGatewayRouteTable>" + _rt_tg_xml(rt)[len("<item>"):-len("</item>")] + "</transitGatewayRouteTable>")


def _create_tgw_route(store, params):
    m = _model(store)
    rt = _need_tgw_rt(m, str(params.get("TransitGatewayRouteTableId", "")))
    cidr = str(params.get("DestinationCidrBlock", ""))
    try:
        ipaddress.ip_network(cidr, strict=False)
    except ValueError:
        raise VpcError("InvalidParameterValue", f"Value ({cidr}) for parameter destinationCidrBlock is invalid.")
    blackhole = str(params.get("Blackhole", "")).lower() == "true"
    aid = str(params.get("TransitGatewayAttachmentId", ""))
    if blackhole == bool(aid):
        raise VpcError("InvalidParameterCombination", "Specify exactly one of TransitGatewayAttachmentId or Blackhole=true.")
    att = None
    if aid:
        att = _need_att(m, aid)
        if att["tgw_id"] != rt["tgw_id"]:
            raise VpcError("InvalidParameterValue", "The attachment belongs to another transit gateway.")
    if any(r["cidr"] == cidr and r["type"] == "static" for r in rt["routes"]):
        raise VpcError("TransitGatewayRouteAlreadyExists", f"The route {cidr} already exists in {rt['id']}.")
    rt["routes"] = [r for r in rt["routes"] if not (r["cidr"] == cidr and r["type"] == "propagated")]   # static beats propagated
    route = {"cidr": cidr, "type": "static", "state": "blackhole" if blackhole else "active", "attachment_id": aid, "resource_id": att["resource_id"] if att else ""}
    rt["routes"].append(route)
    return _envelope("CreateTransitGatewayRoute", "<route>" + _tgw_route_xml(route)[len("<item>"):-len("</item>")] + "</route>")


def _delete_tgw_route(store, params):
    m = _model(store)
    rt = _need_tgw_rt(m, str(params.get("TransitGatewayRouteTableId", "")))
    cidr = str(params.get("DestinationCidrBlock", ""))
    r = next((x for x in rt["routes"] if x["cidr"] == cidr and x["type"] == "static"), None)
    if r is None:
        raise VpcError("InvalidRoute.NotFound", f"The static route {cidr} does not exist in {rt['id']}.")
    rt["routes"].remove(r)
    # a propagation that was shadowed by the static route re-appears
    for aid in list(rt["propagations"]):
        att = m["tgw_attachments"].get(aid)
        if att:
            _propagate(m, rt, att)
    return _envelope("DeleteTransitGatewayRoute", "<route>" + _tgw_route_xml(r)[len("<item>"):-len("</item>")] + "</route>")


def _search_tgw_routes(store, params):
    m = _model(store)
    rt = _need_tgw_rt(m, str(params.get("TransitGatewayRouteTableId", "")))
    f = _filters(params)
    rows = rt["routes"]
    for key, field in (("type", "type"), ("state", "state"), ("attachment.transit-gateway-attachment-id", "attachment_id"),
                       ("attachment.resource-id", "resource_id")):
        if key in f:
            rows = [r for r in rows if r.get(field) in f[key]]
    for key in ("route-search.exact-match", "route-search.subnet-of-match", "route-search.supernet-of-match"):
        if key in f:
            q = ipaddress.ip_network(f[key][0], strict=False)
            ck = {"route-search.exact-match": lambda n: n == q, "route-search.subnet-of-match": lambda n: n.subnet_of(q) if n.version == q.version else False,
                  "route-search.supernet-of-match": lambda n: q.subnet_of(n) if n.version == q.version else False}[key]
            rows = [r for r in rows if ck(ipaddress.ip_network(r["cidr"], strict=False))]
    mx = int(params.get("MaxResults") or 1000)
    return _envelope("SearchTransitGatewayRoutes", "<routeSet>" + "".join(_tgw_route_xml(r) for r in rows[:mx]) + f"</routeSet><additionalRoutesAvailable>{'true' if len(rows) > mx else 'false'}</additionalRoutesAvailable>")


def _assoc_tgw_rt(store, params):
    m = _model(store)
    rt = _need_tgw_rt(m, str(params.get("TransitGatewayRouteTableId", "")))
    att = _need_att(m, str(params.get("TransitGatewayAttachmentId", "")))
    if att["tgw_id"] != rt["tgw_id"]:
        raise VpcError("InvalidParameterValue", "The attachment and route table belong to different transit gateways.")
    if att.get("assoc_rt"):
        raise VpcError("Resource.AlreadyAssociated", f"{att['id']} is already associated with {att['assoc_rt']}.")
    att["assoc_rt"] = rt["id"]
    rt["associations"][att["id"]] = "associated"
    return _envelope("AssociateTransitGatewayRouteTable", "<association>" + _x("transitGatewayRouteTableId", rt["id"]) + _x("transitGatewayAttachmentId", att["id"])
                     + _x("resourceId", att["resource_id"]) + _x("resourceType", att["resource_type"]) + _x("state", "associated") + "</association>")


def _disassoc_tgw_rt(store, params):
    m = _model(store)
    rt = _need_tgw_rt(m, str(params.get("TransitGatewayRouteTableId", "")))
    att = _need_att(m, str(params.get("TransitGatewayAttachmentId", "")))
    if att.get("assoc_rt") != rt["id"]:
        raise VpcError("InvalidAssociation.NotFound", f"{att['id']} is not associated with {rt['id']}.")
    att["assoc_rt"] = ""
    rt["associations"].pop(att["id"], None)
    return _envelope("DisassociateTransitGatewayRouteTable", "<association>" + _x("transitGatewayRouteTableId", rt["id"]) + _x("transitGatewayAttachmentId", att["id"])
                     + _x("resourceId", att["resource_id"]) + _x("resourceType", att["resource_type"]) + _x("state", "disassociated") + "</association>")


def _enable_tgw_prop(store, params):
    m = _model(store)
    rt = _need_tgw_rt(m, str(params.get("TransitGatewayRouteTableId", "")))
    att = _need_att(m, str(params.get("TransitGatewayAttachmentId", "")))
    if att["tgw_id"] != rt["tgw_id"]:
        raise VpcError("InvalidParameterValue", "The attachment and route table belong to different transit gateways.")
    if att["id"] in rt["propagations"]:
        raise VpcError("TransitGatewayRouteTablePropagation.Duplicate", f"{att['id']} already propagates to {rt['id']}.")
    _propagate(m, rt, att)
    return _envelope("EnableTransitGatewayRouteTablePropagation", "<propagation>" + _x("transitGatewayAttachmentId", att["id"]) + _x("resourceId", att["resource_id"])
                     + _x("resourceType", att["resource_type"]) + _x("transitGatewayRouteTableId", rt["id"]) + _x("state", "enabled") + "</propagation>")


def _disable_tgw_prop(store, params):
    m = _model(store)
    rt = _need_tgw_rt(m, str(params.get("TransitGatewayRouteTableId", "")))
    att = _need_att(m, str(params.get("TransitGatewayAttachmentId", "")))
    if att["id"] not in rt["propagations"]:
        raise VpcError("TransitGatewayRouteTablePropagation.NotFound", f"{att['id']} does not propagate to {rt['id']}.")
    _unpropagate(rt, att["id"])
    return _envelope("DisableTransitGatewayRouteTablePropagation", "<propagation>" + _x("transitGatewayAttachmentId", att["id"]) + _x("resourceId", att["resource_id"])
                     + _x("resourceType", att["resource_type"]) + _x("transitGatewayRouteTableId", rt["id"]) + _x("state", "disabled") + "</propagation>")


def _get_tgw_rt_assocs(store, params):
    m = _model(store)
    rt = _need_tgw_rt(m, str(params.get("TransitGatewayRouteTableId", "")))
    items = "".join("<item>" + _x("transitGatewayAttachmentId", a) + _x("resourceId", m["tgw_attachments"][a]["resource_id"]) + _x("resourceType", "vpc") + _x("state", st) + "</item>"
                    for a, st in rt["associations"].items() if a in m["tgw_attachments"])
    return _envelope("GetTransitGatewayRouteTableAssociations", f"<associations>{items}</associations>")


def _get_tgw_rt_props(store, params):
    m = _model(store)
    rt = _need_tgw_rt(m, str(params.get("TransitGatewayRouteTableId", "")))
    items = "".join("<item>" + _x("transitGatewayAttachmentId", a) + _x("resourceId", m["tgw_attachments"][a]["resource_id"]) + _x("resourceType", "vpc") + _x("state", st) + "</item>"
                    for a, st in rt["propagations"].items() if a in m["tgw_attachments"])
    return _envelope("GetTransitGatewayRouteTablePropagations", f"<transitGatewayRouteTablePropagations>{items}</transitGatewayRouteTablePropagations>")


_TGW_OPS = {
    "CreateTransitGateway": _create_transit_gateway, "DescribeTransitGateways": _describe_transit_gateways,
    "ModifyTransitGateway": _modify_transit_gateway, "DeleteTransitGateway": _delete_transit_gateway,
    "CreateTransitGatewayVpcAttachment": _create_tgw_vpc_attachment, "DescribeTransitGatewayVpcAttachments": _describe_tgw_vpc_attachments,
    "DescribeTransitGatewayAttachments": _describe_tgw_attachments, "DeleteTransitGatewayVpcAttachment": _delete_tgw_vpc_attachment,
    "ModifyTransitGatewayVpcAttachment": _modify_tgw_vpc_attachment,
    "CreateTransitGatewayRouteTable": _create_tgw_route_table, "DescribeTransitGatewayRouteTables": _describe_tgw_route_tables,
    "DeleteTransitGatewayRouteTable": _delete_tgw_route_table,
    "CreateTransitGatewayRoute": _create_tgw_route, "DeleteTransitGatewayRoute": _delete_tgw_route,
    "SearchTransitGatewayRoutes": _search_tgw_routes,
    "AssociateTransitGatewayRouteTable": _assoc_tgw_rt, "DisassociateTransitGatewayRouteTable": _disassoc_tgw_rt,
    "EnableTransitGatewayRouteTablePropagation": _enable_tgw_prop, "DisableTransitGatewayRouteTablePropagation": _disable_tgw_prop,
    "GetTransitGatewayRouteTableAssociations": _get_tgw_rt_assocs, "GetTransitGatewayRouteTablePropagations": _get_tgw_rt_props,
}


_OPS = {
    "CreateVpc": _create_vpc, "CreateSubnet": _create_subnet,
    "CreateSecurityGroup": _create_security_group,
    "AuthorizeSecurityGroupIngress": lambda s, p: _authorize(s, p, "ingress"),
    "AuthorizeSecurityGroupEgress": lambda s, p: _authorize(s, p, "egress"),
    "DescribeSecurityGroupRules": _describe_security_group_rules,
    "ModifySecurityGroupRules": _modify_security_group_rules,
    "UpdateSecurityGroupRuleDescriptionsIngress": lambda s, p: _update_sg_rule_descriptions(s, p, "ingress"),
    "UpdateSecurityGroupRuleDescriptionsEgress": lambda s, p: _update_sg_rule_descriptions(s, p, "egress"),
    "RevokeSecurityGroupIngress": lambda s, p: _revoke(s, p, "ingress"),
    "RevokeSecurityGroupEgress": lambda s, p: _revoke(s, p, "egress"),
    "DescribeSecurityGroups": _describe_security_groups,
    "DeleteSecurityGroup": _delete_security_group,
    "CreateInternetGateway": _create_internet_gateway,
    "DescribeInternetGateways": _describe_internet_gateways,
    "AttachInternetGateway": _attach_internet_gateway,
    "DetachInternetGateway": _detach_internet_gateway,
    "DeleteInternetGateway": _delete_internet_gateway,
    "CreateRoute": _create_route, "DeleteRoute": _delete_route,
    "DescribeVpcs": _describe_vpcs, "DeleteVpc": _delete_vpc,
    "ModifyVpcAttribute": _modify_vpc_attribute, "DescribeVpcAttribute": _describe_vpc_attribute,
    "DescribeSubnets": _describe_subnets, "DeleteSubnet": _delete_subnet,
    "CreateSubnetCidrReservation": _create_subnet_cidr_reservation,
    "GetSubnetCidrReservations": _get_subnet_cidr_reservations,
    "DeleteSubnetCidrReservation": _delete_subnet_cidr_reservation,
    "CreateRouteTable": _create_route_table, "DescribeRouteTables": _describe_route_tables,
    "DeleteRouteTable": _delete_route_table,
    "AssociateRouteTable": _associate_route_table, "DisassociateRouteTable": _disassociate_route_table,
    "ReplaceRouteTableAssociation": _replace_route_table_association,
    "CreateNetworkAcl": _create_network_acl, "DescribeNetworkAcls": _describe_network_acls,
    "DeleteNetworkAcl": _delete_network_acl,
    "CreateNetworkAclEntry": _create_network_acl_entry,
    "DeleteNetworkAclEntry": _delete_network_acl_entry,
    "AssociateNetworkAcl": _associate_network_acl,
    "ReplaceNetworkAclAssociation": _replace_network_acl_association,
    "CreateNatGateway": _create_nat_gateway, "DescribeNatGateways": _describe_nat_gateways,
    "DeleteNatGateway": _delete_nat_gateway,
    "CreateEgressOnlyInternetGateway": _create_egress_only_internet_gateway,
    "DescribeEgressOnlyInternetGateways": _describe_egress_only_internet_gateways,
    "DeleteEgressOnlyInternetGateway": _delete_egress_only_internet_gateway,
    "CreateDhcpOptions": _create_dhcp_options, "DescribeDhcpOptions": _describe_dhcp_options,
    "DeleteDhcpOptions": _delete_dhcp_options, "AssociateDhcpOptions": _associate_dhcp_options,
    "DescribeVpcDnsResolution": _describe_vpc_dns_resolution,
    "CreateManagedPrefixList": _create_managed_prefix_list,
    "DescribeManagedPrefixLists": _describe_managed_prefix_lists,
    "DeleteManagedPrefixList": _delete_managed_prefix_list,
    "GetManagedPrefixListEntries": _get_managed_prefix_list_entries,
    "ModifyManagedPrefixList": _modify_managed_prefix_list,
    "CreateVpcPeeringConnection": _create_vpc_peering_connection,
    "DescribeVpcPeeringConnections": _describe_vpc_peering_connections,
    "AcceptVpcPeeringConnection": _accept_vpc_peering_connection,
    "DeleteVpcPeeringConnection": _delete_vpc_peering_connection,
    "CreateRouteServer": _create_route_server, "DescribeRouteServers": _describe_route_servers,
    "DeleteRouteServer": _delete_route_server,
    "AnalyzeReachability": _analyze_reachability_action,
    "CreateFlowLogs": _create_flow_logs, "DescribeFlowLogs": _describe_flow_logs, "DeleteFlowLogs": _delete_flow_logs,
    # instances
    "RunInstances": _run_instances, "DescribeInstances": _describe_instances,
    "StartInstances": lambda s, p: _instance_state_change(s, p, "start", "running"),
    "StopInstances": lambda s, p: _instance_state_change(s, p, "stop", "stopped"),
    "TerminateInstances": lambda s, p: _instance_state_change(s, p, "terminate", "terminated"),
    "RebootInstances": _reboot_instances,
    "ModifyInstanceAttribute": _modify_instance_attribute,
    "ModifySubnetAttribute": _modify_subnet_attribute,
    "CreateNetworkInsightsPath": _create_network_insights_path,
    "DescribeNetworkInsightsPaths": _describe_network_insights_paths,
    "DeleteNetworkInsightsPath": _delete_network_insights_path,
    "StartNetworkInsightsAnalysis": _start_network_insights_analysis,
    "DescribeNetworkInsightsAnalyses": _describe_network_insights_analyses,
    "DeleteNetworkInsightsAnalysis": _delete_network_insights_analysis,
    "ModifyNetworkInterfaceAttribute": _modify_network_interface_attribute,
    "MonitorInstances": lambda s, p: _monitor_instances(s, p, True),
    "UnmonitorInstances": lambda s, p: _monitor_instances(s, p, False),
    "DescribeInstanceTypes": _describe_instance_types,
    "DescribeAvailabilityZones": _describe_availability_zones,
    "DescribeInstanceStatus": _describe_instance_status,
    # AMIs
    "CreateImage": _create_image, "DescribeImages": _describe_images,
    "DeregisterImage": _deregister_image, "CopyImage": _copy_image,
    "ModifyImageAttribute": _modify_image_attribute,
    # volumes & snapshots
    "CreateVolume": _create_volume, "DescribeVolumes": _describe_volumes,
    "AttachVolume": _attach_volume, "DetachVolume": _detach_volume,
    "DeleteVolume": _delete_volume, "ModifyVolume": _modify_volume,
    "CreateSnapshot": _create_snapshot, "DescribeSnapshots": _describe_snapshots,
    "DeleteSnapshot": _delete_snapshot, "CopySnapshot": _copy_snapshot,
    # key pairs
    "CreateKeyPair": _create_key_pair, "ImportKeyPair": _import_key_pair,
    "DescribeKeyPairs": _describe_key_pairs, "DeleteKeyPair": _delete_key_pair,
    # elastic IPs
    "AllocateAddress": _allocate_address, "DescribeAddresses": _describe_addresses,
    "AssociateAddress": _associate_address, "DisassociateAddress": _disassociate_address,
    "ReleaseAddress": _release_address,
    # network interfaces
    "CreateNetworkInterface": _create_network_interface, "DescribeNetworkInterfaces": _describe_network_interfaces,
    "DeleteNetworkInterface": _delete_network_interface, "AttachNetworkInterface": _attach_network_interface,
    "DetachNetworkInterface": _detach_network_interface,
    # placement groups
    "CreatePlacementGroup": _create_placement_group, "DescribePlacementGroups": _describe_placement_groups,
    "DeletePlacementGroup": _delete_placement_group,
    # launch templates
    "CreateLaunchTemplate": _create_launch_template, "DescribeLaunchTemplates": _describe_launch_templates,
    "DeleteLaunchTemplate": _delete_launch_template,
    "CreateLaunchTemplateVersion": _create_launch_template_version,
    "DescribeLaunchTemplateVersions": _describe_launch_template_versions,
    "ModifyLaunchTemplate": _modify_launch_template,
    # tags
    "CreateTags": _create_tags, "DeleteTags": _delete_tags, "DescribeTags": _describe_tags,
    # EBS account defaults
    "GetEbsEncryptionByDefault": _get_ebs_encryption_by_default,
    "EnableEbsEncryptionByDefault": lambda s, p: _set_ebs_encryption_by_default(s, p, True),
    "DisableEbsEncryptionByDefault": lambda s, p: _set_ebs_encryption_by_default(s, p, False),
    "GetEbsDefaultKmsKeyId": _get_ebs_default_kms_key_id,
    "ModifyEbsDefaultKmsKeyId": _modify_ebs_default_kms_key_id,
    "ResetEbsDefaultKmsKeyId": _reset_ebs_default_kms_key_id,
    # PrivateLink: VPC endpoints + endpoint services
    "CreateVpcEndpoint": _create_vpc_endpoint, "DescribeVpcEndpoints": _describe_vpc_endpoints,
    "DeleteVpcEndpoints": _delete_vpc_endpoints,
    "CreateVpcEndpointServiceConfiguration": _create_vpc_endpoint_service_configuration,
    "DescribeVpcEndpointServiceConfigurations": _describe_vpc_endpoint_service_configurations,
    "DeleteVpcEndpointServiceConfigurations": _delete_vpc_endpoint_service_configurations,
    "ModifyVpcEndpointServicePermissions": _modify_vpc_endpoint_service_permissions,
    "DescribeVpcEndpointConnections": _describe_vpc_endpoint_connections,
    "AcceptVpcEndpointConnections": _accept_vpc_endpoint_connections,
    "RejectVpcEndpointConnections": _reject_vpc_endpoint_connections,
    # Network Access Analyzer
    "CreateNetworkInsightsAccessScope": _create_network_insights_access_scope,
    "DescribeNetworkInsightsAccessScopes": _describe_network_insights_access_scopes,
    "DeleteNetworkInsightsAccessScope": _delete_network_insights_access_scope,
    "StartNetworkInsightsAccessScopeAnalysis": _start_network_insights_access_scope_analysis,
    "DescribeNetworkInsightsAccessScopeAnalyses": _describe_network_insights_access_scope_analyses,
    "DescribeNetworkInsightsAccessScopeAnalysisFindings": _describe_network_insights_access_scope_analysis_findings,
    # AWS Verified Access
    "CreateVerifiedAccessInstance": _create_verified_access_instance,
    "DescribeVerifiedAccessInstances": _describe_verified_access_instances,
    "DeleteVerifiedAccessInstance": _delete_verified_access_instance,
    "CreateVerifiedAccessTrustProvider": _create_verified_access_trust_provider,
    "DescribeVerifiedAccessTrustProviders": _describe_verified_access_trust_providers,
    "DeleteVerifiedAccessTrustProvider": _delete_verified_access_trust_provider,
    "AttachVerifiedAccessTrustProvider": _attach_verified_access_trust_provider,
    "DetachVerifiedAccessTrustProvider": _detach_verified_access_trust_provider,
    "CreateVerifiedAccessGroup": _create_verified_access_group,
    "DescribeVerifiedAccessGroups": _describe_verified_access_groups,
    "DeleteVerifiedAccessGroup": _delete_verified_access_group,
    "CreateVerifiedAccessEndpoint": _create_verified_access_endpoint,
    "DescribeVerifiedAccessEndpoints": _describe_verified_access_endpoints,
    "DeleteVerifiedAccessEndpoint": _delete_verified_access_endpoint,
    "VerifyAccessEndpointPolicy": _verify_access_endpoint_policy,
    # VPC console settings: Block Public Access + Local Zones opt-in
    "GetVpcBlockPublicAccessOptions": _get_vpc_block_public_access_options,
    "ModifyVpcBlockPublicAccessOptions": _modify_vpc_block_public_access_options,
    "CreateVpcBlockPublicAccessExclusion": _create_vpc_block_public_access_exclusion,
    "DescribeVpcBlockPublicAccessExclusions": _describe_vpc_block_public_access_exclusions,
    "DeleteVpcBlockPublicAccessExclusion": _delete_vpc_block_public_access_exclusion,
    # security group VPC associations (ec2.security-groups.sharing)
    "AssociateSecurityGroupVpc": _associate_security_group_vpc,
    "DisassociateSecurityGroupVpc": _disassociate_security_group_vpc,
    "DescribeSecurityGroupVpcAssociations": _describe_security_group_vpc_associations,
    # Allowed AMIs (ec2.settings.other)
    "GetAllowedImagesSettings": _get_allowed_images_settings,
    "EnableAllowedImagesSettings": lambda s, p: _set_allowed_images_settings(s, p, True),
    "DisableAllowedImagesSettings": lambda s, p: _set_allowed_images_settings(s, p, False),
    "ReplaceImageCriteriaInAllowedImagesSettings": _replace_image_criteria_in_allowed_images_settings,
    # EC2 Serial Console (ec2.settings.other)
    "GetSerialConsoleAccessStatus": _get_serial_console_access_status,
    "EnableSerialConsoleAccess": lambda s, p: _set_serial_console_access(s, p, True),
    "DisableSerialConsoleAccess": lambda s, p: _set_serial_console_access(s, p, False),
    # Default credit specification (ec2.settings.other)
    "GetDefaultCreditSpecification": _get_default_credit_specification,
    "ModifyDefaultCreditSpecification": _modify_default_credit_specification,
}


# ── upgrade path: adopt the pre-v4 offline VPC store (server.py `vpc_state`) ─────────────
# Before v4 the offline appliance served CreateVpc / subnets / security groups / route tables /
# internet gateways from its own `vpc_state` dict (service_states["vpc"]). vpc_core is now the
# one engine; this copies every legacy object into the core model ONCE per space, keeping the
# IDs (so EC2 instances, RDS subnet groups … that reference them keep working). Idempotent at two
# levels: a per-model marker, and per-object "already present → skip". The pre-v4 store never had
# EIPs, NAT gateways, NACLs, peering or ENIs (those were always vpc_core), so there is nothing else
# to carry over. Pure dict code — runs anywhere.
def _legacy_tags(rec: dict) -> dict:
    out = {}
    for t in rec.get("tags") or []:
        if isinstance(t, dict) and (t.get("key") or t.get("Key")):
            out[str(t.get("key") or t.get("Key"))] = str(t.get("value", t.get("Value", "")))
    return out


def _legacy_perm(rule: dict) -> dict:
    proto = str(rule.get("protocol", "-1"))
    proto = {"all": "-1", "6": "tcp", "17": "udp", "1": "icmp"}.get(proto.lower(), proto.lower())
    src_sg = str(rule.get("source_sg") or "")
    cidr = str(rule.get("cidr") or "")
    # the pre-v4 handler stored a 0.0.0.0/0 default next to a source SG; a SG-referencing rule
    # never meant "everyone", so only an explicit non-default CIDR is kept alongside the SG
    cidrs = [cidr] if cidr and not (src_sg and cidr == "0.0.0.0/0") else []
    allp = proto == "-1"
    return {"protocol": proto, "from_port": None if allp else int(rule.get("from_port") or 0),
            "to_port": None if allp else int(rule.get("to_port") if rule.get("to_port") is not None else 65535),
            "cidrs": cidrs, "sgs": [src_sg] if src_sg else [], "rule_id": _rid("sgr", 8),
            "description": str(rule.get("description") or "")}


def adopt_legacy(model, legacy: dict) -> tuple[dict, dict]:
    """Merge the pre-v4 `vpc_state` dict into a vpc_core model (created if None).
    Returns (model, counts). Re-running adds nothing."""
    holder = type("S", (), {})()
    if model is not None:
        holder._vpc_model = model
    m = _model(holder)
    counts = {"vpcs": 0, "subnets": 0, "security_groups": 0, "route_tables": 0, "routes": 0, "internet_gateways": 0}
    legacy = legacy if isinstance(legacy, dict) else {}

    def live(coll):
        d = legacy.get(coll)
        return [(k, v) for k, v in (d.items() if isinstance(d, dict) else [])
                if isinstance(v, dict) and v.get("_engine") != "vpc_core"]      # skip our own mirrors

    for vid, v in live("vpcs"):
        if vid in m["vpcs"]:
            continue
        dopt = str(v.get("dhcp_options_id") or "") or _default_dhcp_options(m)
        m["dhcp_options"].setdefault(dopt, {"id": dopt, "default": True, "tags": {},
                                            "options": {"domain-name": "ec2.internal", "domain-name-servers": "AmazonProvidedDNS"}})
        m["vpcs"][vid] = {"id": vid, "cidr": str(v.get("cidr_block") or "10.0.0.0/16"), "igw": None,
                          "default_nacl": _create_default_nacl(m, vid), "tenancy": str(v.get("tenancy") or "default"),
                          "dhcp_options_id": dopt, "enable_dns_hostnames": False, "enable_dns_support": True,
                          "tags": _legacy_tags(v), "created": v.get("created", ""), "adopted_from": "vpc_state"}
        counts["vpcs"] += 1
    for rid, rt in live("route_tables"):
        if rid in m["route_tables"] or rt.get("vpc_id") not in m["vpcs"]:
            continue
        vpc = m["vpcs"][rt["vpc_id"]]
        routes = [{"dest": vpc["cidr"], "target": "local"}]
        for r in rt.get("routes") or []:
            dest, ttype, tid = str(r.get("destination") or ""), str(r.get("target_type") or ""), str(r.get("target_id") or "")
            if not dest or ttype == "local" or not tid or any(x["dest"] == dest for x in routes):
                continue
            routes.append({"dest": dest, "target": tid})
            counts["routes"] += 1
        main = bool(rt.get("is_main"))
        if main and any(x.get("main") for x in m["route_tables"].values() if x["vpc_id"] == rt["vpc_id"]):
            main = False
        m["route_tables"][rid] = {"id": rid, "vpc_id": rt["vpc_id"], "main": main, "routes": routes, "subnets": [],
                                  "tags": _legacy_tags(rt)}
        counts["route_tables"] += 1
    for vid in list(m["vpcs"]):                      # every VPC needs a main route table
        if not any(x.get("main") for x in m["route_tables"].values() if x["vpc_id"] == vid):
            rid = _rid("rtb")
            m["route_tables"][rid] = {"id": rid, "vpc_id": vid, "main": True, "subnets": [], "tags": {},
                                      "routes": [{"dest": m["vpcs"][vid]["cidr"], "target": "local"}]}
    for sid, sn in live("subnets"):
        if sid in m["subnets"] or sn.get("vpc_id") not in m["vpcs"]:
            continue
        vid = sn["vpc_id"]
        rt = sn.get("route_table_id") if sn.get("route_table_id") in m["route_tables"] else \
            next((x["id"] for x in m["route_tables"].values() if x["vpc_id"] == vid and x.get("main")), None)
        nacl = m["vpcs"][vid].get("default_nacl")
        m["subnets"][sid] = {"id": sid, "vpc_id": vid, "cidr": str(sn.get("cidr_block") or ""),
                             "az": str(sn.get("availability_zone") or _AZS[0]), "route_table": rt, "nacl": nacl,
                             "map_public_ip": bool(sn.get("map_public_ip_on_launch", False)), "tags": _legacy_tags(sn)}
        if rt and sid not in m["route_tables"][rt]["subnets"]:
            m["route_tables"][rt]["subnets"].append(sid)
        if nacl in m["nacls"] and sid not in m["nacls"][nacl]["subnets"]:
            m["nacls"][nacl]["subnets"].append(sid)
        counts["subnets"] += 1
    for gid, g in live("security_groups"):
        if gid in m["sgs"] or g.get("vpc_id") not in m["vpcs"]:
            continue
        m["sgs"][gid] = {"id": gid, "vpc_id": g["vpc_id"], "name": str(g.get("group_name") or ""),
                         "description": str(g.get("description") or ""), "is_default": bool(g.get("is_default")),
                         "tags": _legacy_tags(g),
                         "ingress": [_legacy_perm(r) for r in g.get("ingress") or [] if isinstance(r, dict)],
                         "egress": [_legacy_perm(r) for r in g.get("egress") or [] if isinstance(r, dict)]}
        counts["security_groups"] += 1
    for iid, igw in live("internet_gateways"):
        if iid in m["igws"]:
            continue
        vid = str(igw.get("attached_vpc_id") or "") or None
        if vid and vid not in m["vpcs"]:
            vid = None
        m["igws"][iid] = {"id": iid, "vpc_id": vid, "tags": _legacy_tags(igw)}
        if vid and not m["vpcs"][vid].get("igw"):
            m["vpcs"][vid]["igw"] = iid
        counts["internet_gateways"] += 1
    return m, counts


def adopt_legacy_slot(service_states: dict, legacy: dict | None = None):
    """Once per space: adopt service_states["vpc"] (the pre-v4 store) into
    service_states["ec2_vpc_core"]. Returns the (possibly new) model, or the existing one."""
    model = service_states.get("ec2_vpc_core")
    if isinstance(model, dict) and model.get("_adopted_legacy"):
        return model
    legacy = legacy if legacy is not None else service_states.get("vpc")
    has_legacy = isinstance(legacy, dict) and any(
        isinstance(legacy.get(c), dict) and any(isinstance(v, dict) and v.get("_engine") != "vpc_core"
                                                for v in legacy[c].values())
        for c in ("vpcs", "subnets", "security_groups", "route_tables", "internet_gateways"))
    if not has_legacy:
        if isinstance(model, dict):
            model["_adopted_legacy"] = _now()
        return model
    model, counts = adopt_legacy(model, legacy)
    model["_adopted_legacy"] = _now()
    model["_adopted_counts"] = counts
    service_states["ec2_vpc_core"] = model
    return model


_OPS.update(_TGW_OPS)   # the offline server (server.py) routes by `action in _OPS`
from core import vpc_vpn_core as _vpn_core   # noqa: E402  (lazy-imports vpc_core back; no cycle at import time)
_OPS.update(_vpn_core.OPS)
from core import vpc_extras_core as _extras_core   # noqa: E402
_OPS.update(_extras_core.OPS)
from core import ec2_ops_core as _ec2ops   # noqa: E402  (events, zones, spot, RIs, capacity reservations, hosts, Recycle Bin)
_ec2ops.install(_OPS)
from core import ec2_gap_core as _ec2gap   # noqa: E402  (wire-gap sweep: attributes, AMI/volume/snapshot/ENI extras, fleets, IAM profile assocs)
_ec2gap.install(_OPS)
from core import vpc_encryption_core as _vpcenc   # noqa: E402  (VPC Encryption Controls: monitor/enforce + audit)
_vpcenc.install(_OPS)


# ── generic EC2 Describe* filtering (endurance F9/F10/F12) ──────────────────────────────────────────────────────────
# Real EC2 filter names are paths into the response: `association.subnet-id` is associationSet/item/subnetId, `vpc-id` is vpcId,
# `tag:Name` is the tagSet entry with key Name. Almost no Describe* handler here honoured Filter.N or <Thing>Id.N, so the Terraform
# provider (which reads everything back through filters) got every resource: "too many results: wanted 1, got 2". One post-filter
# over the response XML fixes the whole family; handlers that already filter (their own semantics) are skipped.
_EXPLICIT_FILTER_ACTIONS = {"DescribeSecurityGroups", "DescribeSecurityGroupRules", "DescribeNetworkAcls", "DescribeManagedPrefixLists",
                            "DescribeTransitGateways", "DescribeTransitGatewayVpcAttachments", "DescribeTransitGatewayAttachments",
                            "DescribeTransitGatewayRouteTables", "DescribeInstances", "DescribeImages", "DescribeSnapshots",
                            "DescribeInstanceStatus", "DescribeInstanceTypes", "DescribeAvailabilityZones"}


def _camel(seg: str) -> str:
    parts = seg.split("-")
    return parts[0] + "".join(w[:1].upper() + w[1:] for w in parts[1:])


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _path_values(el, segs):
    """Every text value reachable from `el` along the filter path (descending through *Set/item wrappers)."""
    if not segs:
        yield (el.text or "")
        return
    want = {segs[0], segs[0] + "Set"}
    for ch in el:
        if _local(ch.tag) in want:
            if _local(ch.tag).endswith("Set") and _local(ch.tag) != segs[0]:
                for it in ch:
                    yield from _path_values(it, segs[1:])
            else:
                yield from _path_values(ch, segs[1:])


def _item_matches(item, name: str, vals) -> bool:
    import fnmatch
    if name.startswith("tag:") or name in ("tag-key", "tag-value"):
        tags = {}
        for ts in item:
            if _local(ts.tag) == "tagSet":
                for t in ts:
                    k = next((c.text or "" for c in t if _local(c.tag) == "key"), "")
                    v = next((c.text or "" for c in t if _local(c.tag) == "value"), "")
                    tags[k] = v
        r = _tag_filter_ok(tags, name, vals)
        return bool(r)
    segs = [_camel(x) for x in name.split(".")]
    return any(fnmatch.fnmatchcase(v, pat) for v in _path_values(item, segs) for pat in vals)


def _generic_describe_filter(action: str, params: dict, resp):
    import xml.etree.ElementTree as ET
    flt = _filters(params)
    ids = {}
    for k, v in params.items():
        mm = re.match(r"^([A-Za-z]+)Id\.\d+$", k)
        if mm:
            ids.setdefault(mm.group(1), []).append(str(v))
    if not (flt or ids) or resp.status != 200 or not action.startswith("Describe") or action in _EXPLICIT_FILTER_ACTIONS:
        return resp
    try:
        ET.register_namespace("", EC2_NS)
        root = ET.fromstring(resp.body.encode())
    except ET.ParseError:
        return resp
    sets = [c for c in root if _local(c.tag).endswith("Set")]
    if not sets:
        return resp
    box = sets[0]
    items = list(box)
    for base, wanted in ids.items():
        tag = base[:1].lower() + base[1:] + "Id"
        have = {(c.text or "") for it in items for c in it if _local(c.tag) == tag}
        if not have:
            continue            # this resource does not expose that id element: leave it alone
        missing = [w for w in wanted if w not in have]
        if missing:
            raise VpcError(f"Invalid{base}ID.NotFound", f"The {base[:1].lower() + base[1:]} ID '{missing[0]}' does not exist")
        items = [it for it in items if any(_local(c.tag) == tag and (c.text or "") in wanted for c in it)]
    for name, vals in flt.items():
        items = [it for it in items if _item_matches(it, name, vals)]
    for it in list(box):
        box.remove(it)
    for it in items:
        box.append(it)
    resp.body = '<?xml version="1.0" encoding="UTF-8"?>' + ET.tostring(root, encoding="unicode")
    return resp



def dispatch(store, params: dict | None = None) -> VpcResponse:
    """Native EC2 Query-protocol router. `params` is the parsed form body
    ({"Action": "CreateVpc", "CidrBlock": "10.0.0.0/16", ...})."""
    params = params if isinstance(params, dict) else {}
    action = str(params.get("Action", "")).strip()
    op = _OPS.get(action)
    if op is None:
        return _error("InvalidAction", f"The action {action} is not implemented.", 400)
    try:
        return _generic_describe_filter(action, params, op(store, params))
    except VpcError as e:
        return _error(e.code, e.message, e.status)
