#!/bin/bash
# One database and one login per service, and no login on another's database. Runs once, on an empty volume; run by
# hand with ONLY=<database> it adds that one alone (a service a later release brings).
set -euo pipefail

add() {
    if [ -n "${ONLY:-}" ] && [ "$ONLY" != "$1" ]; then
        return 0
    fi
    psql -v ON_ERROR_STOP=1 -v name="$1" -v password="$2" --username postgres <<'SQL'
CREATE ROLE :"name" LOGIN PASSWORD :'password';
CREATE DATABASE :"name" OWNER :"name";
REVOKE CONNECT ON DATABASE :"name" FROM PUBLIC;
SQL
}

add sourcing "$SOURCING_DATABASE_PASSWORD"
add story_desk "$STORY_DESK_DATABASE_PASSWORD"
add consumer_api "$CONSUMER_API_DATABASE_PASSWORD"
add interest_desk "$INTEREST_DESK_DATABASE_PASSWORD"
add digest_desk "$DIGEST_DESK_DATABASE_PASSWORD"
