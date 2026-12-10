#!/bin/bash
# One broker and controller in one process. Clients reach it only over TLS with a SCRAM login; the plain listeners are
# bound to the container's own loopback address.
set -euo pipefail

cat >/tmp/server.properties <<PROPERTIES
process.roles=broker,controller
node.id=1
controller.quorum.voters=1@localhost:9094
controller.listener.names=CONTROLLER
inter.broker.listener.name=INTERNAL
listeners=CLIENTS://:9093,INTERNAL://localhost:9092,CONTROLLER://localhost:9094
advertised.listeners=CLIENTS://kafka:9093,INTERNAL://localhost:9092
listener.security.protocol.map=CLIENTS:SASL_SSL,INTERNAL:PLAINTEXT,CONTROLLER:PLAINTEXT
sasl.enabled.mechanisms=SCRAM-SHA-512
listener.name.clients.scram-sha-512.sasl.jaas.config=org.apache.kafka.common.security.scram.ScramLoginModule required;
ssl.keystore.type=PEM
ssl.keystore.location=/certs/kafka.pem
log.dirs=/var/lib/kafka/data
# A misspelt topic is an error, not a new topic.
auto.create.topics.enable=false
offsets.topic.replication.factor=1
transaction.state.log.replication.factor=1
transaction.state.log.min.isr=1
group.initial.rebalance.delay.ms=0
PROPERTIES

# The login is made when the empty volume is formatted; a volume formatted before is left as it is.
/opt/kafka/bin/kafka-storage.sh format --ignore-formatted --cluster-id bmV3cy1leGFtcGxlLTAwMQ \
    --config /tmp/server.properties --add-scram "SCRAM-SHA-512=[name=$KAFKA_USERNAME,password=$KAFKA_PASSWORD]"
exec /opt/kafka/bin/kafka-server-start.sh /tmp/server.properties
