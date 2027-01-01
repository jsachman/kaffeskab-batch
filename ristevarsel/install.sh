#!/bin/bash
# Installerer ristevarslet på Listmonk-serveren (Debian 12). Køres som root af Jesper.
# 01-01-2027: opretter selv API-brugeren 'ristevarsel' med adgang til kun listen Ristevarsel. Nøglen vises aldrig.
# Rollback: systemctl disable --now ristevarsel.timer; rm /etc/systemd/system/ristevarsel.* /etc/ristevarsel.env
#           su postgres -c "psql -d listmonk -c \"DELETE FROM users WHERE username='ristevarsel'\""; systemctl restart listmonk
set -euo pipefail
B=${RV_BASE:-https://k.kaffesyndikatet.dk/ristevarsel}
P=/opt/listmonk/ristevarsel.py
export TZ=Europe/Copenhagen
echo "== 1/5 Henter programmet"
curl -fsSL "$B/ristevarsel.py?t=$(date +%s)" -o $P.ny
python3 -c "import ast,sys; ast.parse(open('$P.ny').read())" || { echo "FEJL: programmet passer ikke til serverens Python. Intet er ændret."; exit 1; }
mv $P.ny $P; chmod 755 $P; mkdir -p /var/lib/ristevarsel

echo "== 2/5 Adgang til Listmonk"
if [ ! -s /etc/ristevarsel.env ]; then
  T=$(python3 -c "import secrets; print(secrets.token_hex(24))")
  H=$(printf '%s' "$T" | sha256sum | cut -d' ' -f1)
  su postgres -s /bin/bash -c "cd /tmp && psql -q -v ON_ERROR_STOP=1 -d listmonk" <<SQL
BEGIN;
INSERT INTO roles (type, name, permissions) SELECT 'user', 'Ristevarsel', '{campaigns:get,campaigns:manage,campaigns:send,templates:get,subscribers:get}'
  WHERE NOT EXISTS (SELECT 1 FROM roles WHERE type='user' AND name='Ristevarsel');
INSERT INTO roles (type, name) SELECT 'list', 'Ristevarsel' WHERE NOT EXISTS (SELECT 1 FROM roles WHERE type='list' AND name='Ristevarsel' AND parent_id IS NULL);
INSERT INTO roles (type, parent_id, list_id, permissions) SELECT 'list', r.id, 2, '{list:get,list:manage}' FROM roles r
  WHERE r.type='list' AND r.name='Ristevarsel' AND r.parent_id IS NULL AND NOT EXISTS (SELECT 1 FROM roles x WHERE x.parent_id=r.id AND x.list_id=2);
INSERT INTO users (username, password_login, password, email, name, type, user_role_id, list_role_id, status)
  SELECT 'ristevarsel', false, '$H', 'ristevarsel@api', 'Ristevarsel', 'api',
    (SELECT id FROM roles WHERE type='user' AND name='Ristevarsel'), (SELECT id FROM roles WHERE type='list' AND name='Ristevarsel' AND parent_id IS NULL), 'enabled'
  ON CONFLICT (username) DO UPDATE SET password=EXCLUDED.password, status='enabled';
COMMIT;
SQL
  (umask 077; printf 'LISTMONK_USER=ristevarsel\nLISTMONK_TOKEN=%s\n' "$T" > /etc/ristevarsel.env)
  systemctl restart listmonk
  for i in $(seq 1 30); do curl -fs -o /dev/null http://127.0.0.1:9000/subscription/form && break; sleep 1; done
fi
chmod 600 /etc/ristevarsel.env
# Tom skabelon: hele udseendet ligger i layout.html
su postgres -s /bin/bash -c "cd /tmp && psql -q -v ON_ERROR_STOP=1 -d listmonk" <<'SQL'
INSERT INTO templates (name, type, subject, body) SELECT 'Ristevarsel, tom', 'campaign', '', '{{ template "content" . }}'
  WHERE NOT EXISTS (SELECT 1 FROM templates WHERE name='Ristevarsel, tom');
SQL
python3 - <<'PY'
import sys; sys.path.insert(0, '/opt/listmonk'); import ristevarsel as r
n = [l["name"] for l in r.api("GET", "/api/lists?per_page=50")["data"]["results"]]
print("Adgang til:", ", ".join(n)); assert n == ["Ristevarsel"], n
PY

echo "== 3/5 Mailen, som den ser ud nu"
V=$(python3 $P vis); echo "$V" | head -1; echo "$V" | tail -1

echo "== 4/5 Sender en testmail til dig"
python3 $P test | tail -1
python3 $P opdater-test | tail -1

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
[Install]
WantedBy=timers.target
U
systemctl daemon-reload

echo
echo "== 5/5 Åbn din indbakke, og læs mailen med [TEST] i emnet."
read -r -p "Er den rigtig? Skriv ja for at tage den i brug: " SVAR
if [ "$SVAR" = "ja" ]; then
  python3 $P opdater
  systemctl enable --now ristevarsel.timer >/dev/null 2>&1
  systemctl start ristevarsel.service
  journalctl -u ristevarsel.service -n 20 -o cat --no-pager | grep -E 'kampagne|FEJL|holdt' | tail -3 || true
  echo "== Færdig. Skriv 'installeret' i chatten."
else
  echo "== Ikke ændret. Et varsel, der allerede er planlagt, går ud med det gamle udseende. Skriv i chatten, hvad der skal rettes."
fi
