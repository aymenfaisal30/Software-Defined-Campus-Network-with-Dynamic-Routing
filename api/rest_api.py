"""Tiny REST API that serves network state as JSON.
For now it reads a fake JSON file. Later it can read the real controller."""
import json
import os

from flask import Flask, jsonify

app = Flask(__name__)

DATA_FILE = os.path.join(
    os.path.dirname(__file__), "..", "data", "sample", "network_state.json"
)


def load_state():
    # Re-read the file every time, so edits show up instantly.
    with open(DATA_FILE) as f:
        return json.load(f)


@app.route("/state")
def state():
    return jsonify(load_state())


@app.route("/switches")
def switches():
    return jsonify(load_state()["switches"])


@app.route("/links")
def links():
    return jsonify(load_state()["links"])


@app.route("/flows")
def flows():
    return jsonify(load_state()["flows"])


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8080)
