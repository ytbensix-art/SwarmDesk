"""mDNS on loopback only. Neither the advertised address nor port is contacted."""

import os
import secrets
import socket

import pytest

from swarm.nodes import SERVICE, discover


@pytest.mark.skipif(os.getenv("SWARMDESK_LIVE_MDNS") != "1", reason="Requires multicast on loopback")
def test_discovery_ipv4():
    from zeroconf import IPVersion, ServiceInfo, Zeroconf

    name = "sd-qa-" + secrets.token_hex(5)
    address = "192.168.241.57"
    interfaces = ["127.0.0.1"]
    entry = ServiceInfo(
        SERVICE,
        f"{name}.{SERVICE}",
        port=51328,
        server=name + ".local.",
        addresses=[socket.inet_aton(address)],
    )
    with Zeroconf(ip_version=IPVersion.V4Only, interfaces=interfaces) as zc:
        zc.register_service(entry)
        try:
            members = discover(interfaces=interfaces)
            assert dict(host=address, name=name, port=51328) in members
        finally:
            zc.unregister_service(entry)
