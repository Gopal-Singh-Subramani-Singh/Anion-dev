import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import unittest
from unittest.mock import patch

import test_phase4_hardening
from anion_ollama import ModelManager


class Debug(unittest.TestCase):
    @patch.object(ModelManager, 'ensure_loaded', return_value=False)
    def test_repeated_failures_dont_crash(self, mock_load):
        gw = test_phase4_hardening.make_gateway()
        for i in range(1):
            result = gw.generate(f"test prompt {i}", use_cache=False)
            print("RESULT:", result.to_dict())
            self.assertTrue(result.ok)
            self.assertTrue(result.fallback_used)

if __name__ == '__main__':
    unittest.main()
