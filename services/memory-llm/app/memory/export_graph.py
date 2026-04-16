import os
import json
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

# Default: <service-root>/exports/graph.json  (anchored to this file, not CWD)
_SERVICE_ROOT = Path(__file__).parent.parent.parent
GRAPH_PATH = Path(os.getenv("EXPORT_GRAPH_PATH", str(_SERVICE_ROOT / "exports" / "graph.json")))


def export_to_graph(facts: list, edges: list):
    """
    Write exports/graph.json in the Graphihy import format:

        {
            "nodes": [{ "id": "...", "label": "..." }],
            "edges": [{ "source": "...", "target": "...", "label": "..." }]
        }
    """
    GRAPH_PATH.parent.mkdir(parents=True, exist_ok=True)

    nodes = []
    for fact in facts:
        text = fact["text"]
        label = text[:45] + "…" if len(text) > 45 else text
        nodes.append({"id": str(fact["id"]), "label": label})

    graph_edges = []
    for edge in edges:
        graph_edges.append(
            {
                "source": str(edge["source_fact_id"]),
                "target": str(edge["target_fact_id"]),
                "label": edge["relation"],
            }
        )

    payload = {"nodes": nodes, "edges": graph_edges}
    GRAPH_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")
