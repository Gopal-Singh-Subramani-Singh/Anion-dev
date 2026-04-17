import sys
import os
sys.path.insert(0, os.path.dirname(os.path.abspath('.')))
from anion_ollama import ModelManager, OllamaGateway
from test_phase4_hardening import TestIntegration, MockEventLogger, make_gateway, reset_gateway
from unittest.mock import patch
import json

logger = MockEventLogger()
gw = make_gateway(logger)

with patch.object(ModelManager, 'ensure_loaded', return_value=False) as mock_load:
    result = gw.generate("What is 2+2?")
    print("MOCK CALLED?", mock_load.called)
    print("RESULT FALLBACK?", result.fallback_used)
    print("RESULT OK?", result.ok)
    print("RESULT OUTPUT:", result.output)
    print("RESULT ERROR:", result.error)
