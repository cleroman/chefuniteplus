#!/usr/bin/env bash
# Commande de build Render : ./build.sh
set -o errexit
pip install -r requirements.txt
python manage.py collectstatic --noinput
python manage.py makemigrations core --noinput
python manage.py migrate --noinput
python manage.py syncschema
python manage.py seed || true
# Compte admin (variables ADMIN_EMAIL et ADMIN_PASSWORD definies dans Render) :
if [ -n "${ADMIN_EMAIL:-}" ] && [ -n "${ADMIN_PASSWORD:-}" ]; then
  python manage.py createadmin --email "$ADMIN_EMAIL" --password "$ADMIN_PASSWORD" || true
fi
# Comptes de test (admin, dpg, dp, formateurs, apprenants de chaque niveau) : mettre CREATE_TEST_ACCOUNTS=1 dans Render.
# Mot de passe : TEST_PASSWORD (12 caracteres ou plus). A SUPPRIMER (variable a 0) avant la vraie mise en service.
if [ "${CREATE_TEST_ACCOUNTS:-0}" = "1" ]; then
  python manage.py testaccounts --password "${TEST_PASSWORD:-Chefunite2026!}"
fi
