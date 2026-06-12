import unittest

from anion_super_terminal import IntentType, SuperTerminal


class TestNewHandlers(unittest.TestCase):
    def test_run_tests_intent(self):
        st = SuperTerminal()
        res = st.handle(IntentType.RUN_TESTS, {})
        self.assertTrue(res["ok"])
        self.assertIn("pytest", res["shell_command"])

    def test_explain_intent(self):
        st = SuperTerminal()
        res = st.handle(IntentType.EXPLAIN, {})
        self.assertFalse(res["ok"]) # Needs error state

    def test_status_intent(self):
        st = SuperTerminal()
        res = st.handle(IntentType.STATUS, {})
        self.assertTrue(res["ok"])
        self.assertIn("Workspace:", res["message"])

if __name__ == '__main__':
    unittest.main()
