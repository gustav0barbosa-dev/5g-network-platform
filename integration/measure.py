"""Vazao e latencia de uma simulacao ja transmitida, a partir do banco e do Kafka.

Uso: python measure.py ID_DA_SIMULACAO, com KAFKA_BOOTSTRAP_SERVERS e DATABASE_URL
(postgresql://...) definidos.

Latencia: do envio da medicao que abriu o incidente (hora gravada na mensagem do Kafka) ate a criacao dele no
banco. Inclui a espera da marca d'agua. Os relogios do Kafka e do banco precisam ser o mesmo, como em
uma maquina so.
"""

import json
import os
import sys
import uuid
from datetime import UTC, datetime

import numpy as np
import psycopg
from confluent_kafka import OFFSET_BEGINNING, Consumer, KafkaError, TopicPartition

TOPIC = "network-metrics"

INCIDENTS = """
    SELECT c.cell_code, i.opened_at, i.created_at, i.classification, i.severity
    FROM incidents i JOIN cells c ON c.id = i.cell_id JOIN analysis_runs r ON r.id = i.analysis_run_id
    WHERE r.simulation_run_id = %s AND r.mode = 'stream' ORDER BY i.created_at
"""
STORED = """
    SELECT count(*), extract(epoch FROM max(created_at) - min(created_at))
    FROM network_metrics WHERE simulation_run_id = %s
"""
ANALYSIS = """
    SELECT status, extract(epoch FROM updated_at - (
        SELECT min(created_at) FROM network_metrics m WHERE m.simulation_run_id = r.simulation_run_id))
    FROM analysis_runs r WHERE simulation_run_id = %s AND mode = 'stream'
"""


def sent_at(run_id: str) -> dict[tuple[str, datetime], datetime]:
    """Hora do primeiro envio de cada medicao."""
    consumer = Consumer(
        {
            "bootstrap.servers": os.environ["KAFKA_BOOTSTRAP_SERVERS"],
            "group.id": uuid.uuid4().hex,
            "enable.auto.commit": False,
            "enable.partition.eof": True,
        }
    )
    partitions = consumer.list_topics(TOPIC, timeout=15).topics[TOPIC].partitions
    consumer.assign([TopicPartition(TOPIC, partition, OFFSET_BEGINNING) for partition in partitions])
    found, ended = {}, set()
    while len(ended) < len(partitions):
        for message in consumer.consume(5000, 1):
            if message.error():
                if message.error().code() == KafkaError._PARTITION_EOF:
                    ended.add(message.partition())
                continue
            if not message.value():
                continue
            event = json.loads(message.value())
            if event.get("simulation_run_id") == run_id:
                key = event["cell_code"], datetime.fromisoformat(event["timestamp"])
                found.setdefault(key, datetime.fromtimestamp(message.timestamp()[1] / 1000, UTC))
    consumer.close()
    return found


def main(run_id: str) -> None:
    sent = sent_at(run_id)
    with psycopg.connect(os.environ["DATABASE_URL"], options="-c timezone=utc") as connection:
        stored, storing = connection.execute(STORED, [run_id]).fetchone()
        analysis = connection.execute(ANALYSIS, [run_id]).fetchone()
        incidents = connection.execute(INCIDENTS, [run_id]).fetchall()
    print(f"Medições enviadas: {len(sent)}; gravadas: {stored}; perdidas: {len(sent) - stored}")
    print(f"Gravação: {float(storing):.1f} s, {stored / max(float(storing), 0.001):.0f} por segundo")
    if analysis:
        status, seconds = analysis
        print(f"Análise {status}: {float(seconds):.1f} s da primeira medição gravada à última mudança")
    waits = []
    for cell, opened, created, classification, severity in incidents:
        # A avaliacao final acontece depois da ultima medicao detectada, e pode cair em uma medicao ausente.
        if moment := sent.get((cell, opened)):
            waits.append((created - moment).total_seconds())
            if len(incidents) <= 10:
                label = f"{cell} {classification} {severity}"
                print(f"  {label}, aberto em {opened:%d/%m %H:%M}: {waits[-1]:.1f} s")
    if waits:
        middle, high = np.percentile(waits, [50, 95])
        print(f"Da medição ao incidente, {len(waits)} incidentes: ", end="")
        print(f"mediana {middle:.1f} s, p95 {high:.1f} s, máximo {max(waits):.1f} s")


if __name__ == "__main__":
    main(sys.argv[1])
