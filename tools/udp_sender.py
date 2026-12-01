"""Sends numbered UDP packets at a fixed rate."""
import argparse
import socket
import struct
import time


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--ip", default="127.0.0.1", help="receiver IP address")
    p.add_argument("--port", type=int, default=9000)
    p.add_argument("--rate", type=int, default=100, help="packets per second")
    p.add_argument("--duration", type=float, default=10, help="seconds")
    a = p.parse_args()

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    total = int(a.rate * a.duration)
    interval = 1.0 / a.rate
    start = time.time()

    for seq in range(total):
        # packet = sequence number (4 bytes) + send time (8 bytes)
        msg = struct.pack("!Id", seq, time.time())
        sock.sendto(msg, (a.ip, a.port))
        delay = start + (seq + 1) * interval - time.time()
        if delay > 0:
            time.sleep(delay)

    print(f"Sent {total} packets to {a.ip}:{a.port}")


if __name__ == "__main__":
    main()