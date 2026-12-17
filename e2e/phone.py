"""A phone on the strip's setup network, played by a Linux bench host over ssh.

The host lends its Wi-Fi interface: `ifdown`, a private wpa_supplicant joined to the setup network, a
static address (so the strip's DHCP never touches the host's routes or resolver), then `ifup` to give it
back. Needs ifupdown, wpa_supplicant, python3, and passwordless sudo there; the wired link stays up.

This file is both halves: imported, `Phone` drives the host; run there (`python3 - <verb> …`, this file
on stdin), it does the work with the stdlib alone.
"""

from __future__ import annotations

import http.client
import json
import os
import random
import shlex
import socket
import struct
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

STRIP_IP = "192.168.4.1"
PHONE_IP = "192.168.4.250"    # outside the strip's DHCP pool
PREFIX_LEN = 24
RUN_DIR = "/run/art-ac-strip-e2e"
JOIN_WAIT_S = 25
EXIT_WAIT_S = 5
HTTP_TIMEOUT_S = 5.0
DNS_PORT = 53
DNS_TRY_S = 1.0
DNS_TRIES = 3            # UDP over Wi-Fi drops the odd datagram; resolvers resend too
DNS_TYPES = {"A": 1, "AAAA": 28}
DNS_HEADER = struct.Struct(">HHHHHH")
DNS_RD = 0x0100
DNS_CLASS_IN = 1
DNS_NAME_POINTER = 0xC0
ANSWER_FIXED = struct.Struct(">HHIH")   # type, class, ttl, rdlength
SSH_TIMEOUT_S = 60


# The remote half: runs on the bench host.

def _sudo(*argv: str, check: bool = True) -> None:
    subprocess.run(["sudo", "-n", *argv], check=check, capture_output=True)


def _associated(iface: str) -> bool:
    out = subprocess.run(["sudo", "-n", "wpa_cli", "-p", RUN_DIR, "-i", iface, "status"],
                         capture_output=True, text=True, check=False).stdout
    return "wpa_state=COMPLETED" in out.splitlines()


def _addresses(iface: str) -> str:
    return subprocess.run(["ip", "-o", "addr", "show", "dev", iface], capture_output=True, text=True,
                          check=False).stdout


def remote_join(iface: str, ssid: str, psk: str) -> bool:
    ssh_server_ip = os.environ["SSH_CONNECTION"].split()[2]
    if f" {ssh_server_ip}/" in _addresses(iface):
        sys.exit(f"ssh arrives over {iface}: lending it would cut this session; reach the host over another link")
    if _associated(iface):
        return True   # still on it from the test before
    _release(iface)
    _sudo("ifdown", iface, check=False)
    _sudo("mkdir", "-p", RUN_DIR)
    conf = f'ctrl_interface={RUN_DIR}\nnetwork={{\n ssid="{ssid}"\n psk="{psk}"\n}}\n'
    subprocess.run(["sudo", "-n", "tee", f"{RUN_DIR}/wpa.conf"], input=conf, text=True, check=True,
                   capture_output=True)
    _sudo("ip", "link", "set", iface, "up")
    _sudo("wpa_supplicant", "-B", "-D", "nl80211", "-i", iface, "-c", f"{RUN_DIR}/wpa.conf", "-P", f"{RUN_DIR}/pid")
    deadline = time.monotonic() + JOIN_WAIT_S
    while not _associated(iface):
        if time.monotonic() > deadline:
            return False
        time.sleep(1)
    _sudo("ip", "addr", "add", f"{PHONE_IP}/{PREFIX_LEN}", "dev", iface)
    return True


def _release(iface: str) -> None:
    """Our supplicant gone and the interface bare; the host's own config not yet back."""
    _sudo("pkill", "-f", f"wpa_supplicant.*{RUN_DIR}", check=False)
    deadline = time.monotonic() + EXIT_WAIT_S
    while subprocess.run(["pgrep", "-f", f"wpa_supplicant.*{RUN_DIR}"], capture_output=True, check=False).returncode == 0:
        if time.monotonic() > deadline:
            break
        time.sleep(0.2)   # ifup races a supplicant still letting go of the interface
    _sudo("ip", "addr", "flush", "dev", iface, check=False)
    _sudo("rm", "-rf", RUN_DIR, check=False)


def remote_leave(iface: str) -> None:
    _release(iface)
    _sudo("ifup", iface, check=False)


def remote_http(method: str, path: str, body: str, host: str) -> dict[str, object]:
    conn = http.client.HTTPConnection(STRIP_IP, timeout=HTTP_TIMEOUT_S, source_address=(PHONE_IP, 0))
    try:
        conn.request(method, path, body=body.encode() or None, headers={"Host": host})
        r = conn.getresponse()
        return {"status": r.status, "location": r.getheader("Location"), "body": r.read().decode()}
    finally:
        conn.close()


def _skip_name(msg: bytes, at: int) -> int:
    while msg[at] != 0:
        if msg[at] >= DNS_NAME_POINTER:
            return at + 2
        at += 1 + msg[at]
    return at + 1


def remote_dns(name: str, qtype: str) -> list[str]:
    """The answers the strip gives: A records as dotted quads, any other as its rdata hex."""
    qid = random.randrange(1 << 16)
    labels = b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\0"
    query = DNS_HEADER.pack(qid, DNS_RD, 1, 0, 0, 0) + labels + struct.pack(">HH", DNS_TYPES[qtype], DNS_CLASS_IN)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind((PHONE_IP, 0))
        s.settimeout(DNS_TRY_S)
        for attempt in range(DNS_TRIES):
            s.sendto(query, (STRIP_IP, DNS_PORT))
            try:
                reply = s.recv(512)
                break
            except TimeoutError:
                if attempt == DNS_TRIES - 1:
                    raise
    rid, _flags, _qd, ancount, _ns, _ar = DNS_HEADER.unpack_from(reply)
    assert rid == qid, "reply to another query"
    at = _skip_name(reply, DNS_HEADER.size) + 4
    answers = []
    for _ in range(ancount):
        at = _skip_name(reply, at)
        rtype, _cls, _ttl, rdlen = ANSWER_FIXED.unpack_from(reply, at)
        at += ANSWER_FIXED.size
        rdata = reply[at:at + rdlen]
        answers.append(socket.inet_ntoa(rdata) if rtype == DNS_TYPES["A"] else rdata.hex())
        at += rdlen
    return answers


def main(verb: str, *args: str) -> None:
    if verb == "join":
        print(json.dumps(remote_join(*args)))
    elif verb == "leave":
        remote_leave(*args)
        print(json.dumps(None))
    elif verb == "http":
        print(json.dumps(remote_http(*args)))
    elif verb == "dns":
        print(json.dumps(remote_dns(*args)))
    else:
        sys.exit(f"unknown verb {verb}")


# The local half: drives the bench host.

@dataclass(frozen=True)
class PhoneReply:
    status: int
    location: str | None
    body: str

    def json(self):
        return json.loads(self.body)


class Phone:
    def __init__(self, ssh: str, iface: str) -> None:
        self.ssh = ssh
        self.iface = iface

    def _run(self, *args: str):
        remote = shlex.join(["python3", "-", *args])   # ssh hands the remote shell one line
        out = subprocess.run(["ssh", "-o", "BatchMode=yes", self.ssh, remote],
                             input=Path(__file__).read_text(), capture_output=True, text=True,
                             timeout=SSH_TIMEOUT_S, check=False)
        if out.returncode != 0:
            raise OSError(f"phone {self.ssh} {args[0]}: {out.stderr.strip().splitlines()[-1:]}")
        return json.loads(out.stdout)

    def join(self, ssid: str, psk: str) -> bool:
        """On the network within JOIN_WAIT_S; False when it never showed up. Always `leave` after."""
        return self._run("join", self.iface, ssid, psk)

    def leave(self) -> None:
        self._run("leave", self.iface)

    def http(self, method: str, path: str, body: str = "", host: str = STRIP_IP) -> PhoneReply:
        return PhoneReply(**self._run("http", method, path, body, host))

    def dns(self, name: str, qtype: str = "A") -> list[str]:
        return self._run("dns", name, qtype)


if __name__ == "__main__":
    main(*sys.argv[1:])
