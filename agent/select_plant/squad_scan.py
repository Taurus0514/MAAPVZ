# -*- coding: utf-8 -*-
"""编队页读取与列队选植物定位。

编队页（「植物编队」弹窗）与列队编辑的「选择植物」列表共用
`image/general/plants/*.png` 的 110×70 绿幕整卡模板：
  · 编队页卡片 = 模板 × 0.86 → 95×60，固定 4 列网格；
  · 选择植物列表卡片 = 模板 × 1.10 → 121×77，按模板滑动搜索。
坐标均为 iOS 1036×720 真机实测。
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image

from . import catalog
from . import plant_lib as PL
from . import plant_match as PM

# 编队页（植物编队弹窗，2027-01-02 实测）
SQUAD_COL_ROI = (132, 125, 77, 566)
SQUAD_GRID_X = (229, 347, 465, 582)
SQUAD_ROW1_DY = -44      # 编号框中心 → 第一排卡片顶
SQUAD_ROW2_DY = 28       # 编号框中心 → 第二排卡片顶（行距 72）
SQUAD_VISIBLE_TOP = 128  # 行顶低于此会被标题栏裁切
SQUAD_VISIBLE_BOTTOM = 600
SQUAD_CARD_W = 95
SQUAD_CARD_H = 60
SQUAD_COUNT = 6

# 空槽：卡面中心区域近似纯色（实测灰度标准差 2.2，正常卡片 50+）
EMPTY_STD_MAX = 12.0
EMPTY_STD_BOX = (10, 10, 85, 50)  # x0, y0, x1, y1（相对卡片左上角）
SLOT_SCORE_MIN = 0.58            # 固定网格未对齐时正常卡最低 0.67，空槽最高 ≤0.55

# 选择植物列表
PICKER_SEARCH_ROI = (70, 90, 900, 545)
PICKER_SCALES = (1.05, 1.1, 1.15)
PICKER_SCORE_MIN = 0.70          # 正确卡实测 0.94，错模板 ≤0.5
# 灰色（带锁）的植物不可选：出现锁图标即表示已到列表末尾的未解锁区，停止继续下滑。
PICKER_LOCK_SCORE = 0.90

_CHECK_STATE: Dict[str, Any] = {
    "ok": False,
    "target": 0,
    "expected": [],
    "actual": None,
    "complete": False,
    "teams": {},
}


def _cn_name(stem: str) -> str:
    """模板文件名 → 中文植物名：`橙_暗物质火龙果` / `橙_某植物_1`。"""
    name = stem.split("_", 1)[1] if "_" in stem else stem
    return re.sub(r"_\d+$", "", name)


@lru_cache(maxsize=1)
def _template_paths() -> Tuple:
    root = catalog.RESOURCE_DIR / "image" / "general" / "plants"
    return tuple(sorted(root.glob("*.png")))


class _SlotBank:
    """338 张绿幕整卡缩到指定卡片尺寸后的向量化 NCC。"""

    def __init__(self, width: int, height: int) -> None:
        self.w = int(width)
        self.h = int(height)
        grays, masks, names = [], [], []
        for path in _template_paths():
            gray, mask, _ = PL.load_template(path)
            img = Image.fromarray(gray.astype(np.uint8))
            gray_s = np.asarray(img.resize((self.w, self.h), Image.BILINEAR),
                                dtype=np.float32)
            m = mask if mask is not None else np.ones_like(gray)
            m_img = Image.fromarray((m * 255).astype(np.uint8))
            mask_s = np.asarray(m_img.resize((self.w, self.h), Image.BILINEAR),
                                dtype=np.float32) > 127
            grays.append(gray_s)
            masks.append(mask_s.astype(np.float32))
            names.append(_cn_name(path.stem))
        self.gray = np.stack(grays)
        self.mask = np.stack(masks)
        self.names = names
        self.msum = self.mask.sum(axis=(1, 2))
        self.mean = (self.gray * self.mask).sum(axis=(1, 2)) / self.msum
        self.zero = (self.gray - self.mean[:, None, None]) * self.mask
        self.norm = np.sqrt((self.zero ** 2).sum(axis=(1, 2)))

    def _scores(self, patch: np.ndarray) -> np.ndarray:
        ssum = (patch[None, :, :] * self.mask).sum(axis=(1, 2))
        smean = ssum / self.msum
        szero = (patch[None, :, :] - smean[:, None, None]) * self.mask
        snorm = np.sqrt((szero ** 2).sum(axis=(1, 2)))
        return (szero * self.zero).sum(axis=(1, 2)) / np.maximum(snorm * self.norm, 1e-6)

    def _crop(self, gray: np.ndarray, x: int, y: int) -> Optional[np.ndarray]:
        if x < 0 or y < 0:
            return None
        patch = gray[y:y + self.h, x:x + self.w]
        if patch.shape != (self.h, self.w):
            return None
        return patch

    def read(self, gray: np.ndarray, x: int, y: int) -> Tuple[str, float]:
        patch = self._crop(gray, x, y)
        if patch is None:
            return "", 0.0
        x0, y0, x1, y1 = EMPTY_STD_BOX
        if float(patch[y0:y1, x0:x1].std()) < EMPTY_STD_MAX:
            return "", 0.0
        scores = self._scores(patch)
        best = float(scores.max())
        if best < 0.80:
            idx = int(scores.argmax())
            bdx = bdy = 0
            best_one = best
            for dy in (-2, -1, 1, 2):
                for dx in (-2, -1, 0, 1, 2):
                    shifted = self._crop(gray, x + dx, y + dy)
                    if shifted is None:
                        continue
                    ssum = float((shifted * self.mask[idx]).sum()) / self.msum[idx]
                    szero = (shifted - ssum) * self.mask[idx]
                    snorm = float(np.sqrt((szero ** 2).sum()))
                    score = float((szero * self.zero[idx]).sum()) / max(snorm * self.norm[idx], 1e-6)
                    if score > best_one:
                        best_one, bdx, bdy = score, dx, dy
            if bdx or bdy:
                shifted = self._crop(gray, x + bdx, y + bdy)
                if shifted is not None:
                    scores = self._scores(shifted)
                    best = float(scores.max())
        idx = int(scores.argmax())
        if best < SLOT_SCORE_MIN:
            return "", best
        return self.names[idx], best


@lru_cache(maxsize=1)
def _bank() -> _SlotBank:
    return _SlotBank(SQUAD_CARD_W, SQUAD_CARD_H)


# 列队编辑弹窗（2027-01-02 实测）：4 列 × 2 行固定槽位，8 槽均完整可见。
EDIT_GRID_X = (234, 384, 534, 684)
EDIT_GRID_Y = (348, 447)
EDIT_CARD_W = 124
EDIT_CARD_H = 80
EDIT_EMPTY_STD_MAX = 30.0     # 空槽整块灰度标准差约 21，有植物 ≥54
EDIT_SCORE_MIN = 0.58         # 有植物实测 0.62~0.99，空槽 ≤0.55


@lru_cache(maxsize=1)
def _edit_bank() -> _SlotBank:
    return _SlotBank(EDIT_CARD_W, EDIT_CARD_H)


def read_edit_slots(image: np.ndarray) -> List[str]:
    """读取「列队编辑」弹窗当前编队的 8 个槽位（"" = 空槽）。"""
    gray = PL.bgr_to_gray(image)
    bank = _edit_bank()
    out: List[str] = []
    for y in EDIT_GRID_Y:
        for x in EDIT_GRID_X:
            patch = gray[y:y + EDIT_CARD_H, x:x + EDIT_CARD_W]
            if patch.shape != (EDIT_CARD_H, EDIT_CARD_W) or float(patch.std()) < EDIT_EMPTY_STD_MAX:
                out.append("")
                continue
            scores = bank._scores(patch)
            idx = int(scores.argmax())
            out.append(bank.names[idx] if float(scores[idx]) >= EDIT_SCORE_MIN else "")
    return out


def read_frame(image: np.ndarray, digits: Dict[int, Sequence[int]]) -> Dict[int, List[Optional[str]]]:
    """按编号 OCR 结果读取当前帧中完整可见的编队槽位。

    digits: {编队号: [x, y, w, h]}（SelectPlants._ocr_digits 的返回）
    返回 {编队号: [8 个槽位]}；None = 该排被裁切未读，"" = 空槽。
    """
    gray = PL.bgr_to_gray(image)
    bank = _bank()
    out: Dict[int, List[Optional[str]]] = {}
    for number, box in (digits or {}).items():
        try:
            n = int(number)
            _, by, _, bh = [float(v) for v in box[:4]]
        except Exception:
            continue
        if not 1 <= n <= SQUAD_COUNT:
            continue
        cy = by + bh / 2.0
        slots: List[Optional[str]] = [None] * 8
        for row, dy in enumerate((SQUAD_ROW1_DY, SQUAD_ROW2_DY)):
            top = int(round(cy + dy))
            if top < SQUAD_VISIBLE_TOP or top > SQUAD_VISIBLE_BOTTOM:
                continue
            row_names = []
            for gx in SQUAD_GRID_X:
                name, score = bank.read(gray, gx, top)
                row_names.append(name if (name and score >= SLOT_SCORE_MIN) else "")
            slots[row * 4:(row + 1) * 4] = row_names
        out[n] = slots
    return out


def last_check() -> Dict[str, Any]:
    return dict(_CHECK_STATE)


def remember_check(*, target: int, expected: Sequence[str], actual: Optional[Sequence[str]],
                   ok: bool, complete: bool, teams: Dict[int, List[str]]) -> None:
    _CHECK_STATE.update({
        "ok": bool(ok),
        "target": int(target),
        "expected": list(expected),
        "actual": list(actual) if actual is not None else None,
        "complete": bool(complete),
        "teams": {int(k): list(v) for k, v in (teams or {}).items()},
    })


@lru_cache(maxsize=1)
def _name_table() -> Dict[str, Any]:
    try:
        return catalog.load_name_table()
    except Exception:
        return {}


def picker_templates(plant: str):
    """植物名 → 选择植物列表可用的绿幕整卡模板列表。"""
    table = _name_table()
    entry = table.get(plant)
    if not entry:
        return []
    try:
        return list(catalog.plant_templates(entry["zh"]))
    except Exception:
        return []


def find_in_picker(image: np.ndarray, plant: str, threshold: float = PICKER_SCORE_MIN):
    """在选择植物列表中查找植物卡；返回 {x, y, w, h, score}（x,y 为卡片左上角）。"""
    templates = picker_templates(plant)
    if not templates or image is None:
        return None
    hits = PM.match_plants(image, templates, roi=PICKER_SEARCH_ROI, threshold=threshold,
                           scales=PICKER_SCALES, topk=1)
    return hits[0] if hits else None


@lru_cache(maxsize=1)
def _lock_template():
    path = catalog.RESOURCE_DIR / "image" / "endless" / "picker_lock.png"
    return [path] if path.exists() else []


def has_locked_card(image: np.ndarray) -> bool:
    """当前画面是否出现灰色未解锁（带锁）的植物卡。"""
    templates = _lock_template()
    if not templates or image is None:
        return False
    hits = PM.match_plants(image, templates, roi=PICKER_SEARCH_ROI,
                           threshold=PICKER_LOCK_SCORE, scales=(1.0,), topk=1)
    return bool(hits)
