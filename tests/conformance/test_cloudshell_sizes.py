"""Google Cloud Shell compute profile: the smallest size of each cloud, Google-only, two instances per Cloud Shell."""
from core import compute_sizes as cs


def test_smallest_profile_per_cloud():
    for cloud, default in (("aws", "t3.micro"), ("gcp", "e2-micro"), ("azure", "Standard_B1s")):
        rows = cs.cloudshell_size_table(cloud)
        assert rows and all(r["mem_mb"] <= 1024 for r in rows)
        assert [r["name"] for r in rows if r["default"]] == [default]
    assert {"t3.nano", "t3.micro"} <= {r["name"] for r in cs.cloudshell_size_table("aws")}
    assert "t3.medium" not in {r["name"] for r in cs.cloudshell_size_table("aws")}


def test_google_only():
    assert cs.cloudshell_allowed("google") and cs.cloudshell_allowed("Google")
    assert not cs.cloudshell_allowed("github") and not cs.cloudshell_allowed(None)


def test_capacity_two_instances():
    assert cs.cloudshell_capacity([], 1024) == ""
    assert cs.cloudshell_capacity([1024], 1024) == ""
    assert "holds 2" in cs.cloudshell_capacity([1024, 1024], 512)
    assert "memory" in cs.cloudshell_capacity([1024], 2048)


def test_not_in_nano_catalog():
    assert "cloudshell" not in cs.NANO_BY_KEY      # extra backend, gated by sign-in; never listed to non-Google users
