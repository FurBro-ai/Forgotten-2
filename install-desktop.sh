#!/bin/bash
set -Eeuo pipefail

# Must run as root
if [[ "$(id -u)" -ne 0 ]]; then
    echo "Error: Run this script as root."
    exit 1
fi

# Ubuntu only
. /etc/os-release

if [[ "$ID" != "ubuntu" ]]; then
    echo "Error: This script is intended for Ubuntu."
    exit 1
fi

echo "=================================="
echo " UBUNTU DESKTOP INSTALLATION"
echo "=================================="

export DEBIAN_FRONTEND=noninteractive

echo "[1/7] Updating packages..."
apt-get update
apt-get upgrade -y

echo "[2/7] Installing XFCE..."
apt-get install -y \
    xfce4 \
    xfce4-goodies \
    xfce4-terminal \
    thunar \
    dbus-x11 \
    xorg

echo "[3/7] Installing XRDP..."
apt-get install -y \
    xrdp \
    xorgxrdp

echo "[4/7] Configuring root desktop..."
printf 'exec startxfce4\n' > /root/.xsession
chmod 644 /root/.xsession

echo "[5/7] Configuring XRDP..."

# Enable root login
if grep -q '^AllowRootLogin=' /etc/xrdp/sesman.ini; then
    sed -i 's/^AllowRootLogin=.*/AllowRootLogin=true/' \
        /etc/xrdp/sesman.ini
else
    sed -i '/^\[Security\]/a AllowRootLogin=true' \
        /etc/xrdp/sesman.ini
fi

# Configure XRDP port
if grep -q '^port=' /etc/xrdp/xrdp.ini; then
    sed -i '0,/^port=/s|^port=.*|port=3389|' \
        /etc/xrdp/xrdp.ini
else
    echo "Error: XRDP port configuration not found."
    exit 1
fi

# Allow XRDP to access SSL certificates
usermod -aG ssl-cert xrdp

echo "[6/7] Checking root password..."

ROOT_STATUS=$(passwd -S root | awk '{print $2}')

if [[ "$ROOT_STATUS" == "L" || "$ROOT_STATUS" == "NP" ]]; then
    echo "Root account has no active password."
    echo "Please set a strong root password:"
    passwd root
fi

echo "[7/7] Starting XRDP..."

systemctl enable xrdp
systemctl restart xrdp

echo
echo "=================================="
echo " INSTALLATION COMPLETED"
echo "=================================="
echo "OS: Ubuntu"
echo "Desktop: XFCE"
echo "Protocol: RDP"
echo "User: root"
echo "Listen address: 0.0.0.0"
echo "Port: 3389"
echo "Autostart: enabled"
echo "=================================="

echo
echo "XRDP listening configuration:"
ss -lntp | grep ':3389' || true

echo
systemctl status xrdp --no-pager
