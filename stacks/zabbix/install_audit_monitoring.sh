#!/usr/bin/env bash
# Idempotent root installer for Issue #12 (minimal auditd + 5-min Zabbix Trapper timer).
# Run from management terminal:
#   ssh -t infra-admin@100.64.0.10 'sudo /home/infra-admin/dev/home-infra/stacks/zabbix/install_audit_monitoring.sh'
set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
  echo "ERROR: run with sudo" >&2
  exit 1
fi

INFRA_HOME="/home/infra-admin"
INFRA_REPO="/home/infra-admin/dev/home-infra"

echo "=== 1. Install auditd ==="
apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y auditd

echo "=== 2. Deploy minimal auditd rules (/etc/audit/rules.d/99-home-infra.rules) ==="
mkdir -p /etc/audit/rules.d
cat > /etc/audit/rules.d/99-home-infra.rules <<EOF
# Managed by home-infra (Issue #12) - Minimal low-noise host audit rules
-D
-b 2048
-f 1

# 1. Secret files (write/attribute changes only)
-w ${INFRA_REPO}/stacks/authentik/.env -p wa -k home_infra_env
-w ${INFRA_REPO}/stacks/backup/.env -p wa -k home_infra_env
-w ${INFRA_REPO}/stacks/caddy/.env -p wa -k home_infra_env
-w ${INFRA_REPO}/stacks/data-platform/.env -p wa -k home_infra_env
-w ${INFRA_REPO}/stacks/echo-dashboard/.env -p wa -k home_infra_env
-w ${INFRA_REPO}/stacks/fleet/.env -p wa -k home_infra_env
-w ${INFRA_REPO}/stacks/n8n/.env -p wa -k home_infra_env
-w ${INFRA_REPO}/stacks/netbox/.env -p wa -k home_infra_env
-w ${INFRA_REPO}/stacks/opencode/.env -p wa -k home_infra_env
-w ${INFRA_REPO}/stacks/portal/.env -p wa -k home_infra_env
-w ${INFRA_REPO}/stacks/repolica/.env -p wa -k home_infra_env
-w ${INFRA_REPO}/stacks/zabbix/.env -p wa -k home_infra_env
-w ${INFRA_HOME}/.config/gh/hosts.yml -p wa -k gh_auth_write

# 2. SSH configuration & authorized keys
-w /etc/ssh/sshd_config -p wa -k ssh_config
-w /etc/ssh/sshd_config.d/ -p wa -k ssh_config
-w ${INFRA_HOME}/.ssh/authorized_keys -p wa -k ssh_auth_keys

# 3. Privilege / identity files
-w /etc/sudoers -p wa -k sudoers_change
-w /etc/sudoers.d/ -p wa -k sudoers_change
-w /etc/passwd -p wa -k identity_files
-w /etc/group -p wa -k identity_files
-w /etc/shadow -p wa -k identity_files

# 4. Interactive sudo & privilege escalation binaries
-a always,exit -F path=/usr/bin/sudo -F perm=x -F auid>=1000 -F auid!=unset -k sudo_exec
-a always,exit -F path=/usr/bin/su -F perm=x -F auid>=1000 -F auid!=unset -k priv_esc
-a always,exit -F path=/usr/bin/passwd -F perm=x -F auid>=1000 -F auid!=unset -k priv_esc
-a always,exit -F path=/usr/sbin/usermod -F perm=x -F auid>=1000 -F auid!=unset -k priv_esc
EOF
chmod 0640 /etc/audit/rules.d/99-home-infra.rules

echo "=== 3. Enable auditd & load rules ==="
systemctl enable --now auditd
augenrules --load
auditctl -l | head -n 35

echo "=== 4. Deploy 5-min systemd monitor timer ==="
cat > /etc/systemd/system/home-infra-audit-monitor.service <<EOF
[Unit]
Description=Push minimal host auditd counters to Zabbix Trapper
After=auditd.service docker.service

[Service]
Type=oneshot
ExecStart=/usr/bin/python3 ${INFRA_REPO}/stacks/zabbix/audit_to_zabbix.py
NoNewPrivileges=true
PrivateTmp=true
ProtectHome=read-only
EOF

cat > /etc/systemd/system/home-infra-audit-monitor.timer <<EOF
[Unit]
Description=Run home-infra auditd-to-Zabbix monitor every 5 minutes

[Timer]
OnBootSec=2min
OnUnitActiveSec=5min
AccuracySec=30s
Unit=home-infra-audit-monitor.service

[Install]
WantedBy=timers.target
EOF

systemctl daemon-reload
systemctl enable --now home-infra-audit-monitor.timer
systemctl start home-infra-audit-monitor.service
systemctl status auditd home-infra-audit-monitor.timer --no-pager
echo "=== DONE: auditd and Zabbix Trapper timer active ==="
