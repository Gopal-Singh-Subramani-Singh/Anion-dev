import time
import unittest

from system.assistant.avatar_state import AvatarState, AvatarStateEngine


class TestPhaseAVATARState(unittest.TestCase):
    def setUp(self):
        self.engine = AvatarStateEngine()

    def test_initial_state(self):
        state = self.engine.get_state()
        self.assertEqual(state["state"], AvatarState.IDLE.value)

    def test_voice_level_decay(self):
        self.engine.on_voice_input_level(0.8)
        payload1 = self.engine.get_visual_payload()
        self.assertEqual(payload1["voice_level"], 0.8)

        # Fast forward time to test decay (we cheat by setting timestamp back)
        self.engine._voice_level_ts = time.time() - 1.0
        payload2 = self.engine.get_visual_payload()
        self.assertEqual(payload2["voice_level"], 0.0)

    def test_assistant_events(self):
        self.engine.on_assistant_event({"type": "voice_input_started"})
        self.assertEqual(self.engine.get_state()["state"], AvatarState.LISTENING.value)

        self.engine.on_assistant_event({"type": "speaking_started"})
        self.assertEqual(self.engine.get_state()["state"], AvatarState.SPEAKING.value)

        self.engine.on_assistant_event({"type": "error", "detail": "Test error"})
        self.assertEqual(self.engine.get_state()["state"], AvatarState.ERROR.value)
        self.assertEqual(self.engine.get_state()["reason"], "Test error")

if __name__ == '__main__':
    unittest.main()
