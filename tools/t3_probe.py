#!/usr/bin/env python3
"""
Minimal UDP probe for scenario T3 (sequence number + send timestamp per packet).
    send: t3_probe.py send --dst IP --port P --sport S --rate 100 --count 3000
    recv: t3_probe.py recv --port P --duration 33 --out probe.csv
All hosts share one clock, so receive timestamps can be compared directly.
"""
import argparse
import csv
import socket
import struct
import time


def send(a):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("", a.sport))                  # fixed source port = one stable flow
    interval = 1.0 / a.rate
    nxt = time.time()
    for seq in range(a.count):
        s.sendto(struct.pack("!Id", seq, time.time()) + b"\0" * 32,
                 (a.dst, a.port))
        nxt += interval
        delay = nxt - time.time()
        if delay > 0:
            time.sleep(delay)


def recv(a):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("", a.port))
    s.settimeout(0.05)
    end = time.time() + a.duration
    rows = []
    while time.time() < end:
        try:
            data, _ = s.recvfrom(2048)
        except socket.timeout:
            continue
        now = time.time()
        seq, sent = struct.unpack("!Id", data[:12])
        rows.append((seq, sent, now))
    with open(a.out, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["seq", "send_ts", "recv_ts"])
        w.writerows(rows)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=["send", "recv"])
    p.add_argument("--dst", default="10.0.0.5")
    p.add_argument("--port", type=int, default=9000)
    p.add_argument("--sport", type=int, default=40000)
    p.add_argument("--rate", type=float, default=100)
    p.add_argument("--count", type=int, default=3000)
    p.add_argument("--duration", type=float, default=33)
    p.add_argument("--out", default="probe.csv")
    a = p.parse_args()
    send(a) if a.mode == "send" else recv(a)


if __name__ == "__main__":
    main()
