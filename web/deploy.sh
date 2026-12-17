#!/bin/sh
# Déploie la page d'accueil MOS et ses workflows depuis ce dépôt (à lancer sur le VPS, en root).
set -e
REPO=/opt/mos-pipeline
cp "$REPO/web/accueil.html" /var/www/mos/accueil.html
# nginx : autoriser les images (8 Mo) sur /api/mos/
for f in /etc/nginx/sites-available/mos.z12.agency /etc/nginx/sites-available/mos.xtream.space; do
  grep -q "client_max_body_size 8m" "$f" || sed -i 's#^\(\s*\)proxy_pass http://127.0.0.1:5678/webhook/mos/;#&\n\1client_max_body_size 8m;#' "$f"
done
nginx -t && nginx -s reload
# n8n : importer les workflows d'accueil (ils arrivent éteints, à publier dans l'éditeur)
docker exec -u root n8n sh -c 'rm -rf /tmp/mosweb && mkdir -p /tmp/mosweb'
for w in MOS-Accueil-Client MOS-Chat-Client; do docker cp "$REPO/n8n/$w.json" n8n:/tmp/mosweb/$w.json; done
docker exec n8n n8n import:workflow --separate --input=/tmp/mosweb
