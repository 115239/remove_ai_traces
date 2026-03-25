"""
配置管理模块
集中管理所有环境变量配置
"""
import os
from dotenv import load_dotenv

# 加载环境变量
load_dotenv()


class Config:
    """配置类，用于集中管理所有应用配置"""

    def __init__(self):
        # Kimi API 配置
        self.KIMI_API_KEY = os.getenv("KIMI_API_KEY", "")
        self.KIMI_API_BASE = os.getenv("KIMI_API_BASE")
        self.KIMI_MODEL = os.getenv("KIMI_MODEL")

        # 豆包 (Doubao) API 配置 - Responses API
        self.DOUBAO_API_KEY = os.getenv("DOUBAO_API_KEY", "")
        self.DOUBAO_API_BASE = os.getenv("DOUBAO_API_BASE")
        self.DOUBAO_MODEL = os.getenv("DOUBAO_MODEL")

        self.OPENROUTER_MODEL = os.getenv("OPENROUTER_MODEL")
        self.OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY")
        self.OPENROUTER_BASE_URL = os.getenv("OPENROUTER_BASE_URL")

        # de_ai_translation.py 配置
        self.MODEL = os.getenv("MODEL")
        self.WORKERS = int(os.getenv("WORKERS", "4"))

    @staticmethod
    def _validate_required_items(required_items: dict[str, str | None], service_name: str) -> bool:
        """按需校验指定服务必填项。"""
        missing_items = [key for key, value in required_items.items() if not value]
        if missing_items:
            missing = ", ".join(missing_items)
            raise ValueError(f"{service_name} 缺少必需配置项: {missing}")
        return True

    def validate_kimi(self) -> bool:
        return self._validate_required_items(
            {"KIMI_API_KEY": self.KIMI_API_KEY},
            "Kimi",
        )

    def validate_doubao(self) -> bool:
        return self._validate_required_items(
            {"DOUBAO_API_KEY": self.DOUBAO_API_KEY},
            "Doubao",
        )

    def validate_openrouter(self) -> bool:
        return self._validate_required_items(
            {"OPENROUTER_API_KEY": self.OPENROUTER_API_KEY},
            "OpenRouter",
        )


# 全局配置实例
config = Config()
