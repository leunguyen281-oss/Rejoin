#!/data/data/com.termux/files/usr/bin/bash

TOOL_URL="https://raw.githubusercontent.com/leunguyen281-oss/Rejoin/main/rejoin_pro.py"
TARGET_FILE="/sdcard/Download/rejoin_pro.py"

echo "=============================================="
echo "  DANG CAI DAT MOI TRUONG AUTO REJOIN TERMUX  "
echo "=============================================="

if [ ! -d "$HOME/storage/shared" ]; then
    echo "[1/4] Dang xin quyen truy cap bo nho..."
    termux-setup-storage
    sleep 4
fi

echo "[2/4] Dang cai dat Python va Curl..."
pkg update -y
DEBIAN_FRONTEND=noninteractive pkg upgrade -y \
    -o Dpkg::Options::="--force-confdef" \
    -o Dpkg::Options::="--force-confold"
pkg install -y python curl

echo "[3/4] Dang cai thu vien Python (requests, rich)..."
pip install --upgrade pip >/dev/null 2>&1
pip install requests rich

termux-wake-lock >/dev/null 2>&1

echo "[4/4] Dang tai file tool ve /sdcard/Download..."
mkdir -p /sdcard/Download
if curl -fSL "$TOOL_URL" -o "$TARGET_FILE"; then
    echo "=============================================="
    echo "  CAI DAT THANH CONG!                         "
    echo "  Da luu tool tai: $TARGET_FILE               "
    echo "  Bay gio hay dan Command 2 de chay tool.     "
    echo "=============================================="
else
    echo "[LOI] Khong tai duoc file tool. Kiem tra lai ten file rejoin_pro.py tren GitHub!"
fi
