"""Read current server addresses for the protected configuration page."""
import ipaddress
import socket
import subprocess
import sys

from mdns_service import local_ipv4_addresses


def get_network_info(client_address=None):
    addresses = set(local_ipv4_addresses())
    preferred = None
    # On Linux this also finds interfaces without a default route or DNS entry.
    if sys.platform.startswith("linux"):
        try:
            result = subprocess.run(
                ["hostname", "-I"], capture_output=True, text=True, timeout=2,
                check=True,
            )
            addresses.update(result.stdout.split())
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        peer = ipaddress.IPv4Address(client_address)
        if not peer.is_loopback and not peer.is_unspecified:
            # UDP connect chooses a local interface; it does not send a packet.
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                probe.connect((str(peer), 9))
                preferred = probe.getsockname()[0]
                addresses.add(preferred)
    except (ValueError, OSError):
        pass

    valid = []
    for address in addresses:
        try:
            ip = ipaddress.IPv4Address(address)
        except ValueError:
            continue
        if not (ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast):
            valid.append(str(ip))
    valid.sort(key=lambda address: (address != preferred, int(ipaddress.IPv4Address(address))))
    return {"hostname": socket.gethostname(), "addresses": valid, "ssh_user": "pi"}
