# -*- coding: utf-8 -*-
"""禅境花园整理：同名植物只保留一株，多余的卖出。

入口：pipeline 节点「禅境花园_整理重复植物」（由禅境花园任务的「整理重复植物」开关启用）。

真机实测：进园后先点顶部 $ [440,60] 激活「卖出」模式，点击植物会弹出
「是否以6000金币出售棉小雪?」，底部「确定」[440,514] /「取消」[588,514]。
默认先按外观相似度粗筛疑似重复组（zen_garden_vision），只对组内植物点开
核对名称；最终去重按卖出弹窗植物名精确匹配（寒冰菇与烈焰菇同形异色也各留 1 株）。

安全约束：
  - 只有 OCR 明确解析出「是否以<数字>金币出售<植物名>」才允许点「确定」；
  - 未识别、格式不符、名字在跳过名单（默认「植物幼苗」）时一律不卖；
  - 全程使用 post_screencap() 主动截图，不读 cached_image；等待作业带超时保护。
"""
import re
import sys
import time

from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_action import CustomAction

from agent import task_diagnostics as diag
from .shop_batch_quantity import _ocr_text as ocr_text, _parse_param as parse_param
from .zen_garden_vision import candidate_groups

# 卖出弹窗正文与按钮（iOS 1036x720 实测）
_SELL_ROI = [310, 360, 420, 60]
_OK_POINT = (440, 514)
_CANCEL_POINT = (588, 514)
# 卖出后偶发「恭喜你获得以下物品 ×金币 / 朕收下了」奖励弹窗（复用 garden_shop.json 实测 ROI）。
_REWARD_OK_ROI = [418, 530, 180, 70]
_REWARD_OK_POINT = (515, 568)
_SELL_MODE_ROI = [400, 95, 80, 35]
_SELL_MODE_BTN = (440, 60)

# 翻页与切换（复用 garden_care.json 实测坐标）
_NEXT_PAGE = (1002, 360)
_SWITCH_GARDEN = (954, 693)
_CLOSE_OVERVIEW = (908, 92)
_OVERVIEW_TITLE_ROI = [378, 35, 300, 70]
# 总览卡片上的黄色「当前区域」徽标，比右下被遮挡的层名可靠。
_CURRENT_BADGE_ROIS = {
    "盆栽房": (215, 235, 130, 50),
    "蘑菇园": (455, 235, 130, 50),
    "水族馆": (695, 235, 130, 50),
    "侏罗纪世界": (205, 445, 150, 50),
    "冰河世界": (445, 445, 150, 50),
}

_SELL_RE = re.compile(r"是否以\s*(\d+)\s*金币出售\s*([^?？\s]{1,20})")
_DEFAULT_SKIP = ("植物幼苗",)

# 各园总览入口坐标、页数与种植位中心。盆栽房为 4x8 整齐网格（真机逐格验证）；
# 其余园按真机截图量取，点空地不会弹卖出框，安全冗余。
_GARDENS = (
    {
        "name": "盆栽房",
        "overview": (275, 300),
        "pages": 3,
        "slots": tuple((x, y) for y in (215, 310, 415, 545)
                       for x in (180, 280, 375, 475, 590, 685, 785, 880)),
    },
    {
        "name": "蘑菇园",
        "overview": (515, 300),
        "pages": 3,
        "slots": ((555, 310), (775, 370), (390, 490), (640, 505),
                  (230, 575), (465, 610), (700, 610)),
    },
    {
        "name": "水族馆",
        "overview": (755, 300),
        "pages": 3,
        "slots": ((240, 430), (450, 430), (660, 430), (850, 430),
                  (300, 560), (520, 560), (740, 560)),
    },
    {
        "name": "侏罗纪世界",
        "overview": (275, 505),
        "pages": 1,
        "slots": ((285, 320), (425, 275), (555, 275), (730, 275),
                  (455, 375), (650, 375), (800, 375), (330, 455),
                  (555, 470), (765, 440), (445, 570), (660, 570)),
    },
    {
        "name": "冰河世界",
        "overview": (515, 505),
        "pages": 1,
        "slots": ((280, 295), (445, 295), (640, 295), (795, 295),
                  (340, 405), (525, 420), (720, 420), (205, 545),
                  (420, 555), (595, 555), (815, 545)),
    },
)


def parse_sell(text):
    """从卖出弹窗 OCR 文本解析 (price, name)；格式不符返回 None。"""
    if not text:
        return None
    compact = re.sub(r"\s+", "", str(text))
    m = _SELL_RE.search(compact)
    if not m:
        return None
    name = m.group(2).strip("：:。.!！?？\"' ")
    if not name or len(name) > 24 or "出售" in name or "金币" in name:
        return None
    return int(m.group(1)), name


def decide(name, seen, keep=1, skip=_DEFAULT_SKIP):
    """按植物名精确去重：返回 'skip' / 'keep' / 'sell'。
    名字不同即不同植物（寒冰菇与烈焰菇同形异色也各自保留）。
    """
    if name in skip:
        return "skip"
    if seen.get(name, 0) >= keep:
        return "sell"
    return "keep"


def _wait_job(job, timeout=6.0):
    end = time.time() + timeout
    while not job.done and time.time() < end:
        time.sleep(0.05)
    return job.done


def _grab(context, timeout=8.0):
    try:
        job = context.tasker.controller.post_screencap()
        if not _wait_job(job, timeout) or not job.succeeded:
            return None
        return job.get()
    except Exception:
        return None


def _tap(context, point, delay=0.35, timeout=6.0):
    try:
        job = context.tasker.controller.post_click(int(point[0]), int(point[1]))
        _wait_job(job, timeout)
    except Exception:
        diag.record("ZenDedup", f"点击超时 ({point[0]},{point[1]})")
    if delay > 0:
        time.sleep(delay)


@AgentServer.custom_action("ZenGardenDedup")
class ZenGardenDedup(CustomAction):
    """逐园逐页扫描植物，同名植物只保留 keep 株，其余卖出。"""

    @diag.track
    def run(self, context: Context, argv: CustomAction.RunArg) -> CustomAction.RunResult:
        param = parse_param(argv.custom_action_param) or {}
        try:
            dry_run = bool(param.get("dry_run", False))
            keep = max(1, int(param.get("keep", 1)))
            # 默认逐格名称核对：禅境花园花盆/白架子背景占比高、植物尺寸与朝向差异大，
            # 实测手写图像粗筛会漏掉镜像重复且把空盆/异种聚成组，省时有限却可能漏删。
            # 需要提速时可显式传 prefilter=true 开启粗筛，最终卖出仍以弹窗名称为准。
            prefilter = bool(param.get("prefilter", False))
            threshold = float(param.get("similarity", 0.78))
        except (TypeError, ValueError):
            dry_run, keep, prefilter, threshold = False, 1, True, 0.78
        skip = set(param.get("skip") or _DEFAULT_SKIP)
        max_gardens = int(param.get("gardens", len(_GARDENS)))
        pages_override = param.get("pages")
        max_slots = int(param.get("max_slots") or 0)

        seen = {}          # name -> 保留株数
        sold = []          # (name, price)
        skipped = []       # name
        unknown = 0
        scanned = 0
        checked = 0
        total = 0

        def dismiss():
            _tap(context, _CANCEL_POINT, 0.25)

        def ensure_sell_mode():
            """点植物弹卖出框的前提：顶部 $ 下方出现「卖出」标签。"""
            img = _grab(context)
            if "卖出" not in ocr_text(context, img, _SELL_MODE_ROI, ["卖出"]):
                _tap(context, _SELL_MODE_BTN, 0.6)

        def dismiss_reward():
            """卖出后可能出现的「恭喜你获得以下物品 / 朕收下了」模态弹窗，必须点掉以免挡住后继调度。"""
            for _ in range(2):
                img = _grab(context)
                if "朕收下了" not in ocr_text(context, img, _REWARD_OK_ROI, ["朕收下了"]):
                    return
                _tap(context, _REWARD_OK_POINT, 1.0)

        def inspect(x, y, garden_name, page):
            nonlocal unknown, scanned
            _tap(context, (x, y), 0.45)
            img = _grab(context)
            # 艺术字标题「卖出」OCR 会读成 BO；正文黑体「是否以X金币出售Y?」清晰且唯一。
            text = ocr_text(context, img, _SELL_ROI)
            parsed = parse_sell(text)
            if parsed is None and re.search(r"x\s*\d+", text):
                # 成交飘字「x8000」表示刚卖过且卖出模式可能已关闭：补激活并重读同一格。
                ensure_sell_mode()
                _tap(context, (x, y), 0.6)
                text = ocr_text(context, _grab(context), _SELL_ROI)
                parsed = parse_sell(text)
            if parsed is None:
                print(f"[ZenDedup] 未解析 ({x},{y}) text={text!r}", file=sys.stderr, flush=True)
                if "出售" in text or "金币" in text:
                    dismiss()
                unknown += 1
                return
            price, name = parsed
            scanned += 1
            verdict = decide(name, seen, keep, skip)
            if verdict == "sell":
                sold.append((name, price))
                if dry_run:
                    diag.record("ZenDedup", f"[试跑] 将卖出 {name}（{price}金币）{garden_name}第{page}页({x},{y})")
                    dismiss()
                else:
                    _tap(context, _OK_POINT, 2.2)
                    # 成交后弹窗可能残留一帧；不关掉会吞掉后续点击并让画面漂移。
                    if "出售" in ocr_text(context, _grab(context), _SELL_ROI):
                        dismiss()
                    # 成交后可能弹「恭喜你获得以下物品 / 朕收下了」奖励框，必须先点掉。
                    dismiss_reward()
                    # 成交后「卖出」模式可能自动关闭，补激活以免影响同页后续格。
                    ensure_sell_mode()
                    print(f"[ZenDedup] 已卖出 {name}（{price}金币）{garden_name}第{page}页({x},{y})",
                          file=sys.stderr, flush=True)
                    diag.record("ZenDedup", f"已卖出 {name}（{price}金币）{garden_name}第{page}页")
            else:
                if verdict == "skip":
                    skipped.append(name)
                else:
                    seen[name] = seen.get(name, 0) + 1
                dismiss()

        def scan_slots(garden_name, page, slots):
            nonlocal checked, total
            indices = list(range(len(slots[:max_slots] if max_slots else slots)))
            if prefilter and not max_slots:
                groups = candidate_groups(slots, _grab(context), threshold)
                indices = [i for group in groups for i in group]
            total += len(indices)
            for i in indices:
                x, y = slots[i]
                inspect(x, y, garden_name, page)
                checked += 1

        # 起点可能在园内、总览或主界面：不在总览时先点右下「切换」打开总览。
        img = _grab(context)
        if "前往花园" not in ocr_text(context, img, _OVERVIEW_TITLE_ROI, ["前往花园"]):
            _tap(context, _SWITCH_GARDEN, 1.5)

        # 「当前区域」园需点总览右上红叉进入；点自己的园卡无效。先扫当前园，再切其余园。
        current = None
        for _ in range(3):
            overview_img = _grab(context)
            current = next(
                (name for name, roi in _CURRENT_BADGE_ROIS.items()
                 if "当前区域" in ocr_text(context, overview_img, list(roi), ["当前区域"])),
                None,
            )
            if current:
                break
            time.sleep(0.6)
        if current is None:
            diag.record("ZenDedup", "总览未读到「当前区域」，跳过以免用错花园坐标")
            return CustomAction.RunResult(success=True)
        ordered = sorted(_GARDENS, key=lambda g: 0 if g["name"] == current else 1)
        gardens = ordered[:max(1, max_gardens)]
        print(f"[ZenDedup] 当前区域={current!r}，本次={[g['name'] for g in gardens]}", file=sys.stderr, flush=True)

        for idx, garden in enumerate(gardens):
            # 进园有转圈加载（实测 >2s），等待不足会导致前几格点击被吞。
            _tap(context, _CLOSE_OVERVIEW if idx == 0 else garden["overview"], 3.5)
            # 反证：进园后右下角层名必须含本园名，否则不用本园坐标扫描。
            area_name = ocr_text(context, _grab(context), [860, 570, 175, 60])
            if garden["name"] not in area_name:
                diag.record("ZenDedup", f"进园校验不符：期望 {garden['name']}，读到 {area_name!r}，跳过")
                _tap(context, _SWITCH_GARDEN, 1.5)
                continue
            page_count = int(pages_override) if pages_override else garden["pages"]
            for page in range(1, page_count + 1):
                ensure_sell_mode()
                scan_slots(garden["name"], page, garden["slots"])
                if page < page_count:
                    _tap(context, _NEXT_PAGE, 2.0)
            # 只有还要去下一个园时才打开总览；最后一个园留在园内，
            # 否则后继「禅境花园_调度」会在总览下识别不到繁荣度而超时。
            if idx < len(gardens) - 1:
                _tap(context, _SWITCH_GARDEN, 1.5)

        # 收尾再兜底一次奖励弹窗，确保后继「禅境花园_调度」看到的是花园界面。
        dismiss_reward()

        total_gold = sum(price for _, price in sold)
        action = "试跑" if dry_run else "完成"
        mode = "粗筛" if prefilter else "全扫"
        summary = (f"禅境花园整理{action}（{mode}）：核对 {checked}/{total} 格，识别 {scanned} 株，"
                   f"保留 {len(seen)} 种，卖出 {len(sold)} 株（{total_gold}金币），"
                   f"跳过 {len(skipped)} 株幼苗，未识别 {unknown} 次")
        diag.record("ZenDedup", summary)
        print(f'info:<font color="SeaGreen">禅境花园-{summary}</font>', file=sys.stderr, flush=True)
        if seen:
            print(f'info:<font color="SeaGreen">保留清单-{"、".join(seen.keys())}</font>', file=sys.stderr, flush=True)
        if sold:
            counts = {}
            for name, _ in sold:
                counts[name] = counts.get(name, 0) + 1
            detail = "、".join(f"{name}×{n}" for name, n in list(counts.items())[:20])
            print(f'info:<font color="SeaGreen">卖出明细-{detail}</font>', file=sys.stderr, flush=True)
        return CustomAction.RunResult(success=True)
