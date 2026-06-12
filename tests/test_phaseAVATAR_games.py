import unittest

from system.assistant.mini_games import GameState, GameType, MiniGameEngine


class TestPhaseAVATARGames(unittest.TestCase):
    def setUp(self):
        self.engine = MiniGameEngine()

    def test_start_game(self):
        res = self.engine.start_game(GameType.TERMINAL_TRIVIA.value)
        self.assertTrue(res["ok"])
        session = res["session"]
        self.assertEqual(session["state"], GameState.ACTIVE.value)
        self.assertIsNotNone(session["current_question"])

    def test_answer_correct(self):
        self.engine.start_game(GameType.COMMAND_REFLEX.value)
        correct_ans = self.engine._session.current_question.correct_answer

        res = self.engine.answer(correct_ans)
        self.assertTrue(res["ok"])
        self.assertTrue(res["correct"])
        self.assertEqual(res["score"], 1)
        self.assertEqual(res["streak"], 1)

    def test_pause_resume(self):
        self.engine.start_game(GameType.MEMORY_MATCH.value)
        self.engine.pause()
        self.assertEqual(self.engine._session.state, GameState.PAUSED.value)

        self.engine.resume()
        self.assertEqual(self.engine._session.state, GameState.ACTIVE.value)

if __name__ == '__main__':
    unittest.main()
