"""账套规范化数据模型（Task 3.1）。

字段以示例账套紧凑数据集（<path>\\ht\\compact\\*.jsonl）的实际结构为准。
pydantic 模型承担"模式契约"角色：字段名与类型即账套表结构文档，可用于单行
记录校验（``Model.model_validate(dict)``）与空表占位列生成；加载器返回的
``LedgerData`` 以 DataFrame 形态持有全量数据（含未建模的附加列，pydantic
默认忽略未知字段），即"pydantic 模型 + DataFrame 双形态"。
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field


class AccountCode(BaseModel):
    """科目表（AccountCode.jsonl）。"""

    AccountCode: str
    AccountName: str = ""
    Direction: str = ""  # 余额方向：借方/贷方


class AccountBalance(BaseModel):
    """科目余额表（AccountBalance.jsonl）。

    - QCYE/LJJF/LJDF/QMYE：期初余额 / 累计借方 / 累计贷方 / 期末余额
    - J1..J12 / D1..D12：1-12 月借方 / 贷方发生额
    - TZ*（审计调整）、CFL*（差错更正）系列为审定口径字段
    """

    AccountCode: str
    AccountName: str = ""
    Direction: str = ""
    QCYE: float = 0.0
    LJJF: float = 0.0
    LJDF: float = 0.0
    QMYE: float = 0.0
    J1: float = 0.0
    J2: float = 0.0
    J3: float = 0.0
    J4: float = 0.0
    J5: float = 0.0
    J6: float = 0.0
    J7: float = 0.0
    J8: float = 0.0
    J9: float = 0.0
    J10: float = 0.0
    J11: float = 0.0
    J12: float = 0.0
    D1: float = 0.0
    D2: float = 0.0
    D3: float = 0.0
    D4: float = 0.0
    D5: float = 0.0
    D6: float = 0.0
    D7: float = 0.0
    D8: float = 0.0
    D9: float = 0.0
    D10: float = 0.0
    D11: float = 0.0
    D12: float = 0.0
    TZJ: float = 0.0
    TZD: float = 0.0
    CFLJ: float = 0.0
    CFLD: float = 0.0
    TZYE: float = 0.0
    QCTZJ: float = 0.0
    QCTZD: float = 0.0
    QCCFLJ: float = 0.0
    QCCFLD: float = 0.0
    TZQCYE: float = 0.0
    ItemFlag: bool = False
    EndFlag: bool = False
    WBFlag: bool = False


class AuditVoucher(BaseModel):
    """凭证明细表（AuditVoucher.jsonl）：每行一条分录，Date 已解析为 datetime。"""

    VoucherID: int
    VoucherType: str = ""  # 凭证字（记/收/付/转）
    VoucherNumber: str = ""  # 凭证号
    Date: Optional[datetime] = None  # /Date(NNNN)/ 解析结果
    ZY: str = ""  # 摘要
    AccountCode: str = ""
    AccountName: str = ""
    JF: float = 0.0  # 借方金额
    DF: float = 0.0  # 贷方金额
    OrderNumber: int = 0  # 分录序号
    WLHCode: Optional[str] = None  # 往来单位编码
    WLHName: Optional[str] = None
    XMCode: Optional[str] = None  # 项目编码
    XMName: Optional[str] = None
    #: 辅助核算扩展列（.ecpa 的 PZFL / SH2.1 的凭证辅助字段）。
    #: 均为可选：老数据源没有这些列时保持 None，不影响既有取数。
    KHCode: Optional[str] = None  # 客户编码
    KHName: Optional[str] = None
    GYSCODE: Optional[str] = None  # 供应商编码
    GYSName: Optional[str] = None
    BMCode: Optional[str] = None  # 部门编码
    BMName: Optional[str] = None
    YGCode: Optional[str] = None  # 个人/员工编码
    YGName: Optional[str] = None


class TrialBalance(BaseModel):
    """试算平衡表（TrialBalance.jsonl）：审定报表口径（TypeID 区分表种，Direction 区分方向）。"""

    BalanceID: int = 0
    TypeID: int = 0
    Item: str = ""  # 报表项目名
    AuditItemName: str = ""  # 审定项目名
    ReportItemName: str = ""
    Direction: str = ""
    QC: float = 0.0  # 期初数
    QCAdjusted: float = 0.0
    QM: float = 0.0  # 期末数
    QMAdjusted: float = 0.0  # 审定期末数
    AdjustJF: float = 0.0  # 调整借方
    AdjustDF: float = 0.0  # 调整贷方
    AdjustQCJF: float = 0.0
    AdjustQCDF: float = 0.0
    RowNum: int = 0
    iPosition: int = 0


class Adjustment(BaseModel):
    """调整分录台账（Adjustment.jsonl）：审计调整分录，与底稿联动。"""

    AdjustID: int = 0
    WorkPaperID: int = 0
    AdjustNo: str = ""  # 调整分录号（如 C00001）
    OrderNumber: int = 0
    AdjustPeriod: int = 0  # 调整期间
    AdjustType: int = 0  # 调整类型（1=重分类等）
    AdjustReason: str = ""
    ReportItemName: str = ""
    KMCode: str = ""  # 调整科目编码
    KM1: str = ""  # 一级科目名
    KM2: str = ""  # 明细对象
    JF: float = 0.0
    DF: float = 0.0
    JF2: float = 0.0
    DF2: float = 0.0
    AdjustOrNot: bool = False  # 是否采用
    AdjustOrNotReason: Optional[str] = None
    CheckMan: str = ""
    CheckDate: Optional[datetime] = None
    ReCheckMan: str = ""
    ReCheckDate: Optional[datetime] = None
    ItemCode: str = ""


class Workpaper(BaseModel):
    """底稿注册表（Workpaper.jsonl）：最小字段。"""

    ID: int
    sName: str = ""
    Folder: Optional[str] = None
    iType: int = 0
    AuditItem: Optional[str] = None
    IndexNo: Optional[str] = None


class WorkPaperDataName(BaseModel):
    """底稿命名区域表（WorkPaperDataName.jsonl）：底稿命名区域的取值。"""

    ID: int = 0
    WorkPaperID: int = 0
    RegionName: str = ""
    vData: str = ""
    TextExt: Optional[str] = None


class WorkPaperData(BaseModel):
    """底稿单元格数据表（WorkPaperData.jsonl）：Row/Col 定位，Tag 为取数公式（Task 5 解析对象）。"""

    ID: int = 0
    WorkPaperID: int = 0
    Row: int = 0
    Col: int = 0
    Tag: Optional[str] = None
    vData: Optional[str] = None
    TextExt: Optional[str] = None


class LedgerData(BaseModel):
    """账套顶层容器：以 DataFrame 形态持有全部核心实体（pydantic + DataFrame 双形态）。"""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    accounts: pd.DataFrame  # 科目表
    balances: pd.DataFrame  # 科目余额表
    vouchers: pd.DataFrame  # 凭证明细
    trial_balance: pd.DataFrame  # 试算平衡表
    adjustments: pd.DataFrame  # 调整台账
    workpapers: pd.DataFrame  # 底稿注册
    workpaper_data_names: pd.DataFrame  # 底稿命名区域
    workpaper_data: pd.DataFrame  # 底稿单元格（含公式 Tag）

    source: str = ""  # 数据来源（JSONL 目录或账套库路径）
    loaded_at: datetime = Field(default_factory=datetime.now)

    #: 附加实体（非核心账套表的扩展数据）。键为实体名，值为 DataFrame。
    #:
    #: 目前用于 .ecpa 查证账套的**辅助核算层**与**原版分析结果**：
    #: ``aux_items``（辅助项目档案）/ ``aux_balances``（辅助核算余额）/ 
    #: ``aging_setup``+``aging_result``（原版账龄分析设置与结果）/ ``profit_data``（损益数据）。
    #: 其他入口（紧凑 JSONL / 国标 XML / .eadt）不含这些表，故默认为空 dict——
    #: 引擎据此判断"有无该维度"，有则真算、无则诚实降级。
    extras: dict[str, pd.DataFrame] = Field(default_factory=dict)

    #: 账套快照身份（主体 / 期间 / 来源哈希 / 调整版本）。为可选字段：
    #: 旧调用方不传时保持 None，既有构建方式不受影响。
    snapshot: dict | None = None

    def summary(self) -> dict[str, int]:
        """各实体行数摘要（不含 extras）。"""
        return {attr: len(getattr(self, attr)) for attr in ENTITY_MODELS}


# 实体属性名 -> pydantic 模型类（供加载器生成空表占位列，也即 LedgerData 持有的实体清单）
ENTITY_MODELS: dict[str, type[BaseModel]] = {
    "accounts": AccountCode,
    "balances": AccountBalance,
    "vouchers": AuditVoucher,
    "trial_balance": TrialBalance,
    "adjustments": Adjustment,
    "workpapers": Workpaper,
    "workpaper_data_names": WorkPaperDataName,
    "workpaper_data": WorkPaperData,
}
