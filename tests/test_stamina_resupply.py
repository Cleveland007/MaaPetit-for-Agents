"""Offline unit tests for Glenn shop auto-navigation and stamina-food auto-resupply."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
import unittest

import numpy as np

from maapetit.agent.action.shop_bulk_buy import (
    _classify_shop_dialogue_choice,
    _open_shop_via_npc_dialogue,
)
from maapetit.agent.action.stamina_resupply import (
    StaminaResupplyResult,
    run_stamina_resupply_chain,
)
from maapetit.cli import run_cli

ROOT = Path(__file__).resolve().parents[1]


class _FakeChoice:
    def __init__(self, text: str, box: tuple[int, int, int, int]):
        self.text = text
        self.box = box


class GlennShopDialogueTests(unittest.TestCase):
    def test_classify_shop_dialogue_choice_blocks_sell_market_and_chat(self) -> None:
        self.assertEqual(_classify_shop_dialogue_choice("我想买东西"), "shop")
        self.assertEqual(_classify_shop_dialogue_choice("买点什么"), "shop")
        self.assertEqual(_classify_shop_dialogue_choice("杂货小物"), "shop")
        self.assertEqual(_classify_shop_dialogue_choice("找你有点事。"), "submenu")
        for forbidden in ("卖东西", "出售", "今日菜市", "菜价", "找你聊天", "充值", "现在没事了", "取消"):
            self.assertEqual(_classify_shop_dialogue_choice(forbidden), "forbidden", forbidden)

    def test_open_shop_via_npc_dialogue_walks_interact_submenu_and_shop(self) -> None:
        step = {"n": 0}
        events: list[tuple[str, object]] = []
        dummy_frame = np.zeros((720, 1280, 3), dtype=np.uint8)

        class FakeRuntime:
            stopped = False

            def capture(self):
                return dummy_frame

            def log(self, _msg: str, **_kw):
                pass

            def sleep(self, _s: float):
                pass

            def press_key(self, key: str, **_kw):
                events.append(("key", key))
                step["n"] += 1
                return True

            def click_box(self, box, **_kw):
                events.append(("click", box))
                step["n"] += 1
                return True

            def find_text(self, keywords, **_kw):
                # Shop tab appears at step >= 4
                if step["n"] >= 4 and any("杂货小物" in str(k) for k in keywords):
                    return SimpleNamespace(text="杂货小物", box=(200, 30, 100, 30))
                return None

        class FakeVision:
            @staticmethod
            def is_tab_underlined(_frame, _box):
                return True

            @staticmethod
            def find_item_card(_frame, _key):
                return None

        class FakeDetector:
            @staticmethod
            def has_dialogue_bubble(_frame):
                return step["n"] == 1

            @staticmethod
            def read_choices(_rt, _frame):
                if step["n"] == 2:
                    return [
                        _FakeChoice("找你聊天", (850, 200, 180, 40)),
                        _FakeChoice("找你有点事。", (850, 260, 180, 40)),
                    ]
                if step["n"] == 3:
                    return [
                        _FakeChoice("今日菜市", (850, 200, 180, 40)),
                        _FakeChoice("卖东西", (850, 260, 180, 40)),
                        _FakeChoice("我想买东西", (850, 320, 180, 40)),
                    ]
                return []

        ok, _, reason = _open_shop_via_npc_dialogue(
            FakeRuntime(),  # type: ignore[arg-type]
            FakeVision(),  # type: ignore[arg-type]
            "格连",
            timeout_s=10.0,
            detector=FakeDetector(),
        )
        self.assertTrue(ok, reason)
        self.assertEqual(events[0], ("key", "interact"))
        self.assertEqual(events[1], ("key", "skip"))
        self.assertEqual(events[2], ("click", (850, 260, 180, 40)))
        self.assertEqual(events[3], ("click", (850, 320, 180, 40)))


class StaminaResupplyChainTests(unittest.TestCase):
    def test_full_resupply_chain_buys_cooks_stows_and_returns_to_coast(self) -> None:
        calls: list[tuple[str, object]] = []

        class FakeRuntime:
            stopped = False
            capture_horizontal_scale = 1.0

            def log(self, _msg: str, **_kw):
                pass

            def press_key(self, key, **_kw):
                calls.append(("press_key", key))
                return True

        def fake_shop(_rt, params):
            calls.append(("shop", params))
            return SimpleNamespace(succeeded=True, total_deals=20, counts={"meat": 10, "egg": 10}, stop_reason="")

        def fake_deploy(_rt, **kw):
            calls.append(("deploy", kw.get("target")))
            return SimpleNamespace(succeeded=True, placed_from_backpack=True, appliance_matched="便携炉灶", stop_reason="")

        def fake_cook(_rt, _vision, **kw):
            calls.append(("cook", (kw.get("recipe"), kw.get("max_quality"), kw.get("auto_max_batch"))))
            return SimpleNamespace(succeeded=True, rounds=20, stop_reason="ingredients_exhausted")

        def fake_stow(_rt, **kw):
            calls.append(("stow", kw.get("custom_name")))
            return SimpleNamespace(succeeded=True, stowed=True)

        def fake_recover(_rt, **kw):
            calls.append(("recover", kw.get("for_fishing")))
            return True

        res = run_stamina_resupply_chain(
            FakeRuntime(),  # type: ignore[arg-type]
            recipe="肉饼蒸蛋",
            shop_loops=10,
            max_quality="blue",
            return_to_coast=True,
            shop_runner=fake_shop,
            deploy_runner=fake_deploy,
            cook_runner=fake_cook,
            stow_runner=fake_stow,
            recover_runner=fake_recover,
            cooking_vision=object(),
        )
        self.assertIsInstance(res, StaminaResupplyResult)
        self.assertTrue(res.succeeded)
        self.assertEqual(res.meat_deals, 10)
        self.assertEqual(res.egg_deals, 10)
        self.assertEqual(res.cooked_rounds, 20)
        self.assertTrue(res.returned_to_coast)
        self.assertEqual([c[0] for c in calls], ["shop", "deploy", "cook", "stow", "press_key", "recover"])
        shop_params = calls[0][1]
        assert isinstance(shop_params, dict)
        self.assertTrue(shop_params["auto_navigate_shop"])
        self.assertEqual(shop_params["shop_npc"], "格连")
        self.assertEqual(shop_params["items"], {"meat": True, "egg": True, "milk": False})
        self.assertEqual(shop_params["loops"], 10)
        self.assertEqual(calls[2][1], ("肉饼蒸蛋", "blue", True))

    def test_resupply_aborts_before_deploy_when_shop_buys_nothing(self) -> None:
        deployed = {"called": False}

        class FakeRuntime:
            stopped = False

            def log(self, _msg: str, **_kw):
                pass

        res = run_stamina_resupply_chain(
            FakeRuntime(),  # type: ignore[arg-type]
            shop_runner=lambda _rt, _p: SimpleNamespace(succeeded=False, total_deals=0, counts={}, stop_reason="shop_nav_failed"),
            deploy_runner=lambda *_a, **_kw: deployed.__setitem__("called", True),
            cooking_vision=object(),
        )
        self.assertFalse(res.succeeded)
        self.assertEqual(res.stop_reason, "shop_nav_failed")
        self.assertFalse(deployed["called"])

    def test_cli_compiles_glenn_auto_nav_stamina_resupply_and_coastal_auto_resupply(self) -> None:
        c1, r1, _ = run_cli([
            "run", "shop_bulk_buy",
            "--opt", 'ShopBuy_Items=["meat","egg"]',
            "--opt", "ShopBuy_Loops=10",
            "--opt", "ShopBuy_AutoNavigate=Yes",
            "--check", "--root", str(ROOT),
        ])
        self.assertEqual(c1, 0)
        assert isinstance(r1, dict)
        p1 = r1["plan"]["tasks"][0]["pipeline_override"]["MaaPetit_ShopBulkBuy"]["custom_action_param"]
        self.assertTrue(p1["auto_navigate_shop"])
        self.assertEqual(p1["shop_npc"], "格连")
        self.assertEqual(p1["loops"], 10)
        self.assertTrue(p1["items"]["meat"])
        self.assertTrue(p1["items"]["egg"])

        c2, r2, _ = run_cli([
            "run", "stamina_resupply",
            "--opt", "StaminaResupply_ReturnCoast=Yes",
            "--check", "--root", str(ROOT),
        ])
        self.assertEqual(c2, 0)
        assert isinstance(r2, dict)
        p2 = r2["plan"]["tasks"][0]["pipeline_override"]["MaaPetit_StaminaResupply"]["custom_action_param"]
        self.assertTrue(p2["return_to_coast"])

        c3, r3, _ = run_cli([
            "run", "fishing_coastal",
            "--opt", "CoastalFishing_AutoRecover=Yes",
            "--opt", "CoastalFishing_AutoResupply=Yes",
            "--check", "--root", str(ROOT),
        ])
        self.assertEqual(c3, 0)
        assert isinstance(r3, dict)
        p3 = r3["plan"]["tasks"][0]["pipeline_override"]["MaaPetit_CoastalFishing"]["custom_action_param"]
        self.assertTrue(p3["auto_recover"])
        self.assertTrue(p3["auto_resupply_food"])
        self.assertEqual(p3["resupply_recipe"], "肉饼蒸蛋")
        self.assertEqual(p3["resupply_shop_loops"], 10)


if __name__ == "__main__":
    unittest.main()
