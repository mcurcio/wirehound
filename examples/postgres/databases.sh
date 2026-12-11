#!/bin/bash
# One database and one login per service, and no login on another's database. Runs once, on an empty volume.
set -euo pipefail

add() {
    psql -v ON_ERROR_STOP=1 -v name="$1" -v password="$2" --username postgres <<'SQL'
CREATE ROLE :"name" LOGIN PASSWORD :'password';
CREATE DATABASE :"name" OWNER :"name";
REVOKE CONNECT ON DATABASE :"name" FROM PUBLIC;
SQL
}

add sourcing "$SOURCING_DATABASE_PASSWORD"
add story_desk "$STORY_DESK_DATABASE_PASSWORD"
add consumer_api "$CONSUMER_API_DATABASE_PASSWORD"
