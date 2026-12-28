from confluent_kafka import KafkaError, KafkaException
from confluent_kafka.admin import AdminClient, NewTopic

from healer.settings import KafkaConfig


def ensure_topics(bootstrap: str, config: KafkaConfig) -> None:
    """Create the raw and dead-letter topics if they don't exist yet."""
    retention = {"retention.ms": str(config.retention_hours * 3600 * 1000)}
    topics = [
        NewTopic(config.topic, config.partitions, 1, config=retention),
        NewTopic(config.dlq_topic, 1, 1, config=retention),
    ]
    admin = AdminClient({"bootstrap.servers": bootstrap})
    for future in admin.create_topics(topics, request_timeout=30).values():
        try:
            future.result()
        except KafkaException as exc:
            if exc.args[0].code() != KafkaError.TOPIC_ALREADY_EXISTS:
                raise
