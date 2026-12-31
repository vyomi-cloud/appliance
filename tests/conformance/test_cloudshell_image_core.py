"""The Google Cloud Shell image in the Nano cores: hidden from every list, accepted by RunInstances / GCE insert / Azure image check, keyed 'cloudshell'."""
import json
import os
import re
import types

import pytest

from core import compute_sizes as cs, gcp_compute_instances_core as gce, vpc_core as vpc

AMI = "ami-c60b10093ce457f19"          # uuid5 of the AMI name + arch (vpc_core._ami_id_for); the consoles hard-code the same id


@pytest.fixture(autouse=True)
def nano(monkeypatch):
    monkeypatch.setenv("VYOMI_COMPUTE_SUBSTRATE", "nano")


def test_ami_id_matches_what_the_consoles_hard_code():
    c = cs.CLOUDSHELL_IMAGE
    assert vpc._ami_id_for({"name": c["aws"]["name"], "arch": c["arch"]}) == AMI


def test_image_is_never_listed():
    s = types.SimpleNamespace()
    body = vpc.dispatch(s, {"Action": "DescribeImages", "Owner.1": "amazon"}).body
    assert "Cloud Shell" not in body and AMI not in body
    assert not any("cloudshell" in a["family"] for a in cs.nano_image_specs("gcp"))
    assert "cloudshell" not in cs.NANO_BY_KEY


def test_aws_runinstances_accepts_it_and_keys_the_instance():
    s = types.SimpleNamespace()
    r = vpc.dispatch(s, {"Action": "RunInstances", "ImageId": AMI, "InstanceType": "t3.micro", "MinCount": "1", "MaxCount": "1"})
    assert r.status == 200, r.body
    iid = re.search(r"<instanceId>(i-[0-9a-f]+)</instanceId>", r.body).group(1)
    m = vpc._model(s)
    inst = next(i for i in m["instances"].values() if iid in (i.get("id"), i.get("instance_id")))
    assert m["images"][inst["image_id"]]["nano_key"] == "cloudshell"
    # still hidden after it exists, and an unknown AMI is still refused
    assert AMI not in vpc.dispatch(s, {"Action": "DescribeImages", "Owner.1": "amazon"}).body
    bad = vpc.dispatch(s, {"Action": "RunInstances", "ImageId": "ami-0000000000000bad1", "InstanceType": "t3.micro", "MinCount": "1", "MaxCount": "1"})
    assert bad.status != 200


def test_aws_refuses_it_off_nano(monkeypatch):
    monkeypatch.setenv("VYOMI_COMPUTE_SUBSTRATE", "mesh")
    s = types.SimpleNamespace()
    r = vpc.dispatch(s, {"Action": "RunInstances", "ImageId": AMI, "InstanceType": "t3.micro", "MinCount": "1", "MaxCount": "1"})
    assert r.status != 200


def test_gce_accepts_the_image():
    g = cs.CLOUDSHELL_IMAGE["gcp"]
    st = gce.ComputeStore()
    d = {"boot": True, "initializeParams": {"diskSizeGb": "10", "sourceImage": f"projects/{g['project']}/global/images/{g['family']}"}}
    body = {"name": "cs-vm", "machineType": "zones/us-central1-a/machineTypes/e2-micro", "disks": [d]}
    r = gce.dispatch(st, "POST", "/compute/v1/projects/p/zones/us-central1-a/instances", {}, {"content-type": "application/json"}, json.dumps(body).encode())
    assert r.status in (200, 201), r.body
    assert [gce.nano_image_key_of(st, i) for i in st.instances.values()] == ["cloudshell"]
    d["initializeParams"]["sourceImage"] = "projects/debian-cloud/global/images/family/debian-12"
    body["name"] = "other"
    r = gce.dispatch(st, "POST", "/compute/v1/projects/p/zones/us-central1-a/instances", {}, {"content-type": "application/json"}, json.dumps(body).encode())
    assert r.status == 404                                     # a real public image is still refused on Nano


def test_azure_reference_is_allowed_only_for_the_cloudshell_triple():
    a = cs.CLOUDSHELL_IMAGE["azure"]
    assert cs.azure_image_allowed({"publisher": a["publisher"], "offer": a["offer"], "sku": a["sku"], "version": "latest"})
    assert not cs.azure_image_allowed({"publisher": "canonical", "offer": "ubuntu", "sku": "24_04", "version": "latest"})
    assert cs.nano_image_key("vyomi:cloudshell-nano:x86-64") == "cloudshell"


def test_session_end_terminates_the_instance_records():
    """The host calls _vms_terminate for every Cloud Shell instance when its session ends: the records must be terminated/deleted, not left pending."""
    from core import nano_registry
    from wasm.providers import registry as R
    reg = nano_registry.get()
    r = vpc.dispatch(reg["vpc_net"], {"Action": "RunInstances", "ImageId": AMI, "InstanceType": "t3.nano", "MinCount": "1", "MaxCount": "1"})
    iid = re.search(r"<instanceId>(i-[0-9a-f]+)</instanceId>", r.body).group(1)
    assert R._vms_terminate(None, {"cloud": "aws", "ref": iid})["ok"]
    assert {i["state"] for i in vpc._model(reg["vpc_net"])["instances"].values()} <= {"terminated", "shutting-down"}
    g = cs.CLOUDSHELL_IMAGE["gcp"]
    body = {"name": "cs-end", "machineType": "zones/us-central1-a/machineTypes/e2-micro",
            "disks": [{"boot": True, "initializeParams": {"diskSizeGb": "10", "sourceImage": f"projects/{g['project']}/global/images/family/{g['family']}"}}]}
    st = reg["gcp_compute_vm"]
    assert gce.dispatch(st, "POST", "/compute/v1/projects/p/zones/us-central1-a/instances", {}, {"content-type": "application/json"}, json.dumps(body).encode()).status == 200
    assert R._vms_terminate(None, {"cloud": "gcp", "ref": "cs-end"})["ok"] and not any("cs-end" in k for k in st.instances)
    assert R._vms_terminate(None, {"cloud": "aws", "ref": "i-doesnotexist"})["ok"] is False
