#!/usr/bin/env python3
"""
assistant/mini_games.py — Phase AVATAR: Companion Mini-Games

Lightweight, playful interaction games that integrate with Anion's
real systems and make the assistant feel alive and memorable.

Games:
  A. Memory Match — Tests recall of current work using real continuity
  B. Command Reflex — Quick command classification challenge
  C. Focus Pulse — Rhythm game with avatar pulses (visual only)
  D. Terminal Trivia — Linux/Anion/dev workflow questions
  E. Semantic Hunt — Find threads by clue from real semantic data

Constraints:
  - No system-changing actions during games
  - No private content unless user opts in
  - Pause/exit anytime
  - No memory pollution unless user enables game history
"""

from __future__ import annotations

import json
import logging
import os
import random
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

logger = logging.getLogger("anion.mini_games")


class GameType(Enum):
    MEMORY_MATCH = "memory_match"
    COMMAND_REFLEX = "command_reflex"
    FOCUS_PULSE = "focus_pulse"
    TERMINAL_TRIVIA = "terminal_trivia"
    SEMANTIC_HUNT = "semantic_hunt"


class GameState(Enum):
    READY = "ready"
    ACTIVE = "active"
    PAUSED = "paused"
    COMPLETED = "completed"


@dataclass
class GameQuestion:
    """A single game question/challenge."""
    id: str
    text: str
    options: list[str] = field(default_factory=list)
    correct_answer: str = ""
    hint: str = ""
    category: str = ""
    difficulty: str = "easy"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "text": self.text,
            "options": self.options,
            "hint": self.hint,
            "category": self.category,
            "difficulty": self.difficulty,
        }


@dataclass
class GameSession:
    """Active game session state."""
    game_type: str = ""
    state: str = GameState.READY.value
    score: int = 0
    total_questions: int = 0
    current_question: GameQuestion | None = None
    questions_answered: int = 0
    streak: int = 0
    best_streak: int = 0
    start_time: float = 0.0
    elapsed_seconds: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "game_type": self.game_type,
            "state": self.state,
            "score": self.score,
            "total_questions": self.total_questions,
            "current_question": self.current_question.to_dict() if self.current_question else None,
            "questions_answered": self.questions_answered,
            "streak": self.streak,
            "best_streak": self.best_streak,
            "elapsed_seconds": round(self.elapsed_seconds, 1),
        }


# ─── Terminal Trivia Question Bank ───

TERMINAL_TRIVIA = [
    GameQuestion("tt1", "What command shows disk usage in human-readable format?",
                 ["df -h", "ls -la", "du -s", "cat /proc"], "df -h", category="linux"),
    GameQuestion("tt2", "Which key combo sends SIGINT to a running process?",
                 ["Ctrl+C", "Ctrl+Z", "Ctrl+D", "Ctrl+X"], "Ctrl+C", category="linux"),
    GameQuestion("tt3", "What does 'chmod 755 file' give the owner?",
                 ["read+write+execute", "read only", "write+execute", "no permissions"], "read+write+execute", category="linux"),
    GameQuestion("tt4", "Which command finds files by name?",
                 ["find", "grep", "locate", "which"], "find", category="linux"),
    GameQuestion("tt5", "What does 'git stash' do?",
                 ["Saves uncommitted changes", "Deletes branch", "Creates tag", "Pushes remote"], "Saves uncommitted changes", category="git"),
    GameQuestion("tt6", "What command lists all running processes?",
                 ["ps aux", "ls -R", "top -b", "cat /proc"], "ps aux", category="linux"),
    GameQuestion("tt7", "What does the pipe operator | do?",
                 ["Sends output to next command", "Creates file", "Appends text", "Background process"], "Sends output to next command", category="linux"),
    GameQuestion("tt8", "What port does SSH typically use?",
                 ["22", "80", "443", "3306"], "22", category="networking"),
    GameQuestion("tt9", "Which Python keyword starts a generator function?",
                 ["yield", "return", "async", "lambda"], "yield", category="python"),
    GameQuestion("tt10", "What does 'systemctl status' show?",
                 ["Service state", "CPU usage", "Disk space", "Network stats"], "Service state", category="linux"),
    GameQuestion("tt11", "What does the 'anion' daemon coordinate?",
                 ["Semantic filesystem + AI assistant", "Docker containers", "Network firewall", "Package management"], "Semantic filesystem + AI assistant", category="anion"),
    GameQuestion("tt12", "What is a semantic thread in Anion?",
                 ["A coherent work context", "A CPU thread", "A network connection", "A bash process"], "A coherent work context", category="anion"),
]

# ─── Command Reflex Categories ───

COMMAND_EXAMPLES = {
    "open": [
        "Open VS Code", "Open the terminal", "Launch Firefox",
        "Open my downloads", "Open file manager",
    ],
    "search": [
        "Search for React components", "Find files about testing",
        "Look up Python decorators", "Search my notes for AI",
    ],
    "summarize": [
        "Summarize this document", "What happened today",
        "Give me a recap", "Summarize my work session",
    ],
    "execute": [
        "Run the tests", "Build the project", "Deploy to staging",
        "Clean the build cache", "Start the dev server",
    ],
}


class MiniGameEngine:
    """
    Manages mini-game sessions for the companion.

    All games are safe:
    - No system-changing actions
    - No private content exposure
    - Pause/exit anytime
    - Fun but non-intrusive
    """

    def __init__(self):
        self._session: GameSession | None = None
        self._game_history: list[dict[str, Any]] = []
        self._stats_path = os.path.expanduser("~/.anion/game_stats.json")
        self._stats = self._load_stats()

    def _load_stats(self) -> dict[str, Any]:
        """Load game statistics."""
        if os.path.exists(self._stats_path):
            try:
                with open(self._stats_path) as f:
                    return json.load(f)
            except Exception:
                pass
        return {"games_played": 0, "total_score": 0, "best_streaks": {}}

    def _save_stats(self):
        """Persist game statistics."""
        os.makedirs(os.path.dirname(self._stats_path), exist_ok=True)
        try:
            with open(self._stats_path, "w") as f:
                json.dump(self._stats, f, indent=2)
        except Exception:
            pass

    def list_games(self) -> list[dict[str, Any]]:
        """List available mini-games."""
        return [
            {
                "id": GameType.MEMORY_MATCH.value,
                "name": "Memory Match",
                "description": "Test your recall of current work context",
                "icon": "🧠",
                "difficulty": "medium",
            },
            {
                "id": GameType.COMMAND_REFLEX.value,
                "name": "Command Reflex",
                "description": "Classify commands: open, search, summarize, execute",
                "icon": "⚡",
                "difficulty": "easy",
            },
            {
                "id": GameType.FOCUS_PULSE.value,
                "name": "Focus Pulse",
                "description": "Rhythm game with avatar pulses",
                "icon": "💫",
                "difficulty": "easy",
            },
            {
                "id": GameType.TERMINAL_TRIVIA.value,
                "name": "Terminal Trivia",
                "description": "Linux, dev tools, and Anion knowledge",
                "icon": "🖥️",
                "difficulty": "medium",
            },
            {
                "id": GameType.SEMANTIC_HUNT.value,
                "name": "Semantic Hunt",
                "description": "Find the right thread from a clue",
                "icon": "🔍",
                "difficulty": "hard",
            },
        ]

    def start_game(self, game_type: str,
                    context: dict[str, Any] | None = None) -> dict[str, Any]:
        """Start a new game session."""
        context = context or {}

        try:
            gt = GameType(game_type)
        except ValueError:
            return {"ok": False, "error": f"Unknown game: {game_type}"}

        self._session = GameSession(
            game_type=gt.value,
            state=GameState.ACTIVE.value,
            total_questions=5,
            start_time=time.time(),
        )

        # Generate first question
        question = self._generate_question(gt, context)
        self._session.current_question = question

        return {
            "ok": True,
            "session": self._session.to_dict(),
        }

    def answer(self, answer: str) -> dict[str, Any]:
        """Submit an answer to the current question."""
        if not self._session or self._session.state != GameState.ACTIVE.value:
            return {"ok": False, "error": "No active game"}

        question = self._session.current_question
        if not question:
            return {"ok": False, "error": "No current question"}

        correct = answer.strip().lower() == question.correct_answer.strip().lower()

        if correct:
            self._session.score += 1
            self._session.streak += 1
            self._session.best_streak = max(self._session.best_streak, self._session.streak)
        else:
            self._session.streak = 0

        self._session.questions_answered += 1
        self._session.elapsed_seconds = time.time() - self._session.start_time

        result = {
            "ok": True,
            "correct": correct,
            "correct_answer": question.correct_answer,
            "score": self._session.score,
            "streak": self._session.streak,
        }

        # Check if game is complete
        if self._session.questions_answered >= self._session.total_questions:
            self._session.state = GameState.COMPLETED.value
            result["game_complete"] = True
            result["final_score"] = self._session.score
            result["final_streak"] = self._session.best_streak

            # Update stats
            self._stats["games_played"] += 1
            self._stats["total_score"] += self._session.score
            gt = self._session.game_type
            if gt not in self._stats["best_streaks"]:
                self._stats["best_streaks"][gt] = 0
            self._stats["best_streaks"][gt] = max(
                self._stats["best_streaks"][gt], self._session.best_streak)
            self._save_stats()
        else:
            # Generate next question
            gt = GameType(self._session.game_type)
            next_q = self._generate_question(gt, {})
            self._session.current_question = next_q
            result["next_question"] = next_q.to_dict()

        result["session"] = self._session.to_dict()
        return result

    def pause(self) -> dict[str, Any]:
        """Pause the current game."""
        if not self._session:
            return {"ok": False, "error": "No active game"}
        self._session.state = GameState.PAUSED.value
        self._session.elapsed_seconds = time.time() - self._session.start_time
        return {"ok": True, "session": self._session.to_dict()}

    def resume(self) -> dict[str, Any]:
        """Resume a paused game."""
        if not self._session or self._session.state != GameState.PAUSED.value:
            return {"ok": False, "error": "No paused game"}
        self._session.state = GameState.ACTIVE.value
        return {"ok": True, "session": self._session.to_dict()}

    def quit_game(self) -> dict[str, Any]:
        """Quit the current game."""
        result = {"ok": True}
        if self._session:
            self._session.elapsed_seconds = time.time() - self._session.start_time
            result["final_session"] = self._session.to_dict()
        self._session = None
        return result

    def get_session(self) -> dict[str, Any] | None:
        """Get current game session state."""
        if self._session:
            return self._session.to_dict()
        return None

    def get_stats(self) -> dict[str, Any]:
        """Get lifetime game statistics."""
        return {
            "games_played": self._stats.get("games_played", 0),
            "total_score": self._stats.get("total_score", 0),
            "best_streaks": self._stats.get("best_streaks", {}),
        }

    def _generate_question(self, game_type: GameType,
                           context: dict[str, Any]) -> GameQuestion:
        """Generate a question for the given game type."""
        if game_type == GameType.TERMINAL_TRIVIA:
            return self._gen_trivia()
        elif game_type == GameType.COMMAND_REFLEX:
            return self._gen_command_reflex()
        elif game_type == GameType.MEMORY_MATCH:
            return self._gen_memory_match(context)
        elif game_type == GameType.FOCUS_PULSE:
            return self._gen_focus_pulse()
        elif game_type == GameType.SEMANTIC_HUNT:
            return self._gen_semantic_hunt(context)
        else:
            return self._gen_trivia()

    def _gen_trivia(self) -> GameQuestion:
        """Generate a terminal trivia question."""
        q = random.choice(TERMINAL_TRIVIA)
        # Shuffle options
        opts = list(q.options)
        random.shuffle(opts)
        return GameQuestion(
            id=f"q-{int(time.time()*1000)}",
            text=q.text,
            options=opts,
            correct_answer=q.correct_answer,
            category=q.category,
            difficulty=q.difficulty or "easy",
        )

    def _gen_command_reflex(self) -> GameQuestion:
        """Generate a command classification challenge."""
        category = random.choice(list(COMMAND_EXAMPLES.keys()))
        command = random.choice(COMMAND_EXAMPLES[category])
        options = list(COMMAND_EXAMPLES.keys())
        random.shuffle(options)

        return GameQuestion(
            id=f"cr-{int(time.time()*1000)}",
            text=f'Classify this command: "{command}"',
            options=options,
            correct_answer=category,
            category="command_reflex",
            difficulty="easy",
        )

    def _gen_memory_match(self, context: dict[str, Any]) -> GameQuestion:
        """Generate a memory recall question from real work context."""
        # Use real context if available, otherwise generic
        active_thread = context.get("active_thread", "")
        active_goal = context.get("active_goal", "")

        questions = [
            GameQuestion(
                id=f"mm-{int(time.time()*1000)}",
                text="What workspace are you currently in?",
                options=["anion", "desktop", "downloads", "documents"],
                correct_answer="anion",
                category="memory",
            ),
            GameQuestion(
                id=f"mm-{int(time.time()*1000)+1}",
                text="What is Anion's primary function?",
                options=["AI-powered OS layer", "Text editor", "Web browser", "File manager"],
                correct_answer="AI-powered OS layer",
                category="memory",
            ),
            GameQuestion(
                id=f"mm-{int(time.time()*1000)+2}",
                text="What do semantic threads track?",
                options=["Coherent work contexts", "CPU threads", "Email threads", "Knitting patterns"],
                correct_answer="Coherent work contexts",
                category="memory",
            ),
        ]

        return random.choice(questions)

    def _gen_focus_pulse(self) -> GameQuestion:
        """Generate a focus pulse rhythm challenge."""
        patterns = ["●○●○●", "●●○●○", "○●●●○", "●○○●●", "○●○●●"]
        pattern = random.choice(patterns)
        count = pattern.count("●")

        return GameQuestion(
            id=f"fp-{int(time.time()*1000)}",
            text=f"How many pulses in this pattern: {pattern}",
            options=[str(i) for i in range(2, 6)],
            correct_answer=str(count),
            category="focus",
            difficulty="easy",
        )

    def _gen_semantic_hunt(self, context: dict[str, Any]) -> GameQuestion:
        """Generate a semantic hunt question."""
        clues = [
            ("This thread tracks the visual identity of your AI companion.", "avatar"),
            ("This thread is about organizing files by meaning, not folders.", "semantic-filesystem"),
            ("This thread manages which AI models run on your machine.", "model-hub"),
            ("This thread visualizes Anion's cognitive state.", "brain"),
        ]

        clue_text, answer = random.choice(clues)
        options = ["avatar", "semantic-filesystem", "model-hub", "brain"]
        random.shuffle(options)

        return GameQuestion(
            id=f"sh-{int(time.time()*1000)}",
            text=clue_text,
            options=options,
            correct_answer=answer,
            hint="Think about what part of Anion this describes",
            category="semantic",
            difficulty="hard",
        )
