#!/usr/bin/env python3
"""
Anion Graph CLI — Visualizes semantic relationships in the terminal.

Queries the org.anion.v1.Graph D-Bus service to show how files in a 
directory relate to each other and to other system entities.
"""

import argparse
import json
import os
import sys
from typing import Dict, List, Any, Optional

try:
    from pydbus import SessionBus
    from rich.console import Console
    from rich.tree import Tree
    from rich.table import Table
    from rich.panel import Panel
    from rich import box
    from rich.style import Style
    from rich.text import Text
except ImportError as e:
    print(f"Error: Missing dependency. {e}")
    sys.exit(1)

# Color scheme for relationship types
REL_COLORS = {
    "semantic_similarity": "cyan",
    "co_usage": "green",
    "workspace_membership": "magenta",
    "co_opened": "yellow",
    "app_context": "blue",
    "visible_in": "dim white",
    "plan_query": "bold red",
    "search_result": "orange3",
}

class GraphCLI:
    def __init__(self):
        self.console = Console()
        try:
            self.bus = SessionBus()
            self.graph_svc = self.bus.get("org.anion.v1.Graph")
        except Exception:
            self.graph_svc = None

    def _get_relations(self, entity_id: str, entity_type: str = "file", limit: int = 5) -> List[Dict]:
        if not self.graph_svc:
            return []
        try:
            res_json = self.graph_svc.QueryRelated(entity_id, entity_type, limit)
            return json.loads(res_json)
        except Exception:
            return []

    def visualize_directory(self, root_dir: str, depth: int = 1, min_weight: float = 0.1):
        root_path = os.path.abspath(os.path.expanduser(root_dir))
        if not os.path.isdir(root_path):
            self.console.print(f"[red]Error: {root_path} is not a directory.[/red]")
            return

        self.console.print(Panel(f"[bold cyan]Anion Semantic Graph Visualizer[/bold cyan]\n[dim]Target: {root_path}[/dim]", box=box.ROUNDED))
        
        tree = Tree(f"[bold blue]📁 {os.path.basename(root_path)}[/bold blue]")
        
        # Walk immediate files
        try:
            items = sorted(os.listdir(root_path))
        except OSError as e:
            self.console.print(f"[red]Error listing directory: {e}[/red]")
            return

        for item in items:
            item_path = os.path.join(root_path, item)
            if os.path.isdir(item_path):
                node = tree.add(f"[bold blue]📁 {item}/[/bold blue]")
                # We could recurse here if depth > 1
            else:
                node = tree.add(f"[white]📄 {item}[/white]")
                
                # Query relationships for this file
                rels = self._get_relations(item_path, "file")
                for r in rels:
                    if r.get("weight", 0) < min_weight:
                        continue
                    
                    src_id = r.get("src_id")
                    dst_id = r.get("dst_id")
                    # Determine the "other" side of the edge
                    other_id = dst_id if src_id == item_path else src_id
                    other_type = r.get("dst_type") if src_id == item_path else r.get("src_type")
                    rel_type = r.get("relation_type", "related")
                    weight = r.get("weight", 1.0)
                    
                    color = REL_COLORS.get(rel_type, "white")
                    
                    # Simplify the other_id for display
                    display_id = os.path.basename(other_id) if "/" in str(other_id) else other_id
                    
                    node.add(Text.assemble(
                        (f" 🔗 {rel_type}: ", f"dim {color}"),
                        (f"{display_id}", f"bold {color}"),
                        (f" ({weight:.2f})", "dim")
                    ))

        self.console.print(tree)

    def show_stats(self):
        if not self.graph_svc:
            self.console.print("[red]D-Bus service org.anion.v1.Graph not found.[/red]")
            return
        
        # Note: GetEdges(since, type, limit)
        edges_json = self.graph_svc.GetEdges("", "", 10)
        edges = json.loads(edges_json)
        
        table = Table(title="Recent Graph Edges", box=box.SIMPLE)
        table.add_column("Type", style="cyan")
        table.add_column("Src", style="magenta")
        table.add_column("Dst", style="magenta")
        table.add_column("Weight", justify="right")
        
        for e in edges:
            table.add_row(
                e.get("relation_type"),
                os.path.basename(str(e.get("src_id"))),
                os.path.basename(str(e.get("dst_id"))),
                f"{e.get('weight', 0):.2f}"
            )
        
        self.console.print(table)

    def trigger_update(self, path: str):
        if not self.graph_svc:
            self.console.print("[red]D-Bus service org.anion.v1.Graph not found.[/red]")
            return

        with self.console.status(f"[bold yellow]Updating semantic graph for {path}...[/bold yellow]"):
            try:
                res_json = self.graph_svc.Update(path)
                res = json.loads(res_json)
                if res.get("ok"):
                    self.console.print(f"[bold green]✓ Update complete.[/bold green]")
                    self.console.print(f"  [dim]- Files scanned: {res.get('files_scanned')}[/dim]")
                    self.console.print(f"  [dim]- Edges ingested: {res.get('edges_ingested')}[/dim]")
                else:
                    self.console.print(f"[red]Error: {res.get('error', 'Unknown error')}[/red]")
            except Exception as e:
                self.console.print(f"[red]Failed to trigger update: {e}[/red]")

def main():
    parser = argparse.ArgumentParser(description="Visualize Anion relationship graph")
    parser.add_argument("path", nargs="?", default=".", help="Directory or file to visualize")
    parser.add_argument("--stats", action="store_true", help="Show general graph statistics")
    parser.add_argument("--update", "-u", action="store_true", help="Trigger a semantic refresh of the specified path")
    parser.add_argument("--weight", type=float, default=0.1, help="Minimum edge weight to display")
    
    args = parser.parse_args()
    
    cli = GraphCLI()
    
    if args.stats:
        cli.show_stats()
    elif args.update:
        cli.trigger_update(args.path)
    else:
        cli.visualize_directory(args.path, min_weight=args.weight)

if __name__ == "__main__":
    main()
