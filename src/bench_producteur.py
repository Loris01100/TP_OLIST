"""Envoie 100 000 commandes factices et affiche débit, médiane et 99e centile.

Usage : python src/bench_producteur.py
Variables : KAFKA_BOOTSTRAP_SERVERS, BENCH_N (défaut 100000), BENCH_ACKS, BENCH_LINGER_MS, BENCH_COMPRESSION.
"""
import os
import time
from statistics import median

from confluent_kafka import Producer

N = int(os.environ.get("BENCH_N", "100000"))
BOOTSTRAP = os.environ.get("KAFKA_BOOTSTRAP_SERVERS", "kafka1:29092")
TOPIC = os.environ.get("BENCH_TOPIC", "bench")
latences: list[float] = []


def accuse(err, msg):
    if err is None and msg.latency() is not None:
        latences.append(msg.latency() * 1000)


def main() -> None:
    producteur = Producer({
        "bootstrap.servers": BOOTSTRAP,
        "acks": os.environ.get("BENCH_ACKS", "all"),
        "linger.ms": int(os.environ.get("BENCH_LINGER_MS", "20")),
        "compression.type": os.environ.get("BENCH_COMPRESSION", "lz4"),
        "enable.idempotence": os.environ.get("BENCH_ACKS", "all") == "all",
    })
    debut = time.perf_counter()
    for i in range(N):
        producteur.produce(TOPIC, key=f"bench-{i}".encode(), value=b'{"type":"bench"}', on_delivery=accuse)
        if i % 1000 == 0:
            producteur.poll(0)
    producteur.flush(120)
    duree = time.perf_counter() - debut
    if not latences:
        print(f"{N} messages en {duree:.1f}s, {N / duree:.0f} msg/s (latence non rapportée)")
        return
    triees = sorted(latences)
    print(f"débit {N / duree:.0f} msg/s | médiane {median(triees):.1f} ms | p99 {triees[int(len(triees) * 0.99) - 1]:.1f} ms")


if __name__ == "__main__":
    main()
