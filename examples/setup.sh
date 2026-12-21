#!/bin/sh
# Makes what `compose.yaml` needs and no repository may hold: passwords, hop tokens, and Kafka's certificate.
#
#   examples/setup.sh [directory]      default: local
#
# Writes <directory>/.env (for `docker compose --env-file`), certs/, consumers.yaml and authors.yaml. Run it again after
# an upgrade: it keeps every secret and certificate, adds the secrets a new release needs, and takes the new pipeline
# image.
set -eu
umask 022

root=$(cd "$(dirname "$0")/.." && pwd)
mkdir -p "${1:-$root/local}/certs"
dir=$(cd "${1:-$root/local}" && pwd)
# Containers run as other users, so the files inside are readable; the directory itself is its owner's alone.
chmod 700 "$dir"
echo '*' >"$dir/.gitignore"

secret() { openssl rand -hex 24; }

if [ ! -f "$dir/secrets.env" ]; then
    feed_password=$(secret)
    cat >"$dir/consumers.yaml" <<YAML
- name: reader
  scope: feed
  password_sha256: "$(printf %s "$feed_password" | openssl dgst -sha256 | sed 's/.* //')"
YAML
    for name in KAFKA_PASSWORD POSTGRES_PASSWORD \
        SOURCING_DATABASE_PASSWORD STORY_DESK_DATABASE_PASSWORD CONSUMER_API_DATABASE_PASSWORD \
        SOURCING_HOP_TOKEN STORY_DESK_HOP_TOKEN CONSUMER_API_HOP_TOKEN; do
        echo "$name=$(secret)"
    done >"$dir/secrets.tmp"
    echo "FEED_PASSWORD=$feed_password" >>"$dir/secrets.tmp"
    mv "$dir/secrets.tmp" "$dir/secrets.env"
fi

# Added by later releases: made once, on the first run that lacks them. Postgres makes each service's database only on
# an empty volume, so an older install adds each new desk's by hand (README: "The reader's interests", "Digests").
for name in INTEREST_DESK_DATABASE_PASSWORD INTEREST_DESK_HOP_TOKEN AUTHOR_TOOLS_TOKEN \
    DIGEST_DESK_DATABASE_PASSWORD DIGEST_DESK_HOP_TOKEN; do
    grep -q "^$name=" "$dir/secrets.env" || echo "$name=$(secret)" >>"$dir/secrets.env"
done
if [ ! -f "$dir/authors.yaml" ]; then
    author_password=$(secret)
    cat >"$dir/authors.yaml" <<YAML
- name: author
  scope: author
  password_sha256: "$(printf %s "$author_password" | openssl dgst -sha256 | sed 's/.* //')"
YAML
    echo "AUTHOR_PASSWORD=$author_password" >>"$dir/secrets.env"
fi
if ! grep -q "^AUTHOR_TOOLS_STORIES_PASSWORD=" "$dir/secrets.env"; then
    tools_password=$(secret)
    cat >>"$dir/consumers.yaml" <<YAML
- name: author-tools
  scope: deliver
  password_sha256: "$(printf %s "$tools_password" | openssl dgst -sha256 | sed 's/.* //')"
YAML
    echo "AUTHOR_TOOLS_STORIES_PASSWORD=$tools_password" >>"$dir/secrets.env"
fi

if [ ! -f "$dir/certs/kafka.pem" ]; then
    work=$(mktemp -d)
    trap 'rm -rf "$work"' EXIT
    # An authority for this one broker; its key is not kept.
    openssl req -x509 -newkey rsa:2048 -nodes -sha256 -days 3650 -subj "/CN=local news broker authority" \
        -keyout "$work/ca.key" -out "$dir/certs/ca.pem" 2>/dev/null
    openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out "$work/kafka.key" 2>/dev/null
    openssl req -new -key "$work/kafka.key" -subj "/CN=kafka" -out "$work/kafka.csr"
    echo "subjectAltName=DNS:kafka,DNS:localhost" >"$work/names"
    openssl x509 -req -sha256 -days 3650 -in "$work/kafka.csr" -extfile "$work/names" \
        -CA "$dir/certs/ca.pem" -CAkey "$work/ca.key" -CAserial "$work/serial" -CAcreateserial \
        -out "$work/kafka.crt" 2>/dev/null
    cat "$work/kafka.key" "$work/kafka.crt" "$dir/certs/ca.pem" >"$dir/certs/kafka.pem"
fi

{
    echo "# Written by examples/setup.sh."
    echo "STACK_DIR=$dir"
    echo "BENTO_IMAGE=$(cat "$root/pipelines/BENTO_IMAGE")"
    cat "$dir/secrets.env"
} >"$dir/.env"
echo "$dir/.env is ready."
