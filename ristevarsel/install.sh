#!/bin/bash
# Installerer ristevarslet på Listmonk-serveren (2.28.113.55). Køres som root af Jesper.
# Rollback: systemctl disable --now ristevarsel.timer; rm /etc/systemd/system/ristevarsel.*; slet API-brugeren i Listmonk.
set -euo pipefail
B=https://k.kaffesyndikatet.dk/ristevarsel
echo "== Ristevarsel: installation"
command -v python3 >/dev/null || { echo "python3 mangler"; exit 1; }
curl -fsSL "$B/ristevarsel.py?t=$(date +%s)" -o /opt/listmonk/ristevarsel.py
chmod 755 /opt/listmonk/ristevarsel.py
mkdir -p /var/lib/ristevarsel
if [ ! -s /etc/ristevarsel.env ]; then
  read -r -p "Listmonk API-brugernavn [ristevarsel]: " U; U=${U:-ristevarsel}
  read -r -s -p "Token (vises ikke): " T; echo
  umask 077; printf 'LISTMONK_USER=%s\nLISTMONK_TOKEN=%s\n' "$U" "$T" > /etc/ristevarsel.env
fi
chmod 600 /etc/ristevarsel.env
cat > /etc/systemd/system/ristevarsel.service <<'U'
[Unit]
Description=Ristevarsel: mail til listen Ristevarsel efter ny ristning
After=network-online.target listmonk.service
[Service]
Type=oneshot
Environment=TZ=Europe/Copenhagen
ExecStart=/usr/bin/python3 /opt/listmonk/ristevarsel.py koer
U
cat > /etc/systemd/system/ristevarsel.timer <<'U'
[Unit]
Description=Ristevarsel hvert 5. minut
[Timer]
OnBootSec=2min
OnUnitActiveSec=5min
Persistent=true
[Install]
WantedBy=timers.target
U
echo "== API-test"
TZ=Europe/Copenhagen python3 - <<'P'
import sys; sys.path.insert(0,'/opt/listmonk'); import ristevarsel as r
print("lister:", [l["name"] for l in r.api("GET","/api/lists?per_page=50")["data"]["results"]])
P
echo "== Sådan ser mailen ud nu"
TZ=Europe/Copenhagen python3 /opt/listmonk/ristevarsel.py vis | head -3
echo "== Testmail til kontroladressen"
TZ=Europe/Copenhagen python3 /opt/listmonk/ristevarsel.py test | tail -1
systemctl daemon-reload
systemctl enable --now ristevarsel.timer
systemctl list-timers ristevarsel.timer --no-pager | head -3
echo "== Færdig. Skriv 'installeret' i chatten."
