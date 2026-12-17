"""推送后的 AI 评论 / 吐槽。

设计要求：
- **独立开关**（配置项 ``comment.enable``，默认关闭），关着时连模型都不调用；
- **独立提示词**（配置项 ``comment.prompt``），想让它说相声就改这段；
- **单独一条消息**：评论在推送内容发送完成之后另发一条，绝不和推送内容合并；
- **评的是全文**：推送正文会被 ``description_max_length`` / ``max_content_length``
  截断，但评论送给模型的是**未截断的完整正文**（``comment.max_chars`` 为 0 表示不限制）；
- 复用 AstrBot 已配置的大模型：走 :meth:`TranslatorService.generate` 的同一套 Provider
  解析链（配置里指定的 provider → 会话绑定的模型 → AstrBot 默认模型），不需要额外 API Key；
- 模型不可用 / 超时 / 返回为空时只是**不发评论**，绝不影响正常推送。
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Optional

__all__ = ["CommentService", "DEFAULT_COMMENT_PROMPT", "DEFAULT_COMMENT_MAX_CHARS"]

DEFAULT_COMMENT_PROMPT = (
    "你是一个活泼、有幽默感的读者，刚刷到下面这条推送内容。请针对内容写一句简单的评论或吐槽：\n"
    "1. 只输出评论本身：1~2 句、不超过 60 字，口语化、有信息量；\n"
    "2. 不要复述原文，不要加「评论：」这类前缀，不要用引号把评论括起来；\n"
    "3. 不要输出解释，也不要提「推送」「内容」这些词。"
)

# 0 = 不限制：按全文评论（推送里的字数截断不会影响评论）
DEFAULT_COMMENT_MAX_CHARS = 0

# 评论最多保留多少字（防止模型不听指挥写一大段）
MAX_COMMENT_CHARS = 300

# 评论的采样温度：翻译用低温度求稳，评论要一点发挥
COMMENT_TEMPERATURE = 0.9


class CommentService:
    """基于 AstrBot Provider 的推送评论区。"""

    def __init__(self, context: Any, translator: Any, config: Optional[dict] = None) -> None:
        """
        Args:
            context: AstrBot 上下文。
            translator: :class:`TranslatorService` 实例——评论复用它解析 Provider 的那套逻辑
                （配置里指定的 provider → 会话模型 → 默认模型），这样两处行为一致。
            config: ``comment`` 配置节。
        """
        self.context = context
        self.translator = translator
        self.logger = logging.getLogger("astrbot")

        # ---- 运行期配置（由 update_config 注入） ----
        self.enabled: bool = False
        self.prompt: str = DEFAULT_COMMENT_PROMPT
        self.max_chars: int = DEFAULT_COMMENT_MAX_CHARS

        if config:
            self.update_config(config)

    # ------------------------------------------------------------------ 配置
    def update_config(self, config: dict) -> None:
        """从插件配置的 ``comment`` 节刷新评论设置。"""
        cfg = config or {}
        self.enabled = bool(cfg.get("enable", False))
        prompt = str(cfg.get("prompt") or "").strip()
        self.prompt = prompt or DEFAULT_COMMENT_PROMPT
        try:
            self.max_chars = max(0, int(cfg.get("max_chars", DEFAULT_COMMENT_MAX_CHARS)))
        except (TypeError, ValueError):
            self.max_chars = DEFAULT_COMMENT_MAX_CHARS

    # ------------------------------------------------------------------ 输入
    def build_input(
        self,
        title: str = "",
        content: str = "",
        link: str = "",
        channel: str = "",
    ) -> str:
        """拼出送给模型的「这条推送」。

        ``content`` 应当传**未截断的全文**——推送正文被截断是显示需要，评论要看得见全文。
        ``max_chars`` 为 0（默认）时不截断；只有用户显式设置了上限才会截。
        """
        text = str(content or "")
        if self.max_chars and len(text) > self.max_chars:
            text = text[: self.max_chars] + "…"
        parts: list[str] = []
        if channel:
            parts.append(f"【来源】{channel}")
        if title:
            parts.append(f"【标题】{title}")
        if text:
            parts.append(f"【正文】{text}")
        if link:
            parts.append(f"【链接】{link}")
        return "\n".join(parts)

    # ------------------------------------------------------------------ 生成
    async def comment(self, prompt_text: str, umo: Optional[str] = None) -> str:
        """生成一条评论；失败 / 超时 / 返回为空时返回空串（不影响推送）。"""
        if not self.enabled or not (prompt_text or "").strip():
            return ""
        try:
            result = await asyncio.wait_for(
                self.translator.generate(
                    prompt_text,
                    system_prompt=self.prompt,
                    umo=umo,
                    temperature=COMMENT_TEMPERATURE,
                    label="评论",
                ),
                timeout=self.translator.timeout,
            )
        except asyncio.TimeoutError:
            self.logger.warning("RSS: AI 评论生成超时（%ss），本条不发评论", self.translator.timeout)
            return ""
        except Exception as exc:  # noqa: BLE001 - 评论失败绝不该影响推送
            self.logger.warning("RSS: AI 评论生成失败: %s", exc)
            return ""
        text = self.clean(result or "")
        if not text:
            self.logger.info("RSS: AI 评论未生成（模型不可用 / 超时 / 返回为空）")
        return text

    # ------------------------------------------------------------------ 清洗
    _PREFIX_RE = re.compile(r"^(?:AI\s*)?(?:评论|点评|吐槽|短评|回复)\s*[:：]\s*")
    _QUOTE_PAIRS = (("「", "」"), ("『", "』"), ("“", "”"), ('"', '"'), ("'", "'"))

    @classmethod
    def clean(cls, text: str) -> str:
        """把模型输出收拾成一条干净的评论（去前缀、去引号、压成一行、限长）。"""
        value = str(text or "").strip()
        if not value:
            return ""
        # 意外的代码块围栏
        value = re.sub(r"^```[a-zA-Z]*\s*\n?|\n?```$", "", value).strip()
        value = cls._PREFIX_RE.sub("", value).strip()
        value = re.sub(r"\s+", " ", value).strip()
        for left, right in cls._QUOTE_PAIRS:
            if len(value) >= 2 and value.startswith(left) and value.endswith(right):
                value = value[len(left): -len(right)].strip()
                break
        return value[:MAX_COMMENT_CHARS].strip()
