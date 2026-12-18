"""
lan_tools.py – Phần dùng chung của lan_on.py / lan_off.py / lan_status.py
(không chạy trực tiếp).

Mạng LAN và tường lửa:
  - Strata mặc định chỉ nghe 127.0.0.1: chỉ chính máy chủ gọi được.
  - Chatbot chạy trên máy Windows khác (172.16.34.250, laptop) nên phải bật
    STRATA_ACCESS="lan" để Strata nghe mọi địa chỉ của máy.
  - Nếu UFW đang bật: thêm quy tắc chỉ cho dải mạng LAN_CIDR vào cổng Strata.
"""
from __future__ import annotations

import ipaddress
import subprocess

from common import have


def default_dev() -> str:
    """Card mạng có đường đi mặc định (vd. eno1), lấy từ "ip -4 route show default"."""
    out = subprocess.run(["ip", "-4", "route", "show", "default"],
                         capture_output=True, text=True).stdout.split()
    return out[out.index("dev") + 1] if "dev" in out else ""


def default_iface() -> ipaddress.IPv4Interface | None:
    """Địa chỉ/mạng của card mạng chính, vd. 172.16.34.102/24."""
    dev = default_dev()
    if not dev:
        return None
    out = subprocess.run(["ip", "-4", "-o", "addr", "show", "dev", dev],
                         capture_output=True, text=True).stdout.split()
    # dòng dạng: "2: eno1    inet 172.16.34.102/24 brd ... scope global eno1"
    if "inet" not in out:
        return None
    return ipaddress.ip_interface(out[out.index("inet") + 1])


def ufw_active() -> bool:
    if not have("ufw"):
        return False
    out = subprocess.run(["ufw", "status"], capture_output=True, text=True).stdout
    return "Status: active" in out
