#!/bin/sh
set -eu

CDPATH= cd -P "$(dirname "$0")"
if [ ! -f .env ]; then
    (set -C; cat .env.example > .env)
fi
if [ "$#" -eq 0 ]; then
    set -- up --build -d --wait
fi
exec docker compose --profile demo "$@"
