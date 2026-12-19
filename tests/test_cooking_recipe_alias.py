"""Unit tests for cooking recipe aliases (e.g. 鱼汤 -> 时鱼汤) and auto-selection."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from maapetit.agent.action.cooking import select_cooking_recipe
from maapetit.agent.cooking_vision import (
    RECIPE_DETAIL_TITLE_ROI,
    RECIPE_GRID_XS,
    RECIPE_GRID_YS,
    resolve_cooking_recipe_name,
)
from maapetit.agent.daily.runtime import OCRHit
from maapetit.cli.compiler import compile_plan, load_project_interface, resolve_cooking_recipe_alias


class _FakeRecipeRuntime:
    def __init__(self, cards: dict[tuple[int, int], tuple[str, bool]]) -> None:
        self.cards = cards  # (col, row) -> (title, is_unmastered)
        self.selected: tuple[int, int] | None = None
        self.stopped = False
        self.logs: list[str] = []

    def log(self, text: str, **_kwargs: Any) -> None:
        self.logs.append(text)

    def capture(self) -> np.ndarray:
        return np.zeros((720, 1280, 3), dtype=np.uint8)

    def click(self, x: int, y: int, *, post_delay: float = 0.0) -> bool:
        for ci, rx in enumerate(RECIPE_GRID_XS):
            for ri, ry in enumerate(RECIPE_GRID_YS):
                if abs(x - rx) <= 30 and abs(y - ry) <= 30:
                    self.selected = (ci, ri)
                    return True
        return True

    def find_text(self, keywords, *, roi=None, frame=None):
        kws = (keywords,) if isinstance(keywords, str) else tuple(keywords)
        if self.selected is None or self.selected not in self.cards:
            return None
        title, unmastered = self.cards[self.selected]
        if roi == RECIPE_DETAIL_TITLE_ROI:
            for kw in kws:
                if kw and kw in title:
                    return OCRHit(text=title, box=(500, 190, 100, 36), score=0.99)
            return None
        if unmastered and any(k in ("待掌握", "未掌握", "未解锁") for k in kws):
            return OCRHit(text="待掌握", box=(500, 250, 80, 28), score=0.99)
        return None


def test_recipe_alias_resolution() -> None:
    assert resolve_cooking_recipe_name("鱼汤") == "时鱼汤"
    assert resolve_cooking_recipe_name("fish soup") == "时鱼汤"
    assert resolve_cooking_recipe_name("Fish_Soup") == "时鱼汤"
    assert resolve_cooking_recipe_name("时鱼汤") == "时鱼汤"
    assert resolve_cooking_recipe_alias("鱼汤") == "时鱼汤"


def test_cli_compiler_normalizes_alias_deterministically() -> None:
    root = Path(__file__).resolve().parents[1]
    iface = load_project_interface(root)
    p_alias = compile_plan(
        root,
        iface,
        plan_spec={"tasks": [{"name": "auto_cook", "options": {"AutoCook_Recipe": "鱼汤", "AutoCook_MaxQuality": "white"}}]},
    )
    p_canonical = compile_plan(
        root,
        iface,
        plan_spec={"tasks": [{"name": "auto_cook", "options": {"AutoCook_Recipe": "时鱼汤", "AutoCook_MaxQuality": "white"}}]},
    )
    assert p_alias["plan_sha256"] == p_canonical["plan_sha256"]
    override = p_alias["tasks"][0]["pipeline_override"]["MaaPetit_AutoCook"]["custom_action_param"]
    assert override["recipe"] == "时鱼汤"
    assert override["max_quality"] == "white"


def test_select_cooking_recipe_resolves_alias_and_selects() -> None:
    rt = _FakeRecipeRuntime(
        {
            (0, 0): ("菌菇派", False),
            (1, 0): ("果茶", False),
            (2, 0): ("时鱼汤", False),
        }
    )
    ok, resolved, reason = select_cooking_recipe(rt, "鱼汤", max_scroll_pages=0)
    assert ok is True
    assert resolved == "时鱼汤"
    assert reason == "selected"
    assert rt.selected == (2, 0)


def test_select_cooking_recipe_fails_closed_on_unmastered() -> None:
    rt = _FakeRecipeRuntime({(0, 1): ("菌菇沙拉", True)})
    ok, resolved, reason = select_cooking_recipe(rt, "菌菇沙拉", max_scroll_pages=0)
    assert ok is False
    assert resolved == "菌菇沙拉"
    assert reason == "recipe_unmastered"


def test_select_cooking_recipe_fails_closed_when_not_found() -> None:
    rt = _FakeRecipeRuntime({(0, 0): ("菌菇派", False)})
    ok, resolved, reason = select_cooking_recipe(rt, "佛跳墙", max_scroll_pages=0)
    assert ok is False
    assert resolved == "佛跳墙"
    assert reason == "recipe_not_found"


def test_auto_cook_defaults_to_white_and_succeeds_when_ingredients_missing() -> None:
    from maapetit.agent.action.cooking import run_auto_cook_loop
    from maapetit.agent.cooking_vision import CookStartButton, DEFAULT_COOK_MAX_QUALITY

    assert DEFAULT_COOK_MAX_QUALITY == "white"
    root = Path(__file__).resolve().parents[1]
    iface = load_project_interface(root)
    default_plan = compile_plan(root, iface, task_names=["auto_cook"])
    assert default_plan["tasks"][0]["pipeline_override"]["MaaPetit_AutoCook"]["custom_action_param"]["max_quality"] == "white"

    class _InsufficientVision:
        auto_cook_ready = True
        def detect_high_quality_warning(self, *_a, **_kw): return None
        def detect_cook_button(self, _frame):
            return CookStartButton((1140, 668), (1040, 640, 200, 56), 0.95, 0.0, enabled=False, kind="insufficient")

    rt = _FakeRecipeRuntime({})
    res = run_auto_cook_loop(rt, _InsufficientVision())  # type: ignore[arg-type]
    assert res.succeeded is True
    assert res.stop_reason == "ingredients_exhausted"
    assert res.rounds == 0


def test_auto_cook_custom_rounds_compilation_and_shorthand() -> None:
    root = Path(__file__).resolve().parents[1]
    iface = load_project_interface(root)

    # Shorthand integer (e.g. "做两百次肉饼蒸蛋")
    p_short = compile_plan(
        root,
        iface,
        plan_spec={
            "tasks": [
                {
                    "name": "auto_cook",
                    "options": {
                        "AutoCook_Recipe": "肉饼蒸蛋",
                        "AutoCook_MaxRounds": "200",
                    },
                }
            ]
        },
    )
    # Explicit custom option
    p_explicit = compile_plan(
        root,
        iface,
        plan_spec={
            "tasks": [
                {
                    "name": "auto_cook",
                    "options": {
                        "AutoCook_Recipe": "肉饼蒸蛋",
                        "AutoCook_MaxRounds": "custom",
                        "AutoCook_CustomRounds": {"custom_rounds": "200"},
                    },
                }
            ]
        },
    )
    assert p_short["plan_sha256"] == p_explicit["plan_sha256"]
    param = p_short["tasks"][0]["pipeline_override"]["MaaPetit_AutoCook"]["custom_action_param"]
    assert param["recipe"] == "肉饼蒸蛋"
    assert param["use_custom_rounds"] is True
    assert param["custom_rounds"] == 200

    # Zero maps cleanly to unlimited
    p_zero = compile_plan(
        root,
        iface,
        plan_spec={"tasks": [{"name": "auto_cook", "options": {"AutoCook_MaxRounds": "0"}}]},
    )
    param_z = p_zero["tasks"][0]["pipeline_override"]["MaaPetit_AutoCook"]["custom_action_param"]
    assert param_z["use_custom_rounds"] is False
    assert param_z["max_rounds"] == 0


def test_remote_host_start_game_and_close_game_already_closed() -> None:
    from unittest import mock
    from maapetit.cli.backends import RemoteHostBackend

    root = Path(__file__).resolve().parents[1]
    iface = load_project_interface(root)

    # 1. close_game when no game window exists should succeed cleanly
    close_plan = compile_plan(root, iface, task_names=["close_game"])
    backend = RemoteHostBackend("http://127.0.0.1:12701", root=root)
    with mock.patch.object(backend, "ensure_host_running", return_value=False), mock.patch.object(
        backend, "discover_windows", return_value={"windows": []}
    ):
        res = backend.run_plan(root, iface, close_plan)
    assert res["ok"] is True
    assert res["status"] == "completed"
    assert res["results"][0]["name"] == "close_game"

    # 2. start_game on remote host must submit MaaPetit_StartGame (not skip as pretask)
    start_plan = compile_plan(root, iface, task_names=["start_game", "close_game"])
    requests_made: list[tuple[str, str, Any]] = []

    def _fake_request(method: str, path: str, body: Any = None):
        requests_made.append((method, path, body))
        if path == "/api/maa/state":
            connected = any(p.endswith("/connect") for _, p, _ in requests_made)
            loaded = any(p.endswith("/resource/load") for _, p, _ in requests_made)
            started = any(p.endswith("/tasks/start") for _, p, _ in requests_made)
            if not started:
                return {"instances": {"cli": {"connected": connected, "resource_loaded": loaded}}}
            return {
                "instances": {
                    "cli": {
                        "connected": True,
                        "resource_loaded": True,
                        "is_running": False,
                        "task_run_state": {
                            "overall_status": "Succeeded",
                            "statuses": {
                                "cli-0-pretask:start_game": "succeeded",
                                "cli-1-close_game": "succeeded",
                            },
                        },
                    }
                }
            }
        if path.endswith("/tasks/start"):
            return {"taskIds": [101, 102]}
        return {"ok": True}

    with mock.patch.object(backend, "ensure_host_running", return_value=False), mock.patch.object(
        backend,
        "discover_windows",
        return_value={"windows": [{"handle": 12345, "window_name": "星布谷地", "class_name": "UnityWndClass"}]},
    ), mock.patch.object(backend, "_request", side_effect=_fake_request):
        res2 = backend.run_plan(root, iface, start_plan)

    assert res2["ok"] is True
    start_calls = [b for _, p, b in requests_made if p.endswith("/tasks/start")]
    assert len(start_calls) == 1
    submitted_entries = [t["entry"] for t in start_calls[0]["tasks"]]
    assert submitted_entries == ["MaaPetit_StartGame", "MaaPetit_CloseGame"]


def test_remote_host_auto_launches_app_and_sync_pins_local_version() -> None:
    import tempfile
    from unittest import mock
    import sys
    from maapetit.cli.backends import RemoteHostBackend

    root = Path(__file__).resolve().parents[1]
    scripts_dir = str(root / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import sync_to_app

    with tempfile.TemporaryDirectory() as tmp:
        app_dir = Path(tmp) / "MaaPetit-App"
        app_dir.mkdir()
        exe = app_dir / "MaaPetit.exe"
        exe.write_bytes(b"")
        iface = app_dir / "interface.json"
        iface.write_text('{"name":"MaaPetit","version":"0.2.6-beta.3"}', encoding="utf-8")

        # Version pinning converts -beta.3 -> -local.3 and is idempotent
        old_v, new_v, changed = sync_to_app.pin_local_version(iface)
        assert (old_v, new_v, changed) == ("0.2.6-beta.3", "0.2.6-local.3", True)
        old_v2, new_v2, changed2 = sync_to_app.pin_local_version(iface)
        assert (old_v2, new_v2, changed2) == ("0.2.6-local.3", "0.2.6-local.3", False)

        # ensure_host_running launches MaaPetit.exe when loopback host is offline, then succeeds on ping
        backend = RemoteHostBackend("http://127.0.0.1:12701", root=root)
        ping_results = iter([False, True])
        with mock.patch("maapetit.cli.backends.os.name", "nt"), mock.patch.object(
            backend, "_resolve_host_app_executable", return_value=exe
        ), mock.patch.object(
            backend, "_probe_ping", side_effect=lambda **_kw: next(ping_results)
        ), mock.patch("maapetit.cli.backends.os.startfile", create=True) as mock_start, mock.patch(
            "maapetit.cli.backends.time.sleep"
        ):
            launched = backend.ensure_host_running(root)
        assert launched is True
        mock_start.assert_called_once_with(str(exe))


def test_tree_chopping_cli_compilation_and_sun_hours() -> None:
    root = Path(__file__).resolve().parents[1]
    iface = load_project_interface(root)
    plan = compile_plan(
        root,
        iface,
        plan_spec={
            "tasks": [
                {
                    "name": "tree_chopping",
                    "options": {
                        "TreeChopping_Route": "line",
                        "TreeChopping_SunHours": {"sunrise": "06:30", "sunset": "17:30"},
                        "TreeChopping_ChopHold": {"seconds": "4.0"},
                        "TreeChopping_AutoEat": "Yes",
                    },
                }
            ]
        },
    )
    param = plan["tasks"][0]["pipeline_override"]["MaaPetit_TreeChopping"]["custom_action_param"]
    assert param["route_style"] == "line"
    assert param["sunrise"] == "06:30"
    assert param["sunset"] == "17:30"
    assert str(param["chop_hold_s"]) == "4.0"
    assert param["auto_eat"] is True


def test_remote_host_start_game_calls_loopback_host_endpoint() -> None:
    from unittest import mock
    from maapetit.cli.backends import RemoteHostBackend

    root = Path(__file__).resolve().parents[1]
    iface = load_project_interface(root)
    plan = compile_plan(root, iface, task_names=["start_game"])
    backend = RemoteHostBackend("http://127.0.0.1:12701", root=root)
    calls: list[tuple[str, str, Any]] = []
    win_seq = iter(
        [
            {"windows": []},  # Before start-game: game not running yet
            {"windows": [{"handle": 55555, "window_name": "星布谷地", "class_name": "UnityWndClass"}]},
        ]
    )

    def _fake_req(method: str, path: str, body: Any = None, *, timeout: float | None = None):
        calls.append((method, path, body))
        if path.endswith("/prepare"):
            return {"ok": True}
        if path == "/api/maa/start-game":
            return {"ok": True, "exit_code": 0}
        if path == "/api/maa/state":
            started = any(p.endswith("/tasks/start") for _, p, _ in calls)
            if not started:
                connected = any(p.endswith("/connect") for _, p, _ in calls)
                loaded = any(p.endswith("/resource/load") for _, p, _ in calls)
                return {"instances": {"cli": {"connected": connected, "resource_loaded": loaded}}}
            return {
                "instances": {
                    "cli": {
                        "connected": True,
                        "resource_loaded": True,
                        "is_running": False,
                        "task_run_state": {
                            "overall_status": "Succeeded",
                            "statuses": {"cli-0-__MXU_PRETASK__start_game": "succeeded"},
                        },
                    }
                }
            }
        if path.endswith("/tasks/start"):
            return {"taskIds": [777]}
        return {"ok": True}

    with mock.patch.object(backend, "ensure_host_running", return_value=False), mock.patch.object(
        backend, "discover_windows", side_effect=lambda *_a, **_kw: next(win_seq)
    ), mock.patch.object(backend, "_request", side_effect=_fake_req):
        res = backend.run_plan(root, iface, plan)

    assert res["ok"] is True
    launch_calls = [
        (m, p, b)
        for m, p, b in calls
        if p == "/api/maa/start-game" or (p.endswith("/prepare") and isinstance(b, dict) and b.get("kind") == "startGame")
    ]
    assert len(launch_calls) == 1
