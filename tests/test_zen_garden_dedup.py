"""禅境花园整理：卖出弹窗解析与按名字精确去重（含同形异色植物）。"""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from maa.agent.agent_server import AgentServer

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

with patch.object(AgentServer, "custom_action", return_value=lambda cls: cls):
    from agent.actions import zen_garden_dedup as dedup


class ZenGardenDedupTest(unittest.TestCase):
    def test_parse_real_sell_dialogs(self):
        self.assertEqual(dedup.parse_sell("是否以6000金币出售棉小雪?"), (6000, "棉小雪"))
        self.assertEqual(dedup.parse_sell("是否以 1000 金币出售植物幼苗？"), (1000, "植物幼苗"))
        self.assertEqual(dedup.parse_sell("是否以6000金币出售凤梨链刃?"), (6000, "凤梨链刃"))
        # ROI 带入弹窗按钮文字时，名字仍截断到问号前。
        self.assertEqual(dedup.parse_sell("是否以6000金币出售枫影剑客?确定取消"), (6000, "枫影剑客"))
        for text in ("", "浇水", "是否以6000金币出售", "是否以abc金币出售棉小雪?",
                     "是否以6000金币出售是否以金币?"):
            self.assertIsNone(dedup.parse_sell(text), text)

    def test_same_shape_different_color_kept(self):
        seen = {}
        self.assertEqual(dedup.decide("寒冰菇", seen), "keep")
        seen["寒冰菇"] = 1
        self.assertEqual(dedup.decide("烈焰菇", seen), "keep")
        self.assertEqual(dedup.decide("寒冰菇", seen), "sell")
        seen["烈焰菇"] = 1
        self.assertEqual(dedup.decide("烈焰菇", seen), "sell")

    def test_mirror_plant_grouped(self):
        import cv2
        import numpy as np
        from agent.actions import zen_garden_vision as vision

        base = np.zeros((64, 64, 3), dtype=np.uint8)
        base[:, :32] = (200, 100, 50)
        cv2.circle(base, (18, 20), 8, (40, 220, 30), -1)
        mirror = cv2.flip(base, 1)
        s1, s2 = vision.signature(base), vision.signature(mirror)
        self.assertGreaterEqual(vision.similarity(s1, s2), 0.95)

        canvas = np.zeros((180, 240, 3), dtype=np.uint8)
        canvas[0:64, 20:84] = base
        canvas[0:64, 120:184] = mirror
        groups = vision.candidate_groups([(52, 54), (152, 54)], canvas, 0.78)
        self.assertTrue(any(set(g) == {0, 1} for g in groups), groups)

    def test_seedling_skipped_and_keep_parameter(self):
        seen = {"向日葵": 1}
        self.assertEqual(dedup.decide("植物幼苗", seen), "skip")
        self.assertEqual(dedup.decide("向日葵", seen, keep=2), "keep")
        self.assertEqual(dedup.decide("向日葵", seen, keep=1), "sell")


if __name__ == "__main__":
    unittest.main()
