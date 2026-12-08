#!/usr/bin/env bash
# One-off setup of the Vellum cloud server on a fresh Ubuntu 24.04 server in a UK data centre.
# Run as root:  curl -fsSL https://raw.githubusercontent.com/DanyCoding6/sonylaw-casebook/main/deploy/setup.sh | bash
set -euo pipefail
DIR=/opt/casebook

echo "== Updating the server and switching on automatic security updates"
export DEBIAN_FRONTEND=noninteractive
apt-get update -y && apt-get upgrade -y
apt-get install -y docker.io docker-compose-v2 git ufw unattended-upgrades fail2ban
dpkg-reconfigure -f noninteractive unattended-upgrades
systemctl enable --now docker fail2ban

echo "== Firewall: only SSH and web traffic"
ufw allow OpenSSH && ufw allow 80/tcp && ufw allow 443/tcp && ufw --force enable

mkdir -p $DIR/data $DIR/secrets && cd $DIR
[ -d src ] || git clone -q https://github.com/DanyCoding6/sonylaw-casebook.git src
cp src/deploy/docker-compose.yml src/deploy/Caddyfile .
if [ ! -f .env ]; then
  cp src/deploy/.env.example .env
  read -rp "Web address for Vellum (e.g. vellum.sonylaw.com): " DOMAIN </dev/tty
  sed -i "s/^CASEBOOK_DOMAIN=.*/CASEBOOK_DOMAIN=$DOMAIN/" .env
fi
chmod 600 .env
chown -R 1000:1000 data secrets && chmod 700 data secrets

echo "== Building and starting Vellum (takes a few minutes the first time)"
bash src/deploy/update.sh --force

echo "== New versions install themselves at 3am"
( crontab -l 2>/dev/null | grep -v casebook-update; echo "0 3 * * * bash $DIR/src/deploy/update.sh # casebook-update" ) | crontab -

for i in $(seq 1 30); do [ -f secrets/casebook.key ] && break; sleep 2; done
echo
echo "================================================================"
echo " IMPORTANT: copy this encryption key into the firm's password"
echo " manager now. Without it, backups can never be opened."
echo
cat secrets/casebook.key 2>/dev/null; echo
echo "================================================================"
[ -f secrets/setup-code ] && echo "Set-up code for creating the admin account: $(cat secrets/setup-code)"
echo "Done. Open https://$(grep CASEBOOK_DOMAIN .env | cut -d= -f2) and create the admin account."
