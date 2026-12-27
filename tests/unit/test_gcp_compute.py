from __future__ import annotations

import pytest
from pydantic import ValidationError

from python_tofu import (
    ComputeFirewallRule,
    ComputeInstance,
    ComputeNetwork,
    ComputeSubnetwork,
    FirewallAllow,
    GcpProvider,
    GcpStack,
)
from python_tofu.providers.gcp.limits import measure_usage
from python_tofu.services.renderer import Renderer


def _gateway_stack(**overrides: object) -> GcpStack:
    project = "demo-project"
    data: dict[str, object] = {
        "provider": GcpProvider(project=project, region="us-central1"),
        "compute_networks": [
            ComputeNetwork(project=project, name="insurance-vpc"),
        ],
        "compute_subnetworks": [
            ComputeSubnetwork(
                project=project,
                name="insurance-subnet",
                network="insurance-vpc",
                region="us-central1",
                ip_cidr_range="10.99.0.0/24",
                stack_type="IPV4_IPV6",
                ipv6_access_type="EXTERNAL",
            )
        ],
        "compute_firewall_rules": [
            ComputeFirewallRule(
                project=project,
                name="insurance-ssh",
                network="insurance-vpc",
                allow=[FirewallAllow(protocol="tcp", ports=("22",))],
                source_ranges=["::/0"],
                target_tags=["insurance-gateway"],
            )
        ],
        "compute_instances": [
            ComputeInstance(
                project=project,
                name="insurance-gateway",
                zone="us-central1-a",
                subnetwork="insurance-subnet",
                stack_type="IPV4_IPV6",
                external_ipv6=True,
                tags=["insurance-gateway"],
            )
        ],
    }
    data.update(overrides)
    return GcpStack(**data)  # type: ignore[arg-type]


def test_compute_stack_renders_ipv6_instance_without_external_ipv4() -> None:
    main = Renderer(".tofu").render_text(_gateway_stack())["main.tf"]

    assert 'resource "google_compute_network" "net_insurance_vpc"' in main
    assert 'resource "google_compute_subnetwork" "subnet_insurance_subnet"' in main
    assert 'ipv6_access_type         = "EXTERNAL"' in main
    assert 'resource "google_compute_firewall" "fw_insurance_ssh"' in main
    assert 'resource "google_compute_instance" "vm_insurance_gateway"' in main
    assert 'stack_type = "IPV4_IPV6"' in main
    assert "ipv6_access_config {" in main
    assert "access_config" not in main.replace("ipv6_access_config", "")
    assert "google_compute_network.net_insurance_vpc.name" in main
    assert "google_compute_subnetwork.subnet_insurance_subnet.name" in main
    assert "api_compute_googleapis_com" in main
    assert "depends_on" in main


def test_external_ipv4_renders_access_config() -> None:
    stack = _gateway_stack(
        compute_instances=[
            ComputeInstance(
                project="demo-project",
                name="insurance-gateway",
                zone="us-central1-a",
                subnetwork="insurance-subnet",
                stack_type="IPV4_IPV6",
                external_ipv6=True,
                external_ipv4=True,
            )
        ]
    )
    main = Renderer(".tofu").render_text(stack)["main.tf"]
    assert "access_config {}" in main.replace("ipv6_access_config", "")


def test_external_ipv6_requires_dual_stack() -> None:
    with pytest.raises(ValidationError, match="external_ipv6 requires"):
        ComputeInstance(
            project="demo-project",
            name="vm",
            zone="us-central1-a",
            network="default",
            external_ipv6=True,
        )


def test_instance_requires_exactly_one_network_or_subnetwork() -> None:
    for kwargs in (
        {},
        {"network": "default", "subnetwork": "subnet"},
    ):
        with pytest.raises(ValidationError, match="exactly one of network or subnetwork"):
            ComputeInstance(
                project="demo-project",
                name="vm",
                zone="us-central1-a",
                **kwargs,
            )


def test_subnetwork_ipv6_access_type_required() -> None:
    with pytest.raises(ValidationError, match="ipv6_access_type is required"):
        ComputeSubnetwork(
            project="demo-project",
            name="subnet",
            network="vpc",
            ip_cidr_range="10.0.0.0/24",
            stack_type="IPV4_IPV6",
        )


def test_firewall_rejects_bad_ports_and_non_tcp_ports() -> None:
    with pytest.raises(ValidationError, match="invalid firewall port"):
        FirewallAllow(protocol="tcp", ports=("99999",))
    with pytest.raises(ValidationError, match="only be set for tcp or udp"):
        FirewallAllow(protocol="icmp", ports=("22",))


def test_stack_rejects_unknown_networks_and_subnetworks() -> None:
    with pytest.raises(ValidationError, match="unknown networks"):
        GcpStack(
            provider=GcpProvider(project="demo-project"),
            compute_subnetworks=[
                ComputeSubnetwork(
                    project="demo-project",
                    name="subnet",
                    network="missing-vpc",
                    ip_cidr_range="10.0.0.0/24",
                )
            ],
        )
    with pytest.raises(ValidationError, match="unknown subnetworks"):
        GcpStack(
            provider=GcpProvider(project="demo-project"),
            compute_instances=[
                ComputeInstance(
                    project="demo-project",
                    name="vm",
                    zone="us-central1-a",
                    subnetwork="missing-subnet",
                )
            ],
        )


def test_compute_limits_measure_e2_micro_and_standard_disk() -> None:
    usage = measure_usage(_gateway_stack())
    assert usage.values["gcp.compute.e2_micro_hours"] == 720
    assert usage.values["gcp.compute.standard_pd_gb"] == 30


def test_non_free_region_instance_is_not_counted() -> None:
    stack = _gateway_stack(
        compute_instances=[
            ComputeInstance(
                project="demo-project",
                name="gateway",
                zone="europe-west1-b",
                subnetwork="insurance-subnet",
                stack_type="IPV4_IPV6",
                external_ipv6=True,
            )
        ]
    )
    usage = measure_usage(stack)
    assert usage.values["gcp.compute.e2_micro_hours"] == 0
    assert usage.values["gcp.compute.standard_pd_gb"] == 0
