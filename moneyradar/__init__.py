"""MoneyRadar —— 国内付费任务采集（M0 可行性验证版）。

分层结构，保证「配置 / 采集逻辑 / 数据存储」相互独立：

* ``config``    —— 配置读取
* ``adapters``  —— 每个平台一个独立采集适配器
* ``storage``   —— SQLite 持久化 + JSON 导出
* ``dedup``     —— 去重
* ``pipeline``  —— 采集编排（单来源失败不影响其他来源）
* ``cli``       —— 统一命令行入口
"""

__version__ = "0.1.0"

__all__ = ["__version__"]
