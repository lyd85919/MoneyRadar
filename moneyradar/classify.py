"""任务分类与技能标签抽取。

用于统计「有效外包任务数量」：并非所有社区帖子都是付费任务，
需要按文本特征区分岗位招聘、项目外包与普通讨论。
"""

from __future__ import annotations

import re

# 技能关键词（命中即作为标签，大小写不敏感）
SKILL_KEYWORDS: tuple[str, ...] = (
    "Java", "Python", "Go", "Golang", "PHP", "Ruby", "Rust", "C++", "C#", ".NET",
    "Node.js", "TypeScript", "JavaScript", "Vue", "React", "Angular", "小程序",
    "Android", "iOS", "Flutter", "React Native", "Unity", "Cocos", "Unreal",
    "前端", "后端", "全栈", "服务端", "客户端", "嵌入式", "单片机", "PLC",
    "算法", "机器学习", "深度学习", "大模型", "AI", "多模态", "推荐", "NLP",
    "数据挖掘", "数据分析", "爬虫", "测试", "运维", "SRE", "DevOps",
    "数据库", "MySQL", "Redis", "Kafka", "Flutter", "Electron", "SaaS",
    "产品经理", "UI", "UE", "交互", "美术", "游戏", "音视频", "直播",
)

# 招聘岗位特征
_JOB_KEYWORDS = ("招聘", "岗位", "职位", "急招", "内推", "诚聘", "招募", "HC", "求职", "简历")
# 项目外包 / 接单特征
_OUTSOURCING_KEYWORDS = ("外包", "接单", "私活", "需求", "报价", "工期", "交付", "乙方", "开发一个", "做一个")
# 预算类特征
_BUDGET_KEYWORDS = ("预算", "薪资", "报酬", "价格", "费用", "日薪", "月薪", "年薪", "元", "¥", "￥", "K", "万")

# 讨论类特征（远程社区日常讨论）
_DISCUSSION_KEYWORDS = ("聊聊", "求助", "吐槽", "分享", "记录", "周记", "面试", "学习", "提问")


def _norm(text: str | None) -> str:
    if not text:
        return ""
    return re.sub(r"[ \t\u3000]+", " ", text).lower()


def extract_tags(text: str | None, limit: int = 8) -> list[str]:
    """从标题 + 正文抽取技能标签。"""
    if not text:
        return []
    haystack = text.lower()
    tags: list[str] = []
    for keyword in SKILL_KEYWORDS:
        if keyword.lower() in haystack:
            tags.append(keyword)
        if len(tags) >= limit:
            break
    return tags


def classify(title: str | None, description: str | None = None) -> dict[str, object]:
    """判定任务类型。

    返回::

        {
            "task_kind": "招聘岗位" | "项目外包" | "社区讨论",
            "is_paid_task": bool,
            "signals": {...}
        }
    """
    haystack = _norm(f"{title or ''} {description or ''}")
    job_hit = any(k.lower() in haystack for k in _JOB_KEYWORDS)
    outsourcing_hit = any(k.lower() in haystack for k in _OUTSOURCING_KEYWORDS)
    budget_hit = any(k.lower() in haystack for k in _BUDGET_KEYWORDS)
    discussion_hit = any(k.lower() in haystack for k in _DISCUSSION_KEYWORDS)

    if job_hit and (budget_hit or outsourcing_hit):
        kind = "招聘岗位"
    elif outsourcing_hit and budget_hit:
        kind = "项目外包"
    elif job_hit:
        kind = "招聘岗位"
    elif outsourcing_hit:
        kind = "项目外包"
    else:
        kind = "社区讨论"

    is_paid_task = kind != "社区讨论" and (budget_hit or job_hit or outsourcing_hit)
    if kind == "招聘岗位" and not budget_hit:
        # 招聘帖没有薪资信息时仍属于付费岗位，但预算缺失
        is_paid_task = True

    return {
        "task_kind": kind,
        "is_paid_task": is_paid_task,
        "signals": {
            "job": job_hit,
            "outsourcing": outsourcing_hit,
            "budget": budget_hit,
            "discussion": discussion_hit,
        },
    }
