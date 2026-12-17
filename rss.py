from dataclasses import dataclass, field


@dataclass
class RSSItem:
    """一条 RSS 条目。"""

    chan_title: str
    title: str
    link: str
    description: str
    pubDate: str
    pubDate_timestamp: int
    pic_urls: list[str] = field(default_factory=list)
    feed_url: str = ""  # 该条目所属的订阅源地址，用于查该订阅的独立配置
    video_url: str = ""  # 视频帖的播放页链接（没有视频时为空）
    video_covers: list[str] = field(default_factory=list)  # 视频帖的封面图（<video poster>）
    video_total: int = 0  # 这条帖有几段视频（0 = 没有视频；多视频帖用封面数还原）
    block_word: str = ""  # 原文命中的屏蔽词（解析时就查好，含被长度截断掉的部分）
    block_where: str = ""  # 命中位置：标题 / 正文
    full_title: str = ""  # 未截断的完整标题（AI 评论 / 屏蔽词用；空 = 同 title）
    full_description: str = ""  # 未截断的完整正文（AI 评论用；空 = 同 description）

    def __str__(self) -> str:
        return f"{self.title} - {self.link} - {self.description} - {self.pubDate}"
