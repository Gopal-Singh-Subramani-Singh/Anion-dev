#!/usr/bin/env python3
import sys
import json
from pydbus import SessionBus

def main():
    if len(sys.argv) < 2:
        print("Usage: anion_search_cli.py <query> [limit]")
        sys.exit(1)
        
    query = sys.argv[1]
    limit = 10
    if len(sys.argv) > 2:
        try:
            limit = int(sys.argv[2])
        except ValueError:
            pass

    try:
        bus = SessionBus()
        search_service = bus.get("org.anion.v1.Search")
        
        results_str = search_service.Search(query, limit)
        results = json.loads(results_str)
        
        print(f"--- Top {limit} results for '{query}' ---")
        for i, hit in enumerate(results):
            score = hit.get("score", 0.0)
            path = hit.get("path", "")
            snippet = hit.get("snippet", "").replace("\n", " ")[:100]
            print(f"{i+1}. [Score: {score:.3f}] {path}")
            print(f"   Snippet: {snippet}...\n")

    except Exception as e:
        print(f"Error executing search: {e}")

if __name__ == "__main__":
    main()
