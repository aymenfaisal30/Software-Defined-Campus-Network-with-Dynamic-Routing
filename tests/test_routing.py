import random
import networkx as nx
from controller.routing import compute_path, shortest_paths

DIAMOND = {
    "s5": {"s3": 1, "s4": 1},
    "s3": {"s5": 1, "s1": 1},
    "s4": {"s5": 1, "s1": 1},
    "s1": {"s3": 1, "s4": 1},
}
FLOW = ("10.0.0.1", "10.0.0.5", "UDP", 5000, 9000)


def test_hop_picks_lowest():
    assert compute_path(DIAMOND, "s5", "s1", "hop") == ["s5", "s3", "s1"]


def test_two_equal_paths_found():
    assert len(shortest_paths(DIAMOND, "s5", "s1")) == 2


def test_ecmp_picks_a_valid_path():
    path = compute_path(DIAMOND, "s5", "s1", "ecmp", FLOW)
    assert path in (["s5", "s3", "s1"], ["s5", "s4", "s1"])


def test_ecmp_is_repeatable():
    a = compute_path(DIAMOND, "s5", "s1", "ecmp", FLOW)
    b = compute_path(DIAMOND, "s5", "s1", "ecmp", FLOW)
    assert a == b


def test_access_switch_not_in_middle():
    g = {
        "s5": {"s6": 1, "s1": 5},
        "s6": {"s5": 1, "s1": 1},
        "s1": {"s5": 5, "s6": 1},
    }
    assert compute_path(g, "s5", "s1", "hop") == ["s5", "s1"]


def test_no_path_returns_none():
    g = {"s1": {}, "s2": {}}
    assert compute_path(g, "s1", "s2", "hop") is None


def test_matches_networkx_on_random_graphs():
    random.seed(1)
    nodes = ["s1", "s2", "s3", "s4", "s7", "s8"]
    for _ in range(50):
        G = nx.Graph()
        G.add_nodes_from(nodes)
        for i in range(len(nodes)):
            for j in range(i + 1, len(nodes)):
                if random.random() < 0.5:
                    G.add_edge(nodes[i], nodes[j], weight=random.randint(1, 9))
        graph = {n: {m: G[n][m]["weight"] for m in G[n]} for n in G}
        if not nx.has_path(G, "s1", "s8"):
            assert compute_path(graph, "s1", "s8", "hop") is None
            continue
        path = compute_path(graph, "s1", "s8", "hop")
        cost = sum(graph[path[i]][path[i + 1]] for i in range(len(path) - 1))
        assert cost == nx.shortest_path_length(G, "s1", "s8", weight="weight")