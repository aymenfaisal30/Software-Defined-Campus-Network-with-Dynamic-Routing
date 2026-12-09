
import csv
import json
import time
import os
import sys
from pathlib import Path

from harness import Harness


SIZE = 50_000_000
REPETITIONS = 10

RESULTS = Path("results/t1_verified")
RESULTS.mkdir(parents=True, exist_ok=True)


SERVER = """
import socket
import json
import sys
import time

size = int(sys.argv[1])
port = int(sys.argv[2])

with socket.socket() as server:

    server.setsockopt(
        socket.SOL_SOCKET, socket.SO_REUSEADDR, 1
    )

    server.settimeout(180)
    server.bind(("0.0.0.0", port))
    server.listen(1)

    conn, addr = server.accept()

    with conn:

        conn.settimeout(180)

        received = 0
        start = time.monotonic()

        while received < size:

            data = conn.recv(
                min(65536, size - received)
            )

            if not data:
                break

            received += len(data)

        elapsed = time.monotonic() - start

        result = {
            "bytes_received": received,
            "seconds": elapsed,
            "throughput_mbps": received * 8 / elapsed / 1e6,
            "verified": received == size
        }

        conn.sendall(
            json.dumps(result).encode() + b"\\n"
        )

        print(json.dumps(result), flush=True)
"""


CLIENT = """
import socket
import json
import sys

ip = sys.argv[1]
size = int(sys.argv[2])
port = int(sys.argv[3])

with socket.socket() as client:

    client.settimeout(180)
    client.connect((ip, port))

    sent = 0
    block = b"x" * 65536

    while sent < size:

        chunk = block[:min(len(block), size - sent)]

        client.sendall(chunk)

        sent += len(chunk)

    client.shutdown(socket.SHUT_WR)

    response = b""

    while True:

        data = client.recv(4096)

        if not data:
            break

        response += data

    result = json.loads(response.decode())

    if result["bytes_received"] != size:
        raise RuntimeError("Incomplete transfer")

    if not result["verified"]:
        raise RuntimeError("Receiver verification failed")

    print(json.dumps(result), flush=True)
"""


def save_results(rows):

    with open(
        RESULTS / "t1_results.csv",
        "w",
        newline=""
    ) as f:

        writer = csv.writer(f)

        writer.writerow([
            "rep",
            "bytes_received",
            "throughput_mbps",
            "seconds"
        ])

        writer.writerows(rows)


def main():

    h = Harness(
        policy="hop",
        results_dir=str(RESULTS / "hop")
    )

    rows = []

    try:

        h.start()

        loss = h.warmup()

        print(f"PingAll loss: {loss}%", flush=True)

        if loss != 0:
            raise RuntimeError("Connectivity failed")

        for rep in range(1, REPETITIONS + 1):

            for attempt in range(1, 4):

                server = None
                client = None

                port = 5400 + rep * 10 + attempt

                try:

                    print(
                        f"Transfer {rep}/10 | Attempt {attempt}",
                        flush=True
                    )

                    server = h.host("srv1").popen(
                        [
                            sys.executable,
                            "-c",
                            SERVER,
                            str(SIZE),
                            str(port)
                        ],
                        stdout=-1,
                        stderr=-1
                    )

                    h._procs.append(server)

                    time.sleep(1)

                    client = h.host("h1").popen(
                        [
                            sys.executable,
                            "-c",
                            CLIENT,
                            h.host("srv1").IP(),
                            str(SIZE),
                            str(port)
                        ],
                        stdout=-1,
                        stderr=-1
                    )

                    h._procs.append(client)

                    out, err = client.communicate(
                        timeout=180
                    )

                    if client.returncode != 0:
                        raise RuntimeError(err.decode())

                    result = json.loads(out.decode())

                    server.communicate(timeout=10)

                    if server.returncode != 0:
                        raise RuntimeError("Receiver failed")

                    if result["bytes_received"] != SIZE:
                        raise RuntimeError("Incomplete transfer")

                    rows.append([
                        rep,
                        result["bytes_received"],
                        result["throughput_mbps"],
                        result["seconds"]
                    ])

                    with open(
                        RESULTS / f"rep{rep}.json",
                        "w"
                    ) as f:

                        json.dump(result, f, indent=2)

                    save_results(rows)

                    print(
                        f"PASS: {result['bytes_received']} bytes | "
                        f"{result['throughput_mbps']:.2f} Mbps | "
                        f"{result['seconds']:.2f} seconds",
                        flush=True
                    )

                    break

                except Exception as e:

                    print(f"Attempt failed: {e}", flush=True)

                    if attempt == 3:
                        raise

                finally:

                    for p in [client, server]:

                        if p is not None and p.poll() is None:

                            p.kill()
                            p.wait()

                time.sleep(2)

            time.sleep(2)

    finally:

        h.stop()

    assert len(rows) == REPETITIONS

    print("\nALL 10 VERIFIED TRANSFERS PASSED")

    print(
        "Total bytes received:",
        sum(row[1] for row in rows)
    )

    print(
        "Average throughput:",
        sum(row[2] for row in rows) / len(rows),
        "Mbps"
    )


if __name__ == "__main__":
    main()
