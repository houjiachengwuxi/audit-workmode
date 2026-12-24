"""全局配置模块：从环境变量与 .env 文件读取配置项，并提供合理默认值。

支持的环境变量（详见项目根目录 .env.example）：
- ``DATA_DIR``     数据目录（账套数据、规则资产与产出存放位置）
- ``LLM_BASE_URL`` OpenAI 兼容接口端点（默认 Deepseek）
- ``LLM_MODEL``    模型名称
- ``LLM_API_KEY``  接口密钥（通过环境变量或 .env 注入，禁止写死在代码或文档中）
"""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """工作台全局配置（pydantic-settings 驱动，环境变量优先于 .env 与默认值）。"""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # 数据目录：账套数据、规则资产与工作流产出的存放位置
    DATA_DIR: Path = Path("data")
    # OpenAI 兼容端点，默认 Deepseek
    LLM_BASE_URL: str = "https://api.deepseek.com"
    # 默认模型名称
    LLM_MODEL: str = "deepseek-chat"
    # API 密钥：默认为空，由环境变量或 .env 提供
    LLM_API_KEY: str = ""
    #: 强制 MOCK（测试隔离 / 离线演示用）：true 时不发起任何真实请求，即使已配置密钥
    LLM_MOCK: bool = False
    #: OCR 引擎策略：auto（默认，优先本地 OCR，失败才回退云端多模态）/ local（只允许本地，
    #: 保证客户资料不出本机）/ llm（只允许云端多模态）
    OCR_ENGINE: str = "auto"
    #: 本地专用模式：true 时禁止任何云端调用（含 OCR 与 LLM），用于客户数据保密场景
    LLM_LOCAL_ONLY: bool = False
    #: 视觉 OCR 专用端点（OpenAI 兼容）。留空则沿用 ``LLM_BASE_URL``。
    #: 典型用法：本机 Ollama 跑 ``xiaomi-ocr-0`` → ``http://127.0.0.1:11434/v1``
    OCR_VISION_BASE_URL: str = ""
    #: 视觉 OCR 专用模型名。留空则沿用 ``LLM_MODEL``。如 ``xiaomi-ocr-0``。
    OCR_VISION_MODEL: str = ""
    #: 视觉 OCR 专用密钥。本机端点（Ollama）填任意非空串即可（如 ``ollama``）；
    #: 留空则沿用 ``LLM_API_KEY``。
    OCR_VISION_API_KEY: str = ""
    # eCPA 账套库（.eadt/.ecpa）厂商默认数据库密码（公开的厂商默认值，本项目合规拥有样本）。
    # 可通过环境变量 ECPA_DB_PASSWORD 覆盖；随包 dump_query.ps1 内以码点拼接同一默认值（脚本须 ASCII-only）。
    ECPA_DB_PASSWORD: str = "eCPA审计软件123456"
    # 日志级别（DEBUG/INFO/WARNING/ERROR/CRITICAL），由入口调用 configure_logging() 生效
    LOG_LEVEL: str = "WARNING"


#: 项目固定 ``.env`` 路径（``03_workbench/.env``）——不依赖启动时的当前目录。
ENV_FILE: Path = Path(__file__).resolve().parent.parent / ".env"


@lru_cache
def get_settings() -> Settings:
    """返回进程级单例配置对象。

    显式绑定 ``03_workbench/.env``：服务从任意目录启动都能读到同一份配置
    （早期 ``env_file=".env"`` 依赖 CWD，换目录启动会静默读不到密钥）。
    """
    return Settings(_env_file=str(ENV_FILE))


def reload_settings() -> Settings:
    """配置变更后重新加载（清 lru_cache），返回新实例。"""
    get_settings.cache_clear()
    return get_settings()
