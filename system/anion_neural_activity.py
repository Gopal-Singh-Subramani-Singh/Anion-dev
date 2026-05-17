import time
import collections
from dataclasses import dataclass, field
from typing import List, Dict, Optional, Any
import uuid

@dataclass
class BrainNodeActivity:
    id: str
    events_per_min: int = 0
    current_task: str = ""
    health: float = 100.0
    status: str = "active"
    last_activity: float = 0.0

@dataclass
class BrainEdgeActivity:
    source: str
    target: str
    event_types: List[str] = field(default_factory=list)
    weight: float = 0.0
    last_activity: float = 0.0

@dataclass
class Pulse:
    id: str
    event_type: str
    path: List[Dict[str, Any]]
    started_at: float
    speed: float = 1.0
    intensity: float = 1.0

    def to_dict(self):
        return {
            "id": self.id,
            "event_type": self.event_type,
            "path": self.path,
            "started_at": self.started_at,
            "speed": self.speed,
            "intensity": self.intensity
        }

class NeuralActivityEngine:
    """Real event-driven neural activity from Anion subsystems."""
    
    def __init__(self, max_history=1000):
        self.max_history = max_history
        self._events = collections.deque(maxlen=self.max_history)
        self._pulses = collections.deque(maxlen=self.max_history)
        self._node_activity = {}
        self._edge_activity = {}
        
        self._path_mappings = {
            "assistant_request": [
                {"source": "window", "target": "awareness", "duration": 300},
                {"source": "awareness", "target": "router", "duration": 300},
                {"source": "router", "target": "core", "duration": 300},
                {"source": "core", "target": "prompt", "duration": 400},
                {"source": "prompt", "target": "model_hub", "duration": 500},
                {"source": "model_hub", "target": "core", "duration": 500}
            ],
            "semantic_query": [
                {"source": "semantic_fs", "target": "threads", "duration": 400},
                {"source": "threads", "target": "memory_db", "duration": 300},
                {"source": "memory_db", "target": "retrieval", "duration": 400},
                {"source": "retrieval", "target": "core", "duration": 300}
            ],
            "memory_query": [
                {"source": "core", "target": "memory_db", "duration": 300},
                {"source": "memory_db", "target": "retrieval", "duration": 300},
                {"source": "retrieval", "target": "core", "duration": 300}
            ],
            "action_plan": [
                {"source": "core", "target": "triage", "duration": 400},
                {"source": "triage", "target": "desktop", "duration": 400}
            ],
            "cross_device": [
                {"source": "cross_device", "target": "desktop", "duration": 500},
                {"source": "desktop", "target": "awareness", "duration": 300}
            ],
            "resource_alert": [
                {"source": "res_monitor", "target": "res_control", "duration": 300},
                {"source": "res_monitor", "target": "awareness", "duration": 300},
                {"source": "awareness", "target": "router", "duration": 300}
            ],
            "triage_snapshot": [
                {"source": "triage", "target": "time_travel", "duration": 400},
                {"source": "time_travel", "target": "db_snapshots", "duration": 400}
            ]
        }

    def emit_event(self, event_type: str, source: str, target: str, metadata: Optional[Dict] = None):
        """Emit a real system event to generate visual pulses."""
        ts = time.time()
        event = {
            "id": str(uuid.uuid4())[:8],
            "event_type": event_type,
            "source": source,
            "target": target,
            "metadata": metadata or {},
            "timestamp": ts
        }
        self._events.append(event)
        
        # Track node activity
        for node_id in [source, target]:
            if node_id not in self._node_activity:
                self._node_activity[node_id] = BrainNodeActivity(id=node_id)
            self._node_activity[node_id].events_per_min += 1
            self._node_activity[node_id].last_activity = ts
            if metadata and metadata.get("task"):
                self._node_activity[node_id].current_task = metadata["task"]
        
        # Track edge activity
        edge_key = f"{source}-{target}"
        if edge_key not in self._edge_activity:
            self._edge_activity[edge_key] = BrainEdgeActivity(source=source, target=target)
        self._edge_activity[edge_key].weight += 1
        self._edge_activity[edge_key].last_activity = ts
        if event_type not in self._edge_activity[edge_key].event_types:
            self._edge_activity[edge_key].event_types.append(event_type)

        # Generate multi-step pulse if we have a known mapping, else a simple pulse
        path = self._path_mappings.get(event_type, [{"source": source, "target": target, "duration": 400}])
        
        pulse = Pulse(
            id=event["id"],
            event_type=event_type,
            path=path,
            started_at=ts,
            intensity=min(1.5, 1.0 + (self._node_activity.get(source, BrainNodeActivity(id=source)).events_per_min / 50.0))
        )
        self._pulses.append(pulse)

    def get_recent_events(self, limit=100) -> List[Dict]:
        events = list(self._events)
        return events[-limit:] if limit > 0 else events
        
    def get_recent_pulses(self, limit=100, since: float = 0.0) -> List[Dict]:
        pulses = [p.to_dict() for p in self._pulses if p.started_at > since]
        return pulses[-limit:] if limit > 0 else pulses

    def get_active_flows(self):
        return [p.to_dict() for p in self._pulses if time.time() - p.started_at < 5.0]

    def get_node_activity(self, node_id: str) -> Optional[BrainNodeActivity]:
        return self._node_activity.get(node_id)

    def get_edge_activity(self, edge_id: str) -> Optional[BrainEdgeActivity]:
        return self._edge_activity.get(edge_id)
        
    def decay_activity(self):
        """Simulate natural decay of activity over time."""
        current_time = time.time()
        for node in self._node_activity.values():
            if current_time - node.last_activity > 60:
                node.events_per_min = max(0, int(node.events_per_min * 0.5))
        for edge in self._edge_activity.values():
            if current_time - edge.last_activity > 60:
                edge.weight = max(0.0, edge.weight * 0.8)

# Global engine instance
_engine = NeuralActivityEngine()

def get_engine() -> NeuralActivityEngine:
    return _engine
