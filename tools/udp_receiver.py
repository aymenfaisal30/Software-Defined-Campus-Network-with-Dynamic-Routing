"""Receives numbered UDP packets and writes a CSV log."""
import argparse
import csv
import socket
import struct
import time
import os

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=9000)
    p.add_argument("--out", default="probe_log.csv")
    p.add_argument("--timeout", type=float, default=5,
                   help="stop after this many silent seconds")
    a = p.parse_args()

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("0.0.0.0", a.port))
    print(f"Listening on port {a.port} ... start the sender now.")

    rows = []
    sock.settimeout(None)            # wait forever for the FIRST packet
    try:
        while True:
            data, _ = sock.recvfrom(2048)
            now = time.time()
            seq, sent = struct.unpack("!Id", data[:12])
            rows.append((seq, sent, now))
            sock.settimeout(a.timeout)   # after that, stop on silence
    except socket.timeout:
        pass

    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    with open(a.out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["seq", "send_time", "recv_time"])
        w.writerows(rows)

    if not rows:
        print("No packets received.")
        return

    seqs = {r[0] for r in rows}
    expected = max(seqs) + 1
    lost = expected - len(seqs)
    times = sorted(r[2] for r in rows)
    max_gap = max((times[i + 1] - times[i]) for i in range(len(times) - 1)) \
        if len(times) > 1 else 0
    print(f"Received {len(seqs)} of {expected} packets")
    print(f"Lost: {lost} ({100 * lost / expected:.1f}%)")
    print(f"Longest gap between packets: {max_gap * 1000:.0f} ms")
    print(f"Log saved to {a.out}")


if __name__ == "__main__":
    main()