import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

# Default: <service-root>/vault  (anchored to this file, not CWD)
_SERVICE_ROOT = Path(__file__).parent.parent.parent
VAULT_PATH = Path(os.getenv("EXPORT_VAULT_PATH", str(_SERVICE_ROOT / "vault")))


def export_to_obsidian(user_id: str, facts: list, edges: list):
    """
    Export every fact for a user as an individual Markdown note inside:
        vault/<userId>/facts/<factId>.md

    Related facts are linked with Obsidian [[wikilinks]].
    """
    target_dir = VAULT_PATH / user_id / "facts"
    target_dir.mkdir(parents=True, exist_ok=True)

    # Build adjacency: fact_id -> [(related_id, relation)]
    adj: dict[str, list] = {}
    for edge in edges:
        src = str(edge["source_fact_id"])
        tgt = str(edge["target_fact_id"])
        adj.setdefault(src, []).append((tgt, edge["relation"]))
        adj.setdefault(tgt, []).append((src, edge["relation"]))

    for fact in facts:
        fact_id = str(fact["id"])
        related = adj.get(fact_id, [])

        lines = [
            f"# {fact_id}",
            "",
            f"{fact['text']}",
            "",
            f"*Created: {fact['created_at']}  |  Updated: {fact['updated_at']}*",
            "",
        ]

        if related:
            lines += ["## Related", ""]
            for rel_id, relation in related:
                lines.append(f"- [[{rel_id}]] — *{relation}*")
            lines.append("")

        note = target_dir / f"{fact_id}.md"
        note.write_text("\n".join(lines), encoding="utf-8")

    # Also write an index note for the user
    index_lines = [
        f"# Memory Index — {user_id}",
        "",
        f"Total facts: {len(facts)}",
        "",
        "## All Facts",
        "",
    ]
    for fact in facts:
        fid = str(fact["id"])
        snippet = fact["text"][:60] + ("…" if len(fact["text"]) > 60 else "")
        index_lines.append(f"- [[facts/{fid}|{snippet}]]")

    index_path = VAULT_PATH / user_id / "index.md"
    index_path.write_text("\n".join(index_lines), encoding="utf-8")
