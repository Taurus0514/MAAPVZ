"""道具店数量弹窗：一次把数量调到目标值并直接完成付款。

用法（金币_数量<商品> 节点的 Custom 动作）：
    custom_action_param: {"count": "{次数}", "unit_price": 1000, "name": "随机蘑菇盆栽"}

流程：
  1. OCR「还可购买 X 次」得到可购买上限，目标数量 = min(count, X)
  2. 反复点右箭头 [608,425]，直到数量框达到目标（箭头灰掉则停止）
  3. 校验数量框 == 目标、价格 == unit_price * 目标
  4. 点确定 [515,565]，校验购买提示里的数量/价格/商品名
  5. 点提示框确定 [442,514]
全程使用 post_screencap() 主动截图，不读 cached_image。
"""
import json
import re
import time

from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_action import CustomAction

from agent import task_diagnostics as diag

try:
    from maa.pipeline import JRecognitionType, JOCR
    _DIRECT_OCR = True
except Exception:
    _DIRECT_OCR = False

_QTY_ROI = [448, 405, 140, 50]
_PRICE_ROI = [458, 450, 125, 55]
_REMAIN_ROI = [298, 220, 460, 220]
_TITLE_ROI = [298, 130, 440, 85]
_PLUS_POINT = (608, 425)
_OK_QTY_POINT = (515, 565)
_OK_PAY_POINT = (442, 514)


def _parse_param(raw):
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            v = json.loads(raw)
            if isinstance(v, str):
                v = json.loads(v)
            return v if isinstance(v, dict) else {}
        except Exception:
            return {}
    return {}


def _ocr_text(context: Context, image, roi, expected=None):
    # 高。MaaFW v6 OCR 文本在 all_results[*].text / best_result.text；读 detail.text 恒为空。无 expected 时拼接所有行，避免购买提示跨行漏读（18:33 实锤）。
    if image is None:
        return ""
    try:
        param = JOCR(roi=tuple(int(v) for v in roi))
        if expected:
            param.expected = expected
        detail = context.run_recognition_direct(JRecognitionType.OCR, param, image)
        if detail is None:
            return ""
        all_items = [(getattr(it, "box", (0, 0, 0, 0)), str(getattr(it, "text", "") or "").strip())
                     for it in (getattr(detail, "all_results", None) or [])]
        all_items = [(box, text) for box, text in all_items if text]
        if expected:
            best = getattr(detail, "best_result", None)
            if best is not None and getattr(best, "text", None):
                return str(best.text).strip()
            return all_items[0][1] if all_items else ""
        if all_items:
            # 高。OCR all_results 按置信度乱序，会把「购买提示」插进商品名两行之间；按 y/x 坐标排序后再拼接（18:38 实锤）。
            all_items.sort(key=lambda item: (item[0][1], item[0][0]))
            return "\n".join(text for _, text in all_items)
        return str(getattr(detail, "text", "") or "").strip()
    except Exception as exc:
        diag.record("ShopBatch", f"OCR 调用异常：{exc}")
        return ""


def _first_int(text, pattern=r"(\d+)"):
    m = re.search(pattern, text.replace(" ", ""))
    return int(m.group(1)) if m else None


def _grab(context: Context):
    try:
        return context.tasker.controller.post_screencap().wait().get()
    except Exception:
        return None


def _tap(context: Context, x, y, delay=0.25):
    context.tasker.controller.post_click(int(x), int(y)).wait()
    time.sleep(delay)


@AgentServer.custom_action("ShopBatchQuantity")
class ShopBatchQuantity(CustomAction):
    """在道具店数量弹窗一次设置数量并完成付款。"""

    @diag.track
    def run(self, context: Context, argv: CustomAction.RunArg) -> CustomAction.RunResult:
        p = _parse_param(argv.custom_action_param)
        name = str(p.get("name") or "").strip()
        try:
            count = max(1, int(str(p.get("count") or "1").strip()))
        except Exception:
            count = 1
        try:
            unit_price = int(p.get("unit_price") or 0)
        except Exception:
            unit_price = 0
        try:
            # 部分商品（如植物化肥）数量弹窗按「次数」计，付款提示按「个数」计（1 次 = 5 个）；默认 1。
            pay_qty_per_unit = max(1, int(p.get("pay_qty_per_unit") or 1))
        except Exception:
            pay_qty_per_unit = 1

        img = _grab(context)
        title = _ocr_text(context, img, _TITLE_ROI)
        if name and name not in re.sub(r"\s+", "", title):
            diag.record("ShopBatch", f"商品名不符：期望 {name}，读到 {title!r}")
            return CustomAction.RunResult(success=False)

        remain_txt = _ocr_text(context, img, _REMAIN_ROI, ["还可购买\\s*\\d+\\s*次"])
        remain = _first_int(remain_txt, r"还可购买\s*(\d+)\s*次")
        if remain is None or remain < 1:
            diag.record("ShopBatch", f"剩余次数不可判定：{remain_txt!r}")
            return CustomAction.RunResult(success=False)
        target = min(count, remain)

        qty = None
        for _ in range(16):
            img = _grab(context)
            qty = _first_int(_ocr_text(context, img, _QTY_ROI, ["^\\s*\\d+\\s*$"]))
            if qty is None:
                diag.record("ShopBatch", "数量框 OCR 失败")
                return CustomAction.RunResult(success=False)
            if qty >= target:
                break
            _tap(context, *_PLUS_POINT)
        if qty != target:
            diag.record("ShopBatch", f"数量未到目标：{qty} != {target}（剩余 {remain}，设定 {count}）")
            return CustomAction.RunResult(success=False)

        img = _grab(context)
        price = _first_int(_ocr_text(context, img, _PRICE_ROI, ["^\\s*\\d+\\s*$"]))
        if unit_price and price != unit_price * target:
            diag.record("ShopBatch", f"数量弹窗价格不符：{price} != {unit_price}*{target}")
            return CustomAction.RunResult(success=False)

        _tap(context, *_OK_QTY_POINT, delay=1.0)
        img = _grab(context)
        pay_txt = _ocr_text(context, img, _REMAIN_ROI)
        compact = re.sub(r"\s+", "", pay_txt)
        m = re.search(r"是否花费(\d+)金币购买(\d+)个", compact)
        if not m:
            diag.record("ShopBatch", f"购买提示不可判定：{pay_txt!r}")
            return CustomAction.RunResult(success=False)
        pay_price, pay_qty = int(m.group(1)), int(m.group(2))
        expected_qty = target * pay_qty_per_unit
        if pay_qty != expected_qty or (unit_price and pay_price != unit_price * target):
            diag.record("ShopBatch", f"购买提示数量/价格不符：{pay_qty}个/{pay_price}金币，期望 {expected_qty}个/{unit_price*target}金币")
            return CustomAction.RunResult(success=False)
        if name and name not in compact:
            diag.record("ShopBatch", f"购买提示商品名不符：期望 {name}，读到 {pay_txt!r}")
            return CustomAction.RunResult(success=False)

        _tap(context, *_OK_PAY_POINT, delay=1.0)
        diag.record("ShopBatch", f"{name} 一次购买 {target} 份，花费 {pay_price} 金币")
        return CustomAction.RunResult(success=True)