import hashlib
import heapq

# Access switches can only be the START or END of a trip, never the middle.
ACCESS = {"s5", "s6"}


def shortest_paths(graph, src, dst):
    """Find ALL cheapest paths from src to dst."""
    dist = {src: 0}          # cheapest known cost to reach each switch
    prev = {src: []}         # which switches lead to each switch cheaply
    queue = [(0, src)]

    while queue:
        d, node = heapq.heappop(queue)
        if d > dist.get(node, float("inf")):
            continue
        if node in ACCESS and node != src:
            continue         # do not travel THROUGH an access switch
        for nxt, cost in graph[node].items():
            nd = d + cost
            if nd < dist.get(nxt, float("inf")) - 1e-9:
                dist[nxt] = nd
                prev[nxt] = [node]
                heapq.heappush(queue, (nd, nxt))
            elif abs(nd - dist[nxt]) < 1e-9:
                prev[nxt].append(node)   # equal cost: remember both

    if dst not in dist:
        return []

    def build(node):
        if node == src:
            return [[src]]
        result = []
        for p in prev[node]:
            for path in build(p):
                result.append(path + [node])
        return result

    return build(dst)


def compute_path(graph, src, dst, policy="hop", flow=None):
    """
    policy "hop":  always pick the first path (lowest switch name)
    policy "ecmp": pick among equal paths using a hash of the flow
    policy "load": same as hop, but the graph weights already include load
    flow = (src_ip, dst_ip, protocol, src_port, dst_port)
    """
    paths = sorted(shortest_paths(graph, src, dst))
    if not paths:
        return None
    if policy == "ecmp" and flow is not None:
        h = int(hashlib.md5(str(flow).encode()).hexdigest(), 16)
        return paths[h % len(paths)]
    return paths[0]