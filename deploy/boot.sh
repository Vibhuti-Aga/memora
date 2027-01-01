#cloud-boothook
#!/bin/bash
set -eu
trap 'systemctl poweroff' ERR
cat >/etc/systemd/system/memora-stop.timer <<'UNIT'
[Unit]
Description=Stop the Memora instance two hours after boot
[Timer]
OnBootSec=2h
AccuracySec=1s
Unit=poweroff.target
[Install]
WantedBy=timers.target
UNIT
systemctl daemon-reload
systemctl enable memora-stop.timer
systemctl restart memora-stop.timer
systemctl is-active --quiet memora-stop.timer
systemctl show memora-stop.timer -p ActiveState -p Unit -p TimersMonotonic -p NextElapseUSecMonotonic | sed 's/^/MEMORA_TIMER /' >/dev/console
trap - ERR
systemctl enable --now --no-block amazon-ssm-agent
