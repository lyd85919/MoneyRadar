"""配置加载。

配置与代码完全解耦：改配置不需要改代码，代码不写死任何域名之外的假设。
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_CONFIG_PATH = Path("config/config.toml")


@dataclass
class Config:
    """已加载的配置。"""

    path: Path
    root: Path
    raw: dict[str, Any] = field(default_factory=dict)

    # ------------------------------------------------------------------
    @classmethod
    def load(cls, path: str | Path | None = None) -> "Config":
        config_path = Path(path or DEFAULT_CONFIG_PATH).expanduser()
        if not config_path.is_absolute():
            config_path = (Path.cwd() / config_path).resolve()
        if not config_path.exists():
            raise FileNotFoundError(f"配置文件不存在：{config_path}")
        with config_path.open("rb") as handle:
            raw = tomllib.load(handle)
        # 配置文件位于 <root>/config/config.toml 时，root 取其上级目录
        root = config_path.parent.parent if config_path.parent.name == "config" else config_path.parent
        return cls(path=config_path, root=root, raw=raw)

    # ------------------------------------------------------------------
    @property
    def general(self) -> dict[str, Any]:
        return dict(self.raw.get("general", {}))

    @property
    def network(self) -> dict[str, Any]:
        return dict(self.raw.get("network", {}))

    @property
    def source_names(self) -> list[str]:
        return list(self.raw.get("source", {}).keys())

    def source(self, name: str) -> dict[str, Any]:
        return dict(self.raw.get("source", {}).get(name, {}))

    def enabled_sources(self, only: list[str] | None = None) -> list[str]:
        names = only or self.source_names
        result = []
        for name in names:
            if name not in self.raw.get("source", {}):
                raise KeyError(f"配置中没有来源：{name}（可用：{', '.join(self.source_names)}）")
            if self.source(name).get("enabled", True):
                result.append(name)
        return result

    # ------------------------------------------------------------------
    def resolve(self, value: str | Path) -> Path:
        """把配置里的相对路径解析为绝对路径（相对项目根目录）。"""
        candidate = Path(value).expanduser()
        if candidate.is_absolute():
            return candidate
        return (self.root / candidate).resolve()

    @property
    def output_dir(self) -> Path:
        return self.resolve(self.general.get("output_dir", "data"))

    @property
    def database_path(self) -> Path:
        return self.resolve(self.general.get("database_path", "data/moneyradar.db"))
