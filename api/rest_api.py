"""REST API that serves the controller's live network state as JSON.

The controller (controller/campus_controller.py) writes its state to a JSON
file every 0.5 s. This API re-reads that file on every request.

    Linux (real run):   python3 api/rest_api.py
    Windows test:       set SDN_STATE_FILE=data\\sample\\network_state.json
                        python api\\rest_api.py

If the live file does not exist (controller not running) the API falls back to
the sample file and says so in the "source" field, so fake data is never
mistaken for live data.
"""
import json
import os

from flask import Flask, jsonify

app = Flask(__name__)

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE_FILE = os.path.join(HERE, "..", "data", "sample", "network_state.json")
LIVE_FILE = os.environ.get("SDN_STATE_FILE", "/tmp/sdn_state.json")


def load_state():
    if os.path.exists(LIVE_FILE):
        path, source = LIVE_FILE, "live"
    else:
        path, source = SAMPLE_FILE, "sample (controller not running)"
    with open(path) as f:
        state = json.load(f)
    state["source"] = source
    return state


@app.errorhandler(Exception)
def on_error(err):
    return jsonify({"error": str(err)}), 503


@app.route("/state")
def state():
    return jsonify(load_state())


@app.route("/switches")
def switches():
    return jsonify(load_state().get("switches", []))


@app.route("/links")
def links():
    return jsonify(load_state().get("links", []))


@app.route("/flows")
def flows():
    return jsonify(load_state().get("flows", []))


@app.route("/hosts")
def hosts():
    return jsonify(load_state().get("hosts", {}))


@app.route("/events")
def events():
    return jsonify(load_state().get("events", []))


@app.route("/stats")
def stats():
    return jsonify(load_state().get("stats", {}))


if __name__ == "__main__":
    # The CLI viewer runs on the same machine, so local access is enough.
    app.run(host="127.0.0.1", port=8080)