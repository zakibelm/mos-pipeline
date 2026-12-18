#!/bin/sh
# Met en ligne les pages MOS (index.html et accueil.html) depuis ce dépôt, avec sauvegarde.
# Ne touche ni à nginx ni aux workflows n8n. À lancer sur le VPS, en root, depuis le dépôt à jour.
set -e
REPO=$(cd "$(dirname "$0")/.." && pwd)
WWW=/var/www/mos
BK=/root/backups/mos-www-$(date +%Y%m%d-%H%M%S)
mkdir -p "$BK"
for f in index.html accueil.html; do
  [ -f "$WWW/$f" ] && cp -p "$WWW/$f" "$BK/$f"
  cp "$REPO/web/$f" "$WWW/$f"
done
echo "Pages mises en ligne. Sauvegarde : $BK"
