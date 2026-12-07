#!/usr/bin/env bash
set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
  echo "ERROR: root 権限で実行してください (sudo bash $0)" >&2
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IMAGE_DIR="/var/lib/home-files"
IMAGE_PATH="${IMAGE_DIR}/files.img"
IMAGE_SIZE_GB="50"
MIN_ROOT_HEADROOM_GB="40"
MOUNT_POINT="/mnt/files"
FS_LABEL="home-files"
SMB_USER="infra-admin"
FORCE_FORMAT=0
RESET_PASSWORD=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --size-gb)
      shift
      if [[ $# -eq 0 || ! "$1" =~ ^[1-9][0-9]*$ ]]; then
        echo "ERROR: --size-gb には正の整数 (GB) を指定してください" >&2
        exit 1
      fi
      IMAGE_SIZE_GB="$1"
      ;;
    --force-format) FORCE_FORMAT=1 ;;
    --reset-password) RESET_PASSWORD=1 ;;
    *)
      echo "Unknown option: $1" >&2
      exit 1
      ;;
  esac
  shift
done

echo "=== 1. 旧外付け USB SSD 用設定のクリーンアップ ==="
NEED_INITRAMFS=0
if [[ -f /etc/modprobe.d/usb-ssd-disable-uas.conf ]]; then
  rm -f /etc/modprobe.d/usb-ssd-disable-uas.conf
  NEED_INITRAMFS=1
  echo "Removed /etc/modprobe.d/usb-ssd-disable-uas.conf"
fi
if [[ -f /etc/udev/rules.d/99-usb-ssd-no-autosuspend.rules ]]; then
  rm -f /etc/udev/rules.d/99-usb-ssd-no-autosuspend.rules
  udevadm control --reload-rules
  echo "Removed /etc/udev/rules.d/99-usb-ssd-no-autosuspend.rules"
fi
if [[ "$NEED_INITRAMFS" -eq 1 ]]; then
  update-initramfs -u
fi
if grep -q "^# EXAMPLE 外付け USB SSD 480 GB temporary file server$" /etc/fstab; then
  sed -i '/^# EXAMPLE USB SSD temporary file server$/d' /etc/fstab
fi

echo "=== 2. 内蔵 SSD ループバックイメージ作成・ext4 フォーマット ==="
mkdir -p "$IMAGE_DIR"
chown root:root "$IMAGE_DIR"
chmod 0700 "$IMAGE_DIR"

if [[ ! -f "$IMAGE_PATH" ]]; then
  ROOT_AVAIL_GB="$(df -BG --output=avail / | tail -n1 | tr -dc '0-9')"
  REQUIRED_GB=$((IMAGE_SIZE_GB + MIN_ROOT_HEADROOM_GB))
  if (( ROOT_AVAIL_GB < REQUIRED_GB )); then
    echo "ERROR: / の空き容量が不足しています (avail=${ROOT_AVAIL_GB}G < required=${REQUIRED_GB}G)" >&2
    exit 1
  fi
  echo "事前確保イメージを作成します: ${IMAGE_PATH} (${IMAGE_SIZE_GB}G, / 空き ${ROOT_AVAIL_GB}G)"
  fallocate -l "${IMAGE_SIZE_GB}G" "$IMAGE_PATH"
  chown root:root "$IMAGE_PATH"
  chmod 0600 "$IMAGE_PATH"
else
  echo "既存イメージを使用します: ${IMAGE_PATH} ($(du -h "$IMAGE_PATH" | awk '{print $1}'))"
  chown root:root "$IMAGE_PATH"
  chmod 0600 "$IMAGE_PATH"
fi

CURRENT_FSTYPE="$(blkid -s TYPE -o value "$IMAGE_PATH" || true)"
CURRENT_LABEL="$(blkid -s LABEL -o value "$IMAGE_PATH" || true)"

if [[ "$FORCE_FORMAT" -eq 1 || "$CURRENT_FSTYPE" != "ext4" || "$CURRENT_LABEL" != "$FS_LABEL" ]]; then
  if mountpoint -q "$MOUNT_POINT"; then
    echo "Unmounting ${MOUNT_POINT} before format..."
    umount "$MOUNT_POINT"
  fi
  echo "ext4 (label=${FS_LABEL}) でフォーマットします..."
  mkfs.ext4 -F -m 1 -L "$FS_LABEL" "$IMAGE_PATH"
else
  echo "既に ext4 (label=${FS_LABEL}) で初期化済みのためフォーマットをスキップします。"
fi

echo "=== 3. /etc/fstab 登録と /mnt/files マウント ==="
mkdir -p "$MOUNT_POINT"
if ! mountpoint -q "$MOUNT_POINT"; then
  # 未マウント時に OS SSD 側へ誤書き込みされないようマウントポイントを read-only 化
  chown root:root "$MOUNT_POINT"
  chmod 0555 "$MOUNT_POINT"
fi

FSTAB_LINE="${IMAGE_PATH} ${MOUNT_POINT} ext4 loop,defaults,noatime,nofail 0 2"
if grep -qE "[[:space:]]${MOUNT_POINT}[[:space:]]" /etc/fstab; then
  sed -i "\|[[:space:]]${MOUNT_POINT}[[:space:]]|c\\${FSTAB_LINE}" /etc/fstab
else
  printf '\n# Internal SSD fixed-size loopback temporary file server\n%s\n' "$FSTAB_LINE" >> /etc/fstab
fi

systemctl daemon-reload
if ! mountpoint -q "$MOUNT_POINT"; then
  mount "$MOUNT_POINT"
fi
if ! mountpoint -q "$MOUNT_POINT"; then
  echo "ERROR: ${MOUNT_POINT} のマウントに失敗しました" >&2
  exit 1
fi
MOUNTED_FS="$(findmnt -n -o FSTYPE "$MOUNT_POINT")"
if [[ "$MOUNTED_FS" != "ext4" ]]; then
  echo "ERROR: ${MOUNT_POINT} のファイルシステム種別が想定外です (${MOUNTED_FS})" >&2
  exit 1
fi

mkdir -p "${MOUNT_POINT}/share" "${MOUNT_POINT}/important"
chown "${SMB_USER}:${SMB_USER}" "$MOUNT_POINT" "${MOUNT_POINT}/share" "${MOUNT_POINT}/important"
chmod 0750 "$MOUNT_POINT" "${MOUNT_POINT}/share" "${MOUNT_POINT}/important"

echo "=== 4. Samba 導入・設定 ==="
if ! dpkg -s samba >/dev/null 2>&1; then
  DEBIAN_FRONTEND=noninteractive apt-get update
  DEBIAN_FRONTEND=noninteractive apt-get install -y samba
fi

if [[ ! -f /etc/samba/smb.conf.orig && -f /etc/samba/smb.conf ]]; then
  cp -a /etc/samba/smb.conf /etc/samba/smb.conf.orig
fi
install -m 0644 "${SCRIPT_DIR}/smb.conf" /etc/samba/smb.conf
testparm -s >/dev/null

mkdir -p /etc/systemd/system/smbd.service.d
cat > /etc/systemd/system/smbd.service.d/10-after-tailscaled.conf <<'EOF'
[Unit]
After=network-online.target tailscaled.service mnt-files.mount
Wants=network-online.target tailscaled.service

[Service]
ExecStartPre=/bin/sh -c 'for i in $(seq 1 15); do ip -4 addr show dev tailscale0 2>/dev/null | grep -q "inet " && exit 0; sleep 1; done; exit 0'
EOF

systemctl daemon-reload
systemctl disable --now nmbd.service 2>/dev/null || true
systemctl enable --now smbd.service
systemctl restart smbd.service

echo "=== 5. Avahi SMB 広告設定 (LAN 検出用) ==="
if [[ -d /etc/avahi/services ]]; then
  install -m 0644 "${SCRIPT_DIR}/samba.avahi.service" /etc/avahi/services/samba.service
  systemctl reload-or-restart avahi-daemon.service || true
fi

echo "=== 6. UFW ファイアウォール設定 (445/tcp を LAN・Tailscale のみ許可) ==="
ufw allow in on eno1 from 192.168.50.0/24 to any port 445 proto tcp comment 'Samba LAN'
ufw allow in on tailscale0 to any port 445 proto tcp comment 'Samba Tailscale'

echo "=== 7. Samba ユーザー (${SMB_USER}) パスワード設定 ==="
if [[ "$RESET_PASSWORD" -eq 1 ]] || ! pdbedit -L | grep -q "^${SMB_USER}:"; then
  echo "Samba 接続用のパスワードを設定してください (ユーザー: ${SMB_USER})"
  smbpasswd -a "$SMB_USER"
  smbpasswd -e "$SMB_USER"
else
  echo "Samba ユーザー ${SMB_USER} は登録済みです (変更時は --reset-password を付けて実行)"
fi

echo "=== 8. 構築結果の検証 ==="
df -h / "$MOUNT_POINT"
echo "--- Mount options ---"
findmnt "$MOUNT_POINT"
echo "--- Loop device ---"
losetup -j "$IMAGE_PATH"
echo "--- Listening SMB ports ---"
ss -tlnp | grep ':445 ' || true
echo "--- UFW ---"
ufw status numbered
echo "=== 完了 ==="
