#!/usr/bin/env python3
"""
semantic_ranker.py — Phase S: Unified Semantic Ranking Engine

Provides a single, deterministic ranking layer used by:
  - search
  - similar
  - workspace
  - thread
  - time views

Ranking factors (weighted):
  - semantic_relevance:   vector cosine similarity
  - keyword_hit:          exact/partial text match
  - recency:              exponential decay from mtime
  - repeated_access:      session touch count
  - thread_centrality:    file's role in active threads
  - workspace_fit:        workspace membership strength
  - file_importance:      derived from graph degree + access

Deterministic: same input → same output.
Stable tie-breaking: score DESC → mtime DESC → canonical_path ASC.
"""

import math
import time
from typing import Any, Dict, List, Optional


# ═══════════════════════════════════════════════════════════════════════════
# Scoring Weights
# ═══════════════════════════════════════════════════════════════════════════

DEFAULT_WEIGHTS = {
    "semantic_relevance": 0.35,
    "keyword_hit": 0.10,
    "recency": 0.20,
    "repeated_access": 0.10,
    "thread_centrality": 0.10,
    "workspace_fit": 0.10,
    "file_importance": 0.05,
}


# ═══════════════════════════════════════════════════════════════════════════
# Score Functions
# ═══════════════════════════════════════════════════════════════════════════

def recency_score(mtime: float, now: float = 0.0, half_life_days: float = 14.0) -> float:
    """Exponential decay recency score. Returns [0, 1]."""
    if mtime <= 0:
        return 0.0
    if now <= 0:
        now = time.time()
    age_days = max(0, (now - mtime) / 86400.0)
    return math.exp(-0.693 * age_days / max(half_life_days, 0.01))


def keyword_score(query: str, text: str) -> float:
    """Score based on keyword overlap. Returns [0, 1]."""
    if not query or not text:
        return 0.0
    q_lower = query.lower()
    t_lower = text.lower()

    score = 0.0

    # Exact substring match bonus
    if q_lower in t_lower:
        score += 0.5

    # Per-term match
    terms = q_lower.split()
    if terms:
        hits = sum(1 for t in terms if len(t) > 2 and t in t_lower)
        score += 0.5 * (hits / len(terms))

    return min(1.0, score)


def repeated_access_score(touch_count: int, max_count: int = 20) -> float:
    """Score from repeated file access. Returns [0, 1]."""
    if touch_count <= 0:
        return 0.0
    return min(1.0, touch_count / max(max_count, 1))


def thread_centrality_score(
    membership_strength: float = 0.0,
    is_primary: bool = False,
    thread_count: int = 0,
) -> float:
    """Score from thread membership. Returns [0, 1]."""
    base = min(1.0, max(0.0, membership_strength))
    if is_primary:
        base = max(base, 0.6)
    if thread_count > 0:
        base = max(base, 0.3)
    return base


def workspace_fit_score(
    workspace_ids: list = None,
    target_workspace_id: int = 0,
    membership_weight: float = 0.0,
) -> float:
    """Score from workspace membership. Returns [0, 1]."""
    if target_workspace_id and workspace_ids and target_workspace_id in workspace_ids:
        return max(0.7, min(1.0, membership_weight))
    if workspace_ids:
        return 0.3
    return 0.0


def file_importance_score(
    graph_degree: int = 0,
    access_count: int = 0,
    max_degree: int = 50,
    max_access: int = 100,
) -> float:
    """Score from file importance signals. Returns [0, 1]."""
    degree_part = min(1.0, graph_degree / max(max_degree, 1)) * 0.6
    access_part = min(1.0, access_count / max(max_access, 1)) * 0.4
    return degree_part + access_part


# ═══════════════════════════════════════════════════════════════════════════
# Unified Ranker
# ═══════════════════════════════════════════════════════════════════════════

class SemanticRanker:
    """Unified ranking engine for all semantic filesystem projections.

    Usage:
        ranker = SemanticRanker()
        items = [
            {"file_id": "abc", "canonical_path": "/foo/bar.py", ...},
            ...
        ]
        ranked = ranker.rank(items, query="auth bug")
    """

    def __init__(self, weights: Dict[str, float] = None):
        self.weights = dict(DEFAULT_WEIGHTS)
        if weights:
            for k, v in weights.items():
                if k in self.weights:
                    self.weights[k] = float(v)

    def score_item(
        self,
        item: Dict[str, Any],
        query: str = "",
        now: float = 0.0,
        target_workspace_id: int = 0,
    ) -> float:
        """Compute a weighted hybrid score for a single item.

        Expected item keys:
          - semantic_sim: float (cosine similarity) [0,1]
          - canonical_path: str
          - last_modified: float (mtime)
          - summary: str
          - tags: list[str]
          - touch_count: int
          - membership_strength: float
          - is_primary_thread_file: bool
          - thread_count: int
          - linked_workspace_ids: list[int]
          - workspace_membership_weight: float
          - graph_degree: int
          - access_count: int
        """
        w = self.weights
        if now <= 0:
            now = time.time()

        # 1. Semantic relevance
        sem = max(0.0, min(1.0, float(item.get("semantic_sim", 0.0))))

        # 2. Keyword hit
        text_pool = " ".join([
            item.get("canonical_path", ""),
            item.get("summary", ""),
            " ".join(item.get("tags", [])),
        ])
        kw = keyword_score(query, text_pool) if query else 0.0

        # 3. Recency
        rec = recency_score(float(item.get("last_modified", 0)), now)

        # 4. Repeated access
        rep = repeated_access_score(int(item.get("touch_count", 0)))

        # 5. Thread centrality
        tc = thread_centrality_score(
            membership_strength=float(item.get("membership_strength", 0.0)),
            is_primary=bool(item.get("is_primary_thread_file", False)),
            thread_count=int(item.get("thread_count", 0)),
        )

        # 6. Workspace fit
        wf = workspace_fit_score(
            workspace_ids=item.get("linked_workspace_ids", []),
            target_workspace_id=target_workspace_id,
            membership_weight=float(item.get("workspace_membership_weight", 0.0)),
        )

        # 7. File importance
        fi = file_importance_score(
            graph_degree=int(item.get("graph_degree", 0)),
            access_count=int(item.get("access_count", 0)),
        )

        total = (
            w["semantic_relevance"] * sem +
            w["keyword_hit"] * kw +
            w["recency"] * rec +
            w["repeated_access"] * rep +
            w["thread_centrality"] * tc +
            w["workspace_fit"] * wf +
            w["file_importance"] * fi
        )

        return round(total, 8)

    def rank(
        self,
        items: List[Dict[str, Any]],
        query: str = "",
        k: int = 50,
        target_workspace_id: int = 0,
        min_score: float = 0.0,
    ) -> List[Dict[str, Any]]:
        """Rank items using unified scoring. Returns top-K, deterministically sorted.

        Tie-breaking: score DESC → last_modified DESC → canonical_path ASC.
        """
        now = time.time()
        scored = []

        for item in items:
            score = self.score_item(item, query=query, now=now,
                                    target_workspace_id=target_workspace_id)
            if score >= min_score:
                scored.append({
                    **item,
                    "rank_score": score,
                })

        # Deterministic sort
        scored.sort(key=lambda x: (
            -x["rank_score"],
            -float(x.get("last_modified", 0)),
            x.get("canonical_path", ""),
        ))

        # Deduplicate by file_id
        seen = set()
        deduped = []
        for item in scored:
            fid = item.get("file_id", item.get("canonical_path", ""))
            if fid not in seen:
                seen.add(fid)
                deduped.append(item)

        return deduped[:max(1, k)]
