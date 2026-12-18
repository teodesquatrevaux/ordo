#!/bin/sh
set -e
# Attend que PostgreSQL accepte les connexions
until pg_isready -h "${POSTGRES_HOST:-db}" -U "${POSTGRES_USER:-ordo}" -q; do
  echo "En attente de PostgreSQL…"; sleep 1
done
if [ "${SKIP_INIT:-0}" != "1" ]; then
  python manage.py migrate --noinput
  python manage.py collectstatic --noinput -v 0
  # Crée les rôles, les comptes et les données de démo si la base est vide
  python manage.py init_demo --si-vide
fi
exec "$@"
