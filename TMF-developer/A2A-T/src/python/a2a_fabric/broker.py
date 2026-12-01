"""Broker integration for Fabric-level broadcast notifications.

Provides an abstract broker interface with Kafka and MQTT implementations
for publishing fabric events (agent registration, catalog updates).
"""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from typing import Any, Callable


# Standard Fabric broadcast topics
FABRIC_TOPIC_AGENT = "fabric.agent"
FABRIC_TOPIC_TOOL = "fabric.tool"
FABRIC_TOPIC_RESOURCE = "fabric.resource"
FABRIC_TOPIC_MODEL = "fabric.model"

ALL_FABRIC_TOPICS = [
    FABRIC_TOPIC_AGENT,
    FABRIC_TOPIC_TOOL,
    FABRIC_TOPIC_RESOURCE,
    FABRIC_TOPIC_MODEL,
]


class BrokerInterface(ABC):
    """Abstract base for broker implementations."""

    @abstractmethod
    def publish(self, topic: str, message: dict[str, Any]) -> None:
        """Publish a message to a topic."""

    @abstractmethod
    def subscribe(self, topics: list[str], callback: Callable[[str, dict[str, Any]], None]) -> None:
        """Subscribe to topics with a callback."""

    @abstractmethod
    def unsubscribe(self, topics: list[str]) -> None:
        """Unsubscribe from topics."""


class InMemoryBroker(BrokerInterface):
    """In-memory broker for testing and single-process deployments."""

    def __init__(self) -> None:
        self._subscribers: dict[str, list[Callable]] = {}
        self._messages: list[tuple[str, dict[str, Any]]] = []

    def publish(self, topic: str, message: dict[str, Any]) -> None:
        self._messages.append((topic, message))
        for callback in self._subscribers.get(topic, []):
            callback(topic, message)

    def subscribe(self, topics: list[str], callback: Callable[[str, dict[str, Any]], None]) -> None:
        for topic in topics:
            if topic not in self._subscribers:
                self._subscribers[topic] = []
            self._subscribers[topic].append(callback)

    def unsubscribe(self, topics: list[str]) -> None:
        for topic in topics:
            self._subscribers.pop(topic, None)

    @property
    def messages(self) -> list[tuple[str, dict[str, Any]]]:
        """Get all published messages (for testing)."""
        return self._messages


class KafkaBroker(BrokerInterface):
    """Kafka broker implementation (requires kafka-python)."""

    def __init__(self, bootstrap_servers: str) -> None:
        self._bootstrap_servers = bootstrap_servers
        self._producer = None
        self._consumers: dict[str, Any] = {}

    def publish(self, topic: str, message: dict[str, Any]) -> None:
        try:
            from kafka import KafkaProducer
            if self._producer is None:
                self._producer = KafkaProducer(
                    bootstrap_servers=self._bootstrap_servers,
                    value_serializer=lambda v: json.dumps(v).encode("utf-8"),
                )
            self._producer.send(topic, message)
            self._producer.flush()
        except ImportError:
            raise RuntimeError("kafka-python is required for KafkaBroker")

    def subscribe(self, topics: list[str], callback: Callable[[str, dict[str, Any]], None]) -> None:
        try:
            from kafka import KafkaConsumer
            consumer = KafkaConsumer(
                *topics,
                bootstrap_servers=self._bootstrap_servers,
                value_deserializer=lambda v: json.loads(v.decode("utf-8")),
            )
            for topic in topics:
                self._consumers[topic] = consumer
        except ImportError:
            raise RuntimeError("kafka-python is required for KafkaBroker")

    def unsubscribe(self, topics: list[str]) -> None:
        for topic in topics:
            consumer = self._consumers.pop(topic, None)
            if consumer:
                consumer.close()


class MQTTBroker(BrokerInterface):
    """MQTT broker implementation (requires paho-mqtt)."""

    def __init__(self, host: str, port: int = 1883) -> None:
        self._host = host
        self._port = port
        self._client = None
        self._callbacks: dict[str, Callable] = {}

    def _ensure_client(self) -> Any:
        if self._client is None:
            try:
                import paho.mqtt.client as mqtt
                self._client = mqtt.Client()
                self._client.connect(self._host, self._port)
                self._client.loop_start()
            except ImportError:
                raise RuntimeError("paho-mqtt is required for MQTTBroker")
        return self._client

    def publish(self, topic: str, message: dict[str, Any]) -> None:
        client = self._ensure_client()
        client.publish(topic, json.dumps(message))

    def subscribe(self, topics: list[str], callback: Callable[[str, dict[str, Any]], None]) -> None:
        client = self._ensure_client()
        for topic in topics:
            self._callbacks[topic] = callback
            client.subscribe(topic)

    def unsubscribe(self, topics: list[str]) -> None:
        if self._client:
            for topic in topics:
                self._client.unsubscribe(topic)
                self._callbacks.pop(topic, None)


def publish_agent_event(
    broker: BrokerInterface,
    event_type: str,
    agent_data: dict[str, Any],
) -> None:
    """Publish an agent registration/deregistration event."""
    broker.publish(FABRIC_TOPIC_AGENT, {
        "eventType": event_type,
        "agentData": agent_data,
    })


def publish_catalog_event(
    broker: BrokerInterface,
    catalog_type: str,
    item_data: dict[str, Any],
) -> None:
    """Publish a catalog update event (tool, resource, or LLM)."""
    topic_map = {
        "tool": FABRIC_TOPIC_TOOL,
        "resource": FABRIC_TOPIC_RESOURCE,
        "llm": FABRIC_TOPIC_MODEL,
    }
    topic = topic_map.get(catalog_type, FABRIC_TOPIC_RESOURCE)
    broker.publish(topic, {
        "eventType": f"{catalog_type}_update",
        "itemData": item_data,
    })
