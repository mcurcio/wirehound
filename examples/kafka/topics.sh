#!/bin/bash
# Creates each topic in the arguments that does not exist yet, through the same login the pipelines use.
set -euo pipefail

cat >/tmp/client.properties <<PROPERTIES
security.protocol=SASL_SSL
ssl.truststore.type=PEM
ssl.truststore.location=$KAFKA_CA_CERT
sasl.mechanism=$KAFKA_SASL_MECHANISM
sasl.jaas.config=org.apache.kafka.common.security.scram.ScramLoginModule required username="$KAFKA_USERNAME" password="$KAFKA_PASSWORD";
PROPERTIES

for topic in "$@"; do
    /opt/kafka/bin/kafka-topics.sh --bootstrap-server "$KAFKA_BOOTSTRAP_SERVERS" \
        --command-config /tmp/client.properties --create --if-not-exists --topic "$topic" --partitions 3
done
