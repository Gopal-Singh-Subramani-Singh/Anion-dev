#!/usr/bin/env python3
import json
import pytest
from unittest.mock import MagicMock, patch

from anion_desktop import WindowManager, DesktopState, WindowInfo, WorkspaceInfo
from anion_desktop_actions import ActionValidator, DesktopActionExecutor, ActionType
from assistant.request_router import RequestRouter
from assistant.suggestions import SuggestionEngine

class MockEventLogger:
    def log_event(self, *args, **kwargs):
        pass

def test_action_validator():
    wm = MagicMock(spec=WindowManager)
    state = DesktopState(
        workspaces=[WorkspaceInfo("1", False, [WindowInfo("win1", "App1", "Title1", "1", True)])],
        focused_workspace="1",
        focused_window=WindowInfo("win1", "App1", "Title1", "1", True)
    )
    wm.get_state.return_value = state
    wm.is_app_whitelisted.return_value = True

    validator = ActionValidator(wm=wm)

    # Valid focus
    valid, err = validator.validate(ActionType.FOCUS_WINDOW, {"window_id": "win1"})
    assert valid

    # Invalid focus
    valid, err = validator.validate(ActionType.FOCUS_WINDOW, {"window_id": "win2"})
    assert not valid
    assert "does not exist" in err

    # Valid launch
    valid, err = validator.validate(ActionType.LAUNCH_APP, {"app": "gnome-terminal"})
    assert valid

def test_executor_focus_mode_plan():
    wm = MagicMock(spec=WindowManager)
    state = DesktopState(
        workspaces=[
            WorkspaceInfo("1", False, [
                WindowInfo("win1", "FocusedApp", "Title1", "1", True),
                WindowInfo("win2", "Distraction", "Title2", "1", False),
            ]),
            WorkspaceInfo("9", False, [])
        ],
        focused_workspace="1",
        focused_window=WindowInfo("win1", "FocusedApp", "Title1", "1", True)
    )
    wm.get_state.return_value = state
    wm.move_window.return_value = True

    executor = DesktopActionExecutor(wm=wm, event_logger=MockEventLogger())
    plan = executor.create_plan("Focus Mode", "Entering focus mode", [{"action_type": ActionType.FOCUS_MODE_ENTER, "params": {}}])
    
    executor.approve_plan(plan.plan_id)
    results = executor.execute_plan(plan.plan_id)
    
    assert len(results) == 1
    assert results[0].success
    assert executor.in_focus_mode
    wm.move_window.assert_called_with("win2", "9")

    # Revert
    executor.execute_safe_action(ActionType.FOCUS_MODE_EXIT, {})
    assert not executor.in_focus_mode
    wm.move_window.assert_called_with("win2", "1")

def test_suggestion_engine_focus_mode():
    engine = SuggestionEngine()
    ctx = {
        "desktop": {
            "desktop_available": True,
            "desktop_window_count": 8,
            "desktop_workspace_count": 1,
        },
        "window_switch_count": 6
    }
    
    # Should suggest focus mode because of high clutter and switches
    chip = engine.generate(ctx, {}, [], None)
    assert chip is not None
    assert "Focus Mode" in chip.label

    # Should NOT suggest if workspace count > 1 (already organized)
    ctx["desktop"]["desktop_workspace_count"] = 2
    engine.reset_dismissed()
    chip2 = engine.generate(ctx, {}, [], None)
    if chip2:
         assert "Focus Mode" not in chip2.label

def test_request_router_environment_intent():
    wm = MagicMock()
    executor = DesktopActionExecutor(wm=wm, event_logger=MockEventLogger())
    router = RequestRouter(
        grounded_handlers=MagicMock(),
        response_composer=MagicMock(),
        insight_engine=MagicMock(),
        meta_explainer=MagicMock(),
        interruption_controller=MagicMock(),
        event_logger=MockEventLogger(),
        desktop_action_executor=executor
    )

    ctx = {"desktop": {"desktop_available": True}}
    
    with patch("assistant.request_router.classify_request") as mock_classify:
        # Mock classification as environment execution
        from assistant.request_router import RequestClass
        mock_classify.return_value = (RequestClass.EXECUTION_ENVIRONMENT, "focus_mode", "execute")

        # Mock the LLM intent extraction for environment plan
        gateway = MagicMock()
        gateway.generate.return_value = MagicMock(ok=True, output='{"intent": "focus", "action_type": "focus_mode_enter", "params": {}}')

        res = router.route("enter focus mode", ctx, {}, {}, gateway)
        assert not res.get("needs_llm")
        assert res.get("plan") is not None
        assert res["plan"]["intent_class"] == "environment"
        assert len(res["plan"]["steps"]) == 1
        assert res["plan"]["steps"][0]["action_type"] == "focus_mode_enter"

if __name__ == "__main__":
    pytest.main(["-v", __file__])
