"""LLM 工具共用的上下文辅助与消息投递。"""

from __future__ import annotations

from astrbot.api import logger
from astrbot.core.agent.run_context import ContextWrapper
from astrbot.core.astr_agent_context import AstrAgentContext
from astrbot.core.astr_agent_runtime.tools.output import prepare_tool_output
from astrbot.core.message.message_event_result import MessageChain

# 搜索、翻页与额度查询的时限（秒），由配置项 search_timeout 设定。镜像不稳时
# 故障转移要逐个试域名，放任它跑会把整轮对话拖住几分钟，超时就先回一句
# 「镜像不稳」让用户重试；时限也不宜过短，否则慢镜像上永远拿不到结果。
DEFAULT_DEADLINE = 30.0
MIN_DEADLINE = 5.0
MAX_DEADLINE = 300.0


def clamp_deadline(value) -> float:
    """把配置值收敛到 [MIN_DEADLINE, MAX_DEADLINE]；缺省或无法解析时用默认值。"""
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return DEFAULT_DEADLINE
    if seconds != seconds:  # NaN
        return DEFAULT_DEADLINE
    return min(max(seconds, MIN_DEADLINE), MAX_DEADLINE)


def _event(context: ContextWrapper[AstrAgentContext]):
    """取本次调用的消息事件；AstrBot 的后台/定时调用路径不带 event，返回 None。"""
    return getattr(getattr(context, "context", None), "event", None)


def is_admin_context(context: ContextWrapper[AstrAgentContext]) -> bool:
    """判定本次工具调用的发起者是否为 AstrBot 管理员；取不到信息一律按非管理员。"""
    is_admin = getattr(_event(context), "is_admin", None)
    if not callable(is_admin):
        return False
    try:
        return bool(is_admin())
    except Exception:  # noqa: BLE001 - 判定失败一律按非管理员处理
        return False


def session_key(context: ContextWrapper[AstrAgentContext]) -> str:
    """会话标识（umo）；没有事件时用固定占位，使搜索记忆仍可工作但不跨会话共享。"""
    return str(getattr(_event(context), "unified_msg_origin", "") or "tool-session")


async def deliver(
    context: ContextWrapper[AstrAgentContext], message: MessageChain
) -> bool:
    """把消息直接投递给用户，返回是否已发出。

    插件自己发而不是把路径交给模型转述：模型的上下文里不该出现文件路径，
    用户在对话里也该立刻看到结果。回合的投递策略决定工具能不能直接发：
    `prepare_tool_output` 已把内容交给宿主、返回 False 时（调用方自投递的回合）
    消息已由宿主送达，这里不再重复发送。
    """
    agent_context = getattr(context, "context", None)
    event = _event(context)
    if event is None:
        return False
    if not prepare_tool_output(agent_context, message):
        return True
    try:
        await event.send(message)
    except Exception as e:  # noqa: BLE001 - 发送失败只影响这一条附件
        logger.warning(f"发送消息失败: {type(e).__name__}: {e}")
        return False
    return True
