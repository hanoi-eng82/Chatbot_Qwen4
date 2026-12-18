"""
lan_on.py – Cho các máy trong mạng LAN (máy chạy chatbot) gọi API Strata.

    sudo python3 lan_on.py

Dải mạng được phép: LAN_CIDR trong config.py ("" = tự lấy mạng của card mạng
chính, máy .102 là 172.16.34.0/24; "172.16.34.250/32" = chỉ máy chatbot).

Ba việc:
  1. Đặt STRATA_ACCESS="lan" và STRATA_LAN_CIDR trong /opt/ai/config/strata.conf.
  2. UFW đang bật: thêm quy tắc chỉ cho dải mạng đó vào cổng Strata (tcp).
  3. Khởi động lại Strata (ngắt các câu trả lời đang chạy).

LƯU Ý: API là HTTP thường – key và nội dung hội thoại đi qua mạng KHÔNG mã hoá.
Chỉ dùng trong mạng nội bộ tin cậy.
"""
import ipaddress

from common import cfg, die, do_restart, log, need_conf, need_root, ok, run, set_conf, sl, warn
from lan_tools import default_iface, ufw_active

need_root()
conf = need_conf()
port = sl.port_of(conf)

iface = default_iface()
cidr = cfg.LAN_CIDR.strip() or (str(iface.network) if iface else "")
if not cidr:
    die("Không tự xác định được mạng LAN. Đặt LAN_CIDR trong config.py, vd. \"172.16.34.0/24\".")
try:
    cidr = str(ipaddress.ip_network(cidr, strict=False))
except ValueError:
    die(f"LAN_CIDR không hợp lệ: {cidr}")

log(f"Cho mạng {cidr} gọi Strata ở cổng {port}")
set_conf("STRATA_ACCESS", "lan")
set_conf("STRATA_LAN_CIDR", cidr)
if ufw_active():
    run(["ufw", "allow", "from", cidr, "to", "any", "port", str(port), "proto", "tcp",
         "comment", "Strata API (lan_on.py)"], capture=True)
    ok(f"UFW: cho phép {cidr} -> cổng {port}/tcp")
else:
    warn(f"UFW không bật: mọi máy kết nối được tới máy này đều gọi được cổng {port} "
         "(vẫn cần API key).")

do_restart()

ip = str(iface.ip) if iface else "<IP-máy-chủ>"
print()
ok(f"Từ máy khác trong LAN gọi:  http://{ip}:{port}/v1   (header Authorization: Bearer <key>)")
print("  Dòng cần ghi vào .env của chatbot:  sudo python3 chatbot_env.py")
