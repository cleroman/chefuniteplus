#!/usr/bin/env bash
# Commande de build Render : ./build.sh
set -o errexit
pip install -r requirements.txt
python manage.py collectstatic --noinput
python manage.py makemigrations core --noinput
python manage.py migrate --noinput
python manage.py seed || true
# Compte admin (variables ADMIN_EMAIL et ADMIN_PASSWORD definies dans Render) :
if [ -n "${ADMIN_EMAIL:-}" ] && [ -n "${ADMIN_PASSWORD:-}" ]; then
  python manage.py createadmin --email "$ADMIN_EMAIL" --password "$ADMIN_PASSWORD" || true
fi
