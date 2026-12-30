# -*- coding: utf-8 -*-
"""创意庭院 —— 关卡 ID 的 OCR 提取与输入（CustomAction）。

对应节点
--------
创意庭院_OCRID   -> CreateYardOCRLevelID
    在 roi 内 OCR，把 "关卡ID：and*********" 解析成 "and*********" 存进单例。

创意庭院_InputID -> CreateYardInputLevelID
    从单例取出 ID，用 `input text` 输入到当前输入框。
"""

import json
import os
import re
import shutil
import subprocess
from typing import Any, Dict, Optional, Tuple

from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_action import CustomAction

# 模型：gpt-6.3-astra，思考强度：ultra
from agent import task_diagnostics as diag

try:
    from maa.pipeline import JRecognitionType, JOCR

    _DIRECT_OCR = True
except Exception:  # 老版本 maafw 没有 run_recognition_direct
    _DIRECT_OCR = False


# ===========================================================================
# 进程级单例：跨 CustomAction 保存变量
# ===========================================================================

class LevelIDStore:
    """进程级单例，跨 CustomAction 共享解析结果。

    用法：
        LevelIDStore().set("level_id", "and*********")
        LevelIDStore().get("level_id")
    """

    _instance: Optional["LevelIDStore"] = None
    _values: Dict[str, str] = {}

    def __new__(cls) -> "LevelIDStore":
        if cls._instance is None:
            inst = super().__new__(cls)
            inst._values = {}
            cls._instance = inst
        return cls._instance

    def set(self, key: str, value: str) -> None:
        self._values[key] = value or ""

    def get(self, key: str, default: str = "") -> str:
        return self._values.get(key, default)

    def clear(self, key: Optional[str] = None) -> None:
        if key is None:
            self._values.clear()
        else:
            self._values.pop(key, None)


LEVEL_ID_STORE = LevelIDStore()
DEFAULT_KEY = "level_id"

# 模型：GPT-6，思考强度：未知。只去掉完整的关卡编号标签，保留 OCR 对 1D、lD 的兼容。
_LEVEL_ID_RE = re.compile(r"关卡[ \t]*[Iil1][ \t]*[Dd][ \t]*[:：=]?[ \t]*")
_TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")


def parse_level_id(text: str, keyword: str = "关卡ID") -> str:
    """OCR 和剪贴板共用完整字段校验，不从其他内容中猜测关卡编号。"""
    if not isinstance(text, str):
        return ""

    text = text.strip()
    m = _LEVEL_ID_RE.match(text)
    if not m and keyword and keyword != "关卡ID":
        kw = re.escape(keyword).replace(r"\ ", r"[ \t]*")
        m = re.match(kw + r"[ \t]*[:：=]?[ \t]*", text)
    if m:
        text = text[m.end():]

    # 64 是输入保护上限。兼容 and 前缀后的纯字母编码及带数字的其他编号。
    if not _TOKEN_RE.fullmatch(text):
        return ""
    if any(ch.isdigit() for ch in text) or (text.lower().startswith("and") and len(text) > 3):
        return text
    return ""


def _extract_text(detail) -> str:
    """从 RecognitionDetail（或兼容 dict 形态）里取出 OCR 文本。"""
    # 模型：GPT-6，思考强度：未知。未命中的 OCR 结果可能仍携带候选文本。
    hit = detail.get("hit") if isinstance(detail, dict) else getattr(detail, "hit", None)
    if detail is None or hit is False:
        return ""

    best = getattr(detail, "best_result", None)
    if best is not None:
        text = getattr(best, "text", None)
        if text:
            return str(text).strip()

    if isinstance(detail, dict):
        for key in ("best_result", "best"):
            item = detail.get(key)
            if isinstance(item, dict) and item.get("text"):
                return str(item["text"]).strip()

    for attr in ("text", "detail"):
        value = getattr(detail, attr, None)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _recognize_text(context: Context, image, roi) -> str:
    """在 roi 内跑一次 OCR，返回识别到的原始文本。"""
    x, y, w, h = (int(v) for v in roi)
    roi_t: Tuple[int, int, int, int] = (x, y, w, h)

    if _DIRECT_OCR and hasattr(context, "run_recognition_direct"):
        try:
            detail = context.run_recognition_direct(
                JRecognitionType.OCR, JOCR(roi=roi_t), image
            )
            text = _extract_text(detail)
            if text:
                return text
        except Exception:
            diag.record("CreateYardID", "改用节点识别")

    try:
        detail = context.run_recognition(
            "CreateYardOCRLevelID_OCR",
            image,
            pipeline_override={
                "CreateYardOCRLevelID_OCR": {
                    "recognition": "OCR",
                    "roi": list(roi_t),
                }
            },
        )
        return _extract_text(detail)
    except Exception:
        diag.record("CreateYardID", "识别失败")
        return ""


def _parse_param(raw) -> dict:
    """宽松解析 custom_action_param（dict / JSON 串 / 双层 JSON 串 / 空）。"""
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        s = raw.strip()
        if len(s) >= 2 and s.startswith('"') and s.endswith('"'):
            s = s[1:-1]
        for _ in range(2):
            try:
                data = json.loads(s)
            except Exception:
                return {}
            if isinstance(data, dict):
                return data
            if not isinstance(data, str):
                return {}
            s = data
    return {}


# ===========================================================================
# CustomAction：OCR 提取关卡 ID
# ===========================================================================

@AgentServer.custom_action("CreateYardOCRLevelID")
class CreateYardOCRLevelID(CustomAction):
    """在指定 roi 内 OCR，解析出关卡 ID 并存入单例。

    custom_action_param:
        roi:     [x, y, w, h]，默认 [610, 210, 290, 45]
        keyword: 前缀关键字，默认 "关卡ID"
        key:     单例里的变量名，默认 "level_id"
    """

    DEFAULT_ROI = [610, 210, 290, 45]

    @diag.track
    def run(self, context: Context, argv: CustomAction.RunArg) -> CustomAction.RunResult:
        param = _parse_param(argv.custom_action_param)

        roi = param.get("roi") or self.DEFAULT_ROI
        if not isinstance(roi, (list, tuple)) or len(roi) != 4:
            diag.record("CreateYardID", "使用默认识别区域")
            roi = self.DEFAULT_ROI

        keyword = str(param.get("keyword") or "关卡ID")
        key = str(param.get("key") or DEFAULT_KEY)
        # 模型：GPT-6，思考强度：未知。新发布时先失效旧编号，复玩只读缓存，不会触发此节点。
        LEVEL_ID_STORE.clear(key)

        try:
            image = context.tasker.controller.post_screencap().wait().get()
        except Exception:
            diag.record("CreateYardID", "截图失败")
            return CustomAction.RunResult(success=False)

        if image is None:
            diag.record("CreateYardID", "截图为空")
            return CustomAction.RunResult(success=False)

        raw_text = _recognize_text(context, image, roi)
        level_id = parse_level_id(raw_text, keyword)
        if not level_id:
            diag.record("CreateYardID", "未识别到关卡编号")
            diag.notice("CreateYardID", "未能识别本次发布的关卡编号，已停止搜索。")
            return CustomAction.RunResult(success=False)

        LEVEL_ID_STORE.set(key, level_id)
        diag.record("CreateYardID", "已识别关卡编号")
        return CustomAction.RunResult(success=True)


# ===========================================================================
# CustomAction：用 InputText action 输入关卡 ID（iOS-only）
# ===========================================================================

def _controller_of(context: Context) -> Any:
    """兼容不同版本获取控制器对象。"""
    for path in ("tasker.controller", "controller", "_controller"):
        obj: Any = context
        for part in path.split("."):
            obj = getattr(obj, part, None)
            if obj is None:
                break
        if obj is not None:
            return obj
    return None


def _controller_info(context: Context) -> Dict[str, Any]:
    try:
        info = getattr(_controller_of(context), "info", None)
        # 模型：GPT-6，思考强度：未知。保留剪贴板输入原先对对象形式连接信息的支持。
        if isinstance(info, dict):
            return info
        return {k: getattr(info, k, None) for k in ("adb_path", "adb_serial")}
    except Exception:
        return {}


def _read_clipboard_via_xdb(context: Context) -> str:
    """通过 xdb 只读会话读取手机剪贴板（iOS）。

    xdb 的 clipboard.get 需要先开设备会话；Maa 已持有控制会话，
    因此这里用 access=read 的只读 attachment，不打断现有控制。
    """
    udid = str(_controller_info(context).get("uuid") or _controller_info(context).get("udid") or "")
    if not udid:
        diag.record("CreateYardID", "xdb 读取剪贴板失败：控制器信息里没有 udid")
        return ""

    exe = os.environ.get("XDB_EXECUTABLE") or shutil.which("xdb")
    if not exe:
        diag.record("CreateYardID", "xdb 读取剪贴板失败：未找到 xdb（PATH 或 XDB_EXECUTABLE）")
        return ""

    requests = [
        {"method": "connection.open", "params": {"udid": udid, "access": "read"}},
        {"method": "clipboard.get", "params": {}},
    ]
    payload = "\n".join(json.dumps(r, ensure_ascii=False) for r in requests) + "\n"
    try:
        result = subprocess.run(
            [exe, "rpc-shell"],
            input=payload,
            capture_output=True,
            text=True,
            timeout=15,
        )
    except Exception as e:
        diag.record("CreateYardID", f"xdb rpc-shell 异常：{e}")
        return ""

    for line in (result.stdout or "").splitlines():
        try:
            data = json.loads(line)
        except Exception:
            continue
        if not isinstance(data, dict) or not data.get("ok"):
            continue
        resp = data.get("result")
        if isinstance(resp, dict) and isinstance(resp.get("text"), str):
            diag.record("CreateYardID", f"从 xdb 剪贴板读取到 {len(resp['text'])} 个字符")
            return resp["text"]

    diag.record("CreateYardID", f"xdb 剪贴板无文本响应（stderr={result.stderr.strip()[:120]!r}）")
    return ""


# run_action 里临时生成的节点名（无需预先存在）
_INPUT_TEXT_NODE = "CreateYardInputLevelID_InputText"


def _input_text_via_input_text_action(context: Context, text: str) -> bool:
    """iOS：用内置 InputText action 输入文本（不走 adb）。"""
    if not hasattr(context, "run_action"):
        return False

    node = _INPUT_TEXT_NODE
    try:
        detail = context.run_action(
            node,
            pipeline_override={
                node: {
                    "action": {"type": "InputText", "param": {"input_text": text}},
                    "next": [],
                }
            },
        )
    except Exception as e:
        diag.record("CreateYardID", f"InputText action 异常：{e}")
        return False

    if detail is None:
        diag.record("CreateYardID", "InputText action 节点未能启动")
        return False
    if not detail.success:
        diag.record("CreateYardID", "InputText action 执行失败")
        return False

    diag.record("CreateYardID", f"已通过 InputText action 输入 {len(text)} 个字符")
    return True


@AgentServer.custom_action("CreateYardInputLevelID")
class CreateYardInputLevelID(CustomAction):
    """从单例或 xdb 剪贴板取出关卡 ID 并输入（iOS-only）。

    iOS：xdb clipboard.get 读剪贴板 -> 内置 InputText action 输入。

    custom_action_param:
        key:  单例里的变量名，默认 "level_id"
        text: 直接指定要输入的文本（填了就忽略单例/剪贴板），默认空
    """

    @diag.track
    def run(self, context: Context, argv: CustomAction.RunArg) -> CustomAction.RunResult:
        param = _parse_param(argv.custom_action_param)

        key = str(param.get("key") or DEFAULT_KEY)
        text = str(param.get("text") or "").strip()

        if not text:
            text = LEVEL_ID_STORE.get(key, "")
        if not text:
            text = _read_clipboard_via_xdb(context)
        if not text:
            diag.record("CreateYardID", "缺少关卡编号")
            return CustomAction.RunResult(success=False)

        ok = _input_text_via_input_text_action(context, text)
        if ok:
            diag.record("CreateYardID", "输入动作完成")
            return CustomAction.RunResult(success=True)
        return CustomAction.RunResult(success=False)
