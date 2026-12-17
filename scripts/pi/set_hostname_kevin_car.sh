#!/bin/bash
# Set hostname to kevin-car and switch Galaxy-Hotspot to DHCP.
set -euo pipefail

NEW_HOST=kevin-car
HOTSPOT_CONN=Galaxy-Hotspot

echo "Setting hostname to ${NEW_HOST}…"
sudo hostnamectl set-hostname "${NEW_HOST}"

# Update /etc/hosts: 127.0.1.1 and any raspberrypi entries
if grep -qE '^127\.0\.1\.1' /etc/hosts; then
  sudo sed -i -E 's/^127\.0\.1\.1.*/127.0.1.1\t'"${NEW_HOST}"'/' /etc/hosts
else
  echo -e "127.0.1.1\t${NEW_HOST}" | sudo tee -a /etc/hosts >/dev/null
fi
# Replace leftover raspberrypi hostname tokens on 127.0.0.1 / 127.0.1.1 lines only
sudo sed -i -E 's/\braspberrypi\b/'"${NEW_HOST}"'/g' /etc/hosts

echo "Switching ${HOTSPOT_CONN} to DHCP…"
if nmcli -t -f NAME connection show | grep -qx "${HOTSPOT_CONN}"; then
  sudo nmcli connection modify "${HOTSPOT_CONN}" \
    ipv4.method auto \
    ipv4.addresses "" \
    ipv4.gateway "" \
    ipv4.dns ""
else
  echo "WARN: connection ${HOTSPOT_CONN} not found"
fi

sudo systemctl restart avahi-daemon || true

echo "--- result ---"
hostname
hostnamectl --static
hostnamectl --pretty 2>/dev/null || true
echo "--- /etc/hosts (head) ---"
head -20 /etc/hosts
echo "--- ${HOTSPOT_CONN} ipv4 ---"
nmcli -f connection.id,ipv4.method,ipv4.addresses,ipv4.gateway,ipv4.dns connection show "${HOTSPOT_CONN}" 2>/dev/null || true
echo DONE
