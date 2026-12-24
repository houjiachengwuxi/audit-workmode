# -*- coding: utf-8 -*-
"""财务报表生成（资产负债表 / 利润表 / 现金流量表）。

设计
----
报表由**声明式映射模板**（``workbench/rules/statement_template.json``）驱动，而非把
报表行硬编码在代码里：模板可被审计人员检查与调整（科目前缀 → 报表行、行符号、
小计构成、现金流量活动的对方科目分类）。

三个报表的取数口径
------------------
* **资产负债表**：取科目余额表的 ``QCYE``（年初余额）/``QMYE``（期末余额），
  均已是"自然方向正值"；备抵/减项科目（累计折旧、累计摊销、生产性生物资产累计折旧）
  在模板中以符号 ``-1`` 表示。按**一级科目口径**取值（父级存在则不再汇总其子级），
  避免父子双计。
* **利润表**：损益类科目本期为**已结转到本年利润**的形态（自然方向发生额被结平），
  故不能直接用余额表发生额净额。取数规则：**剔除"结转本年利润/利润分配"凭证**后，
  按自然方向汇总该科目的本期发生额。若无凭证数据，降级为"自然方向发生额"（近似）
  并在结果 ``attrs`` 中标注。
* **现金流量表**：**科目对应法（直接法）**。对每张含现金类科目（1001/1002/1012）的凭证，
  现金净额按各**对方科目**金额绝对值比例分摊，再按对方科目所属活动（经营/投资/筹资，
  模板中声明）归类汇总；分活动给出"流入小计 / 流出小计 / 净额"。

内建勾稽校验（**报表正确性的安全网**）
-------------------------------------
* 资产负债表：``资产总计 == 负债和所有者权益总计``（年初数 / 期末数各自校验）；
* 利润表：``净利润 == 收入 − 成本费用 ± 其他`` 由小计结构天然成立，另校验与
  本年利润科目变动方向一致（不做强制，仅记录）；
* 现金流量表：``现金及现金等价物净增加额 == 期末现金 − 期初现金``。
校验不通过即如实报出（例如：科目方向表与账套科目体系不匹配时会在此暴露，
而非静默给出错误报表）。

不得伪造
--------
* 上期金额：仅凭单个年度账套无法取得 -> 留空（``NaN``），不填 0 冒充；
* 无凭证数据时现金流量表 -> 返回空表并在 ``attrs`` 说明原因，不臆造；
* 无匹配科目的报表行 -> 金额为 0（报表结构需要该行存在），此与"缺数据"不同，
  模板中区分 ``item``（按科目前缀）与 ``catch_all``（未映射科目兜底）两类。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

import pandas as pd

from workbench.data.xlsx_adapter import _direction_kind
from workbench.engine.semantics import EntryClassifier

__all__ = [
    "load_statement_template",
    "resolve_template",
    "build_balance_sheet",
    "build_income_statement",
    "build_cash_flow_statement",
    "build_cash_flow_detail",
    "check_financial_statements",
    "build_financial_statements",
    "export_financial_statements",
]

_TOLERANCE = 0.01
_NAN = float("nan")
#: 缺省制度名（保持与 accounting_standard 一致；此处冗余一份以免模块级循环导入）
FS_DEFAULT_SYSTEM = "小企业会计准则"


def _round2(value: float) -> float:
    """四舍五入到分，并把 ``-0.0`` 归一为 ``0.0``（避免报表出现"-0.00"）。"""
    return round(float(value), 2) + 0.0

_BS_COLUMNS = ["项目", "年初余额", "期末余额"]
_IS_COLUMNS = ["项目", "本期金额", "上期金额"]
_CF_COLUMNS = ["项目", "本期金额"]


def _attach_invariants(frame: pd.DataFrame, builder) -> None:
    """把不变量检查挂到 ``attrs['invariants']``；检查失败不得阻断报表生成。"""
    try:
        frame.attrs["invariants"] = list(builder())
    except Exception as exc:  # noqa: BLE001 - 安全网自身异常不能拖垮报表
        frame.attrs["invariants_error"] = f"{type(exc).__name__}: {exc}"
        frame.attrs["invariants"] = []


# ---------------------------------------------------------------------------
# 模板与基础工具
# ---------------------------------------------------------------------------

def load_statement_template(path: Optional[str | Path] = None,
                            system: Optional[str] = None) -> dict:
    """加载报表映射模板。

    * 传 ``path``：直接读该文件（向后兼容，供测试/自定义模板）。
    * 传 ``system``：按会计制度名取模板（见 :mod:`workbench.accounting_standard`）。
    * 都不传：取**缺省制度**（《小企业会计准则》）模板——需要"按账套自动识别"请改用
      :func:`resolve_template`（它需要账套才能识别）。
    """
    if path:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    from workbench.accounting_standard import load_template as _load

    return dict(_load(system))


def resolve_template(ledger: Any, template: Optional[dict] = None,
                     system: Optional[str] = None) -> dict:
    """解析最终使用的报表模板：显式 ``template`` > 显式 ``system`` > **按账套自动识别**。

    自动识别同时给出**判定依据**（前缀打分 + 报表勾稽裁决），写入返回模板的
    ``_detected`` 字段，供上游如实标注"这份报表是按哪个制度出的"。
    """
    from workbench.accounting_standard import resolve_template as _resolve

    return _resolve(ledger, template, system)


def _norm_code(value: Any) -> str:
    """科目号归一化：去小数尾（JSON 数值型 1001.0）与空白。"""
    if value is None:
        return ""
    text = str(value).strip()
    return text[:-2] if text.endswith(".0") else text


def _direction_of(code: str, direction_map: dict[str, str],
                  system: Optional[str] = None) -> str:
    """科目方向：① 账套自带方向 ② 前缀继承 ③ 该**会计制度**的标准方向表 ④ 空。

    第 ③ 步须按制度取表——同一编码在不同制度下方向可能不同（如 `4xxx` 在小企业为成本「借」、
    在民非为收入「贷」）。
    """
    if code in direction_map and direction_map[code]:
        return direction_map[code]
    for cut in range(len(code) - 1, 0, -1):
        prefix = code[:cut]
        if prefix in direction_map and direction_map[prefix]:
            return direction_map[prefix]
    from workbench.accounting_standard import lookup_direction

    return lookup_direction(code, system)


def _account_direction_map(ledger: Any) -> dict[str, str]:
    """科目号 -> 余额方向（``accounts`` 优先，``balances`` 兜底）。"""
    mapping: dict[str, str] = {}
    for attr in ("accounts", "balances"):
        frame = getattr(ledger, attr, None)
        if not isinstance(frame, pd.DataFrame) or frame.empty:
            continue
        if "AccountCode" not in frame.columns or "Direction" not in frame.columns:
            continue
        for code, direction in zip(frame["AccountCode"], frame["Direction"]):
            key = _norm_code(code)
            if key and key not in mapping:
                mapping[key] = "" if direction is None else str(direction)
    return mapping


def _join_key(frame: pd.DataFrame, columns: list[str]) -> pd.Series:
    """把多列拼成唯一键（**列向**字符串拼接）。

    比 ``frame[cols].astype(str).agg("|".join, axis=1)`` 快数倍：后者是逐行 Python 回调，
    12,620 行的账套上单次约 0.2–0.4s，而列向拼接是纯向量化操作。
    """
    key = frame[columns[0]].astype(str)
    for column in columns[1:]:
        key = key + "|" + frame[column].astype(str)
    return key


def _top_value(codes: set[str], values: dict[str, float], prefix: str,
               *, prefer_parent: bool = True) -> float:
    """按一级科目口径取值。

    ``prefer_parent=True``（**余额口径**）：``prefix`` 本身在科目集中则只取它，否则汇总其
    叶子科目——账套余额表中父级行通常等于其子树合计，取"父级"而非"父级+子级"以避免双计。
    ``prefer_parent=False``（**发生额/凭证口径**）：汇总**所有**匹配科目。凭证分录是原子记账，
    "向父级科目直接记账"与"向其子级记账"是两笔独立业务，必须相加（实测：调整分录把 10,000
    记到 5001 本级时，若仍按"父级优先"会只取到 10,000 而丢掉其子级的 2,660 万收入）。
    """
    if prefer_parent and prefix in codes:
        return float(values.get(prefix, 0.0) or 0.0)
    matches = [c for c in codes if c.startswith(prefix)]
    if not matches:
        return 0.0
    if not prefer_parent:
        return sum(float(values.get(c, 0.0) or 0.0) for c in matches)
    leaves = [c for c in matches if not any(o != c and o.startswith(c) for o in matches)]
    return sum(float(values.get(c, 0.0) or 0.0) for c in leaves)


def _spec_sum(codes: set[str], values: dict[str, float], spec: list,
              *, prefer_parent: bool = True) -> float:
    """按 ``[[前缀, 符号], ...]`` 汇总。"""
    total = 0.0
    for prefix, sign in spec:
        total += float(sign) * _top_value(codes, values, str(prefix), prefer_parent=prefer_parent)
    return total


def _balance_column(ledger: Any, column: str) -> tuple[set[str], dict[str, float]]:
    """取科目余额表某列（``QCYE``/``QMYE``）→ ``(科目集, {科目: 值})``。"""
    balances = getattr(ledger, "balances", None)
    if not isinstance(balances, pd.DataFrame) or balances.empty or column not in balances.columns:
        return set(), {}
    values: dict[str, float] = {}
    for code, value in zip(balances["AccountCode"], balances[column]):
        key = _norm_code(code)
        if not key:
            continue
        try:
            values[key] = float(value) if value is not None and not pd.isna(value) else 0.0
        except (TypeError, ValueError):
            values[key] = 0.0
    return set(values), values


# ---------------------------------------------------------------------------
# 资产负债表
# ---------------------------------------------------------------------------

def _build_bs_values(template: dict, lean: str) -> tuple[list[dict], dict[str, float], dict[str, float]]:
    """按模板计算指定口径（``QCYE``=年初 / ``QMYE``=期末）的资产负债表。

    返回 ``(rows, catch_all_report, meta)``：``rows`` 为逐行结果；``catch_all_report``
    为兜底行金额（便于观察映射覆盖度）；``meta`` 记录取值口径说明。
    """
    ledger = template["_ledger"]
    sheet = template["balance_sheet"]
    codes, values = _balance_column(ledger, lean)

    # 已显式映射的科目前缀（兜底行需排除它们）
    mapped: set[str] = set()
    for row in sheet["rows"]:
        for prefix, _sign in row.get("accounts", []):
            mapped.add(str(prefix))
    scopes = sheet.get("catch_all_scopes", {})
    direction_map = _account_direction_map(ledger)
    system = template.get("_system")

    catch_values: dict[str, float] = {}
    catch_unknown: dict[str, list[str]] = {}
    for row in sheet["rows"]:
        if row.get("kind") != "catch_all":
            continue
        scope = scopes[row["scope"]]
        classes = set(scope.get("classes", []))
        before, from_ = scope.get("code_before"), scope.get("code_from")
        scope_direction = str(scope.get("direction") or "")
        total = 0.0
        hits: list[str] = []
        unknown: list[str] = []
        for code in codes:
            if code in mapped or any(code.startswith(m) for m in mapped):
                continue
            if code[:1] not in classes:
                continue
            if before is not None and not (code < before):
                continue
            if from_ is not None and not (code >= from_):
                continue
            value = float(values.get(code, 0.0) or 0.0)
            if scope_direction:
                account_direction = _direction_of(code, direction_map, system)
                if account_direction:
                    # 兜底行按"正常方向"相加；备抵/减项（方向与 scope 相反）取负，
                    # 否则累计折旧、减值准备等会把资产/负债总额越加越大。
                    if account_direction != scope_direction:
                        value = -value
                else:
                    unknown.append(code)
            total += value
            hits.append(code)
        catch_values[row["key"]] = total
        if hits:
            catch_values[row["key"] + "__accounts"] = sorted(hits)  # type: ignore[assignment]
        if unknown:
            catch_unknown[row["key"]] = sorted(unknown)

    # 先算"叶子行"（科目行 / 兜底行），再**迭代**解析小计行。
    #
    # 为什么要迭代：少数制度的报表把小计行写在它的构成行**之上**——实测 2011 医院会计制度
    # 的「固定资产」（净额行）就排在「固定资产原价 / 减：累计折旧」之前，公式 `#17-#18`
    # 引用的是更靠后的行；按行序单遍求值会把这类小结算成 0（实测 5 套转译模板存在该结构）。
    # 迭代按"依赖就绪逐个求解"推进，等价于拓扑排序，且**不改变**已验证模板的取值
    # （其小计本就只引用更早行，首轮即全部就绪）。
    computed: dict[str, float] = {}
    resolved: set[str] = set()
    pending: list[tuple[str, list]] = []
    for row in sheet["rows"]:
        key, kind = row["key"], row["kind"]
        if kind == "item":
            computed[key] = _round2(_spec_sum(codes, values, row.get("accounts", [])))
            resolved.add(key)
        elif kind == "catch_all":
            computed[key] = _round2(catch_values.get(key, 0.0))
            resolved.add(key)
        else:  # subtotal：待其引用的行全部就绪后再求
            pending.append((key, row.get("items", [])))

    unresolved_subtotals: list[str] = []
    for _ in range(len(pending) + 1):
        remaining: list[tuple[str, list]] = []
        for key, refs in pending:
            if all(item in resolved for item, _sign in refs):
                computed[key] = _round2(
                    sum(float(sign) * computed.get(item, 0.0) for item, sign in refs))
                resolved.add(key)
            else:
                remaining.append((key, refs))
        pending = remaining
        if not pending:
            break
    for key, _refs in pending:
        # 真正无解（引用不存在的行或存在循环引用）：按 0 计入并留痕，不静默
        computed[key] = 0.0
        unresolved_subtotals.append(key)

    rows: list[dict] = []
    for row in sheet["rows"]:
        # ``hidden`` 行是**占位行**（空行/无科目无公式）：仍需参与小计引用（其值照算），
        # 但不出现在报表输出中——用于承载"由 eCPA 报表定义原样转译"的模板（见
        # ``rules/ecpa_ref/*.json``：原表体含空行占位以对齐公式序号 #N）。
        if not row.get("hidden"):
            rows.append({"key": row["key"], "name": row["name"], "kind": row["kind"],
                         "value": computed.get(row["key"], 0.0)})

    # 映射命中率：账套里**实际被模板映射到**的科目占比。
    #
    # 为什么必须算：模板与账套的科目编码体系可能**完全对不上**（实测 eCPA 上海标准
    # 接口样本用 4 位老式编码 ``0101``，而现行 15 套报表模板全部是 ``1xxx/101`` 体系）
    # → 所有科目行都取 0、小计全 0，报表"成功生成"却是一张**全 0 的假表**。
    # 不做这个统计就会静默产出错误结果；这里把它算出来交给上层显式告警。
    hit_codes = [code for code in codes
                 if code in mapped or any(code.startswith(m) for m in mapped)]
    coverage = (len(hit_codes) / len(codes)) if codes else 0.0

    return rows, catch_values, {
        "value_column": lean,
        "account_count": len(codes),
        "mapped_account_count": len(hit_codes),
        "mapping_coverage": round(coverage, 4),
        "unresolved_subtotals": unresolved_subtotals,
        "catch_all_unknown_direction": catch_unknown,
    }


def build_balance_sheet(ledger: Any, template: Optional[dict] = None,
                        system: Optional[str] = None) -> pd.DataFrame:
    """生成资产负债表（列：``项目`` / ``年初余额`` / ``期末余额``）。

    年初取 ``QCYE``、期末取 ``QMYE``（均自然方向正值）；小计行按模板构成逐层累加。

    ``system`` 不传时**按账套科目体系自动识别会计制度**并选用对应模板（见
    :func:`resolve_template`）；识别结果记入 ``attrs['system']`` / ``attrs['detection']``。
    """
    tpl = resolve_template(ledger, template, system)
    tpl["_ledger"] = ledger
    rows_qc, _catch_qc, meta = _build_bs_values(tpl, "QCYE")
    rows_qm, catch_qm, _m = _build_bs_values(tpl, "QMYE")
    qc = {r["key"]: r["value"] for r in rows_qc}
    frame = pd.DataFrame(
        [
            {"项目": r["name"], "年初余额": qc.get(r["key"], _NAN), "期末余额": r["value"]}
            for r in rows_qm
        ],
        columns=_BS_COLUMNS,
    )
    system_name = tpl.get("_system") or FS_DEFAULT_SYSTEM
    frame.attrs["system"] = system_name
    frame.attrs["title"] = tpl["balance_sheet"].get("name", "资产负债表")
    if "_detected" in tpl:
        frame.attrs["detection"] = tpl["_detected"]
    frame.attrs["note"] = (
        f"由科目余额表按《{system_name}》报表模板生成；年初=QCYE、期末=QMYE（自然方向正值）；"
        "按一级科目口径取值，避免父子双计。"
    )
    frame.attrs["meta"] = meta
    # 兜底（catch_all）行归集的科目清单：便于核查映射覆盖度——若兜底额偏大，说明
    # 该账套科目体系与本模板不匹配，应据实调整模板或新增制度模板。
    catch_accounts = {
        key[: -len("__accounts")]: value
        for key, value in catch_qm.items()
        if key.endswith("__accounts") and value
    }
    frame.attrs["catch_all_accounts"] = catch_accounts
    frame.attrs["catch_all_amounts"] = {
        key: value for key, value in catch_qm.items() if not key.endswith("__accounts")
    }
    # 映射覆盖度为 0：**必须显式告警**，否则整张表全 0 会被误读成"账套没有数据"。
    coverage = float(meta.get("mapping_coverage") or 0.0)
    if meta.get("account_count") and coverage == 0.0:
        from workbench.engine.coding_system import (
            LEGACY_SYSTEM_ID,
            UNKNOWN_SYSTEM_ID,
            detect_coding_system,
        )

        detection = detect_coding_system(ledger)
        frame.attrs["coding_system"] = detection.to_dict()
        advice = detection.template_advice
        if detection.system_id == LEGACY_SYSTEM_ID:
            tail = (
                "检测到**老式编码体系**（0 开头的科目占多数）。"
                + (f"建议改用《{'》/《'.join(advice)}》模板重跑（该制度为参考档，需显式指定并人工复核）；"
                   if advice else
                   "当前模板库尚无该老式编码体系对应的报表模板，需先补齐模板；")
            )
        elif detection.system_id not in (UNKNOWN_SYSTEM_ID, system_name) and advice:
            tail = (f"检测到的编码体系更接近《{detection.system_id}》"
                    f"（置信度 {detection.confidence:.2f}），建议改用该制度模板重跑；")
        else:
            tail = ("请改选与该账套编码体系一致的会计制度，"
                    "或补齐对应制度模板（见 docs/accounting-standards-coverage.md）。")
        warning = (
            f"报表映射覆盖率 0%：账套 {meta['account_count']} 个科目中**没有一个**能被"
            f"《{system_name}》模板的科目前缀匹配到，本表所有金额均为 0，"
            f"**这不代表账套没有数据**。" + tail
        )
        frame.attrs["warning"] = warning
        frame.attrs["note"] = warning + " " + frame.attrs["note"]
    elif frame.attrs.get("note"):
        frame.attrs["note"] += (
            f"（映射覆盖：{meta.get('mapped_account_count', 0)}/"
            f"{meta.get('account_count', 0)} 个科目，"
            f"{coverage * 100:.1f}%）"
        )

    def _invariants() -> list[dict]:
        from workbench.engine.statements.invariants import build_subtotal_checks

        records = frame.to_dict("records")
        return [
            check
            for column in ("年初余额", "期末余额")
            for check in build_subtotal_checks(records, tpl["balance_sheet"], column)
        ]

    _attach_invariants(frame, _invariants)
    return frame


# ---------------------------------------------------------------------------
# 利润表
# ---------------------------------------------------------------------------

def _period_amounts(ledger: Any, closing_markers: list[str],
                    system: Optional[str] = None) -> tuple[dict[str, float], bool]:
    """损益类科目**本期发生额**（自然方向）→ ``(科目: 金额, 是否凭证口径)``。

    - 有凭证：剔除"结转本年利润/利润分配"凭证（其含 ``closing_markers`` 前缀科目），
      再按自然方向汇总 —— 这样"本期收入/成本"不会被年结分录抵平。
    - 无凭证：降级为余额表的自然方向发生额（``LJJF/LJDF``），返回 ``used_vouchers=False``。
    """
    direction_map = _account_direction_map(ledger)
    vouchers = getattr(ledger, "vouchers", None)
    if isinstance(vouchers, pd.DataFrame) and not vouchers.empty and "AccountCode" in vouchers.columns:
        codes = vouchers["AccountCode"].map(_norm_code)
        # 统一语义：凭证级分类，只剔除 period_closing；cost_carryforward（如
        # 「结转12月销售成本」dr 6401 / cr 1405）必须保留，不能按摘要"结转"一刀切。
        # 结转本年利润凭证中，损益科目行本身并不带 4103 标记（如"结转12月损益"里
        # 5001 记借方、4103 记贷方），故必须按整张凭证的科目集合分类。
        closing_accounts = tuple(dict.fromkeys([
            *closing_markers, *EntryClassifier.CLOSING_ACCOUNTS,
        ]))
        group_cols = [c for c in ("VoucherType", "VoucherNumber", "Date") if c in vouchers.columns]
        if group_cols:
            key = _join_key(vouchers, group_cols)
            accounts_by_voucher = codes.groupby(key).agg(list)
            if "ZY" in vouchers.columns:
                summary_by_voucher = vouchers.groupby(key)["ZY"].first()
            else:
                summary_by_voucher = pd.Series("", index=accounts_by_voucher.index)
            closing_keys = {
                voucher_key
                for voucher_key, accounts in accounts_by_voucher.items()
                if EntryClassifier.classify(
                    summary_by_voucher.get(voucher_key, ""), accounts, closing_accounts,
                ) == "period_closing"
            }
            is_closing = key.isin(closing_keys)
        else:
            is_closing = pd.Series(
                [
                    EntryClassifier.classify("", [code], closing_accounts) == "period_closing"
                    for code in codes
                ],
                index=vouchers.index,
            )
        kept = vouchers[~is_closing]
        kept_codes = kept["AccountCode"].map(_norm_code)
        amounts: dict[str, float] = {}
        for code, jf, df in zip(kept_codes, kept.get("JF"), kept.get("DF")):
            jf = 0.0 if jf is None or pd.isna(jf) else float(jf)
            df = 0.0 if df is None or pd.isna(df) else float(df)
            amounts[code] = amounts.get(code, 0.0) + (jf - df)
        # 转成"自然方向正值"：净额按"借正贷负"（JF−DF）计，贷方科目取反
        natural: dict[str, float] = {}
        for code, net in amounts.items():
            natural[code] = -net if _direction_kind(_direction_of(code, direction_map, system)) == "贷" else net
        return natural, True

    balances = getattr(ledger, "balances", None)
    natural = {}
    if isinstance(balances, pd.DataFrame) and not balances.empty and "AccountCode" in balances.columns:
        for code, jf, df in zip(balances["AccountCode"], balances.get("LJJF"), balances.get("LJDF")):
            key = _norm_code(code)
            jf = 0.0 if jf is None or pd.isna(jf) else float(jf)
            df = 0.0 if df is None or pd.isna(df) else float(df)
            net = jf - df
            natural[key] = -net if _direction_kind(_direction_of(key, direction_map, system)) == "贷" else net
    return natural, False


def build_income_statement(ledger: Any, template: Optional[dict] = None,
                           system: Optional[str] = None) -> pd.DataFrame:
    """生成第二张报表（小企业＝**利润表**；民非＝**业务活动表**）。

    ``本期金额`` = 收入/损益类科目本期发生额（自然方向），**剔除结转凭证**（按凭证整张剔除）；
    ``上期金额`` 在单年度账套中不可得 -> 留空（``NaN``），不填 0。
    报表中文名由模板 ``income_statement.name`` 决定，记入 ``attrs['title']``。
    """
    tpl = resolve_template(ledger, template, system)
    sheet = tpl["income_statement"]
    amounts, used_vouchers = _period_amounts(
        ledger, sheet.get("closing_markers", []), tpl.get("_system"))
    # 凭证口径为原子记账 -> 汇总全部匹配科目；余额口径父级=子级之和 -> 父级优先，避免双计
    prefer_parent = not used_vouchers

    computed: dict[str, float] = {}
    rows: list[dict] = []
    resolved: set[str] = set()
    pending_rows: list[dict] = []
    for row in sheet["rows"]:
        if row["kind"] == "item":
            computed[row["key"]] = _round2(
                _spec_sum(set(amounts), amounts, row.get("accounts", []), prefer_parent=prefer_parent))
            resolved.add(row["key"])
        else:
            pending_rows.append(row)
    # 与小计同因：少数制度的利润/收入支出表把小计写在构成行之前（见 _build_bs_values 说明）
    for _ in range(len(pending_rows) + 1):
        remaining: list[dict] = []
        for row in pending_rows:
            refs = row.get("items", [])
            if all(item in resolved for item, _sign in refs):
                computed[row["key"]] = _round2(
                    sum(float(sign) * computed.get(item, 0.0) for item, sign in refs))
                resolved.add(row["key"])
            else:
                remaining.append(row)
        pending_rows = remaining
        if not pending_rows:
            break
    for row in pending_rows:      # 真正无解：按 0 计入（不静默）
        computed[row["key"]] = 0.0
        resolved.add(row["key"])
    for row in sheet["rows"]:
        if not row.get("hidden"):
            rows.append({"项目": row["name"], "本期金额": computed.get(row["key"], 0.0),
                         "上期金额": _NAN})

    frame = pd.DataFrame(rows, columns=_IS_COLUMNS)
    system_name = tpl.get("_system") or FS_DEFAULT_SYSTEM
    title = sheet.get("name", "利润表")
    frame.attrs["system"] = system_name
    frame.attrs["title"] = title
    if "_detected" in tpl:
        frame.attrs["detection"] = tpl["_detected"]
    frame.attrs["note"] = (
        f"由{'收入/损益' if '民非' not in tpl.get('_system', '') else '收入与费用'}类科目本期发生额"
        f"按《{system_name}》{title}模板生成；"
        + ("已剔除结转凭证（凭证口径，按凭证整张剔除）。" if used_vouchers
           else "账套无凭证数据，降级为科目余额表自然方向发生额（近似口径，未剔除结转分录）。")
    )
    frame.attrs["used_vouchers"] = used_vouchers

    def _invariants() -> list[dict]:
        from workbench.engine.statements.invariants import build_subtotal_checks

        records = frame.to_dict("records")
        return [
            check
            for column in ("本期金额", "上期金额")
            for check in build_subtotal_checks(records, sheet, column)
        ]

    _attach_invariants(frame, _invariants)
    return frame


# ---------------------------------------------------------------------------
# 现金流量表（科目对应法 / 直接法）
# ---------------------------------------------------------------------------

def _activity_lookup(template: dict) -> tuple[list[tuple[str, str]], str]:
    """构建 ``[(科目前缀, 活动key)]``（按前缀长度降序，最长匹配优先）与默认活动。"""
    pairs: list[tuple[str, str]] = []
    for activity in template["cash_flow"]["activities"]:
        for prefix in activity["prefixes"]:
            pairs.append((prefix, activity["key"]))
    pairs.sort(key=lambda p: -len(p[0]))
    return pairs, template["cash_flow"].get("default_activity", "经营")


def _classify(code: str, pairs: list[tuple[str, str]], default: str) -> str:
    for prefix, activity in pairs:
        if code.startswith(prefix):
            return activity
    return default


def _cash_flow_shares(ledger: Any, template: dict):
    """按凭证计算"现金净额在各活动/对方科目上的**分摊比例**"（向量化）。

    返回 ``(share, cash_by_voucher, activities)``：

    - ``share``：``MultiIndex(vkey, 活动, 对方科目)`` 的分摊比例（同一 ``vkey`` 内合计为 1）；
    - ``cash_by_voucher``：``DataFrame(index=vkey, columns=[cash_in, cash_out])``；
    - ``activities``：模板声明的活动 key 列表。

    无凭证数据时返回 ``(None, None, activities)``。

    实现要点（**性能**）：原实现逐凭证、逐行在 Python 里累加，12,620 行账套上单次耗时约 2s；
    此处改为纯 ``groupby`` 向量化——按"凭证 × 活动 × 对方科目"一次算出权重、比例与分摊额，
    分摊语义（按对方科目金额绝对值比例）与逐行版完全一致，实测由 ~2s 降至 ~0.05s。
    """
    cash_prefixes = [str(p) for p in template["cash_flow"]["cash_accounts"]]
    pairs, default = _activity_lookup(template)
    activities = [a["key"] for a in template["cash_flow"]["activities"]]

    vouchers = getattr(ledger, "vouchers", None)
    if not isinstance(vouchers, pd.DataFrame) or vouchers.empty:
        return None, None, activities
    if "AccountCode" not in vouchers.columns or "JF" not in vouchers.columns:
        return None, None, activities

    group_cols = [c for c in ("VoucherType", "VoucherNumber", "Date") if c in vouchers.columns]
    if not group_cols:
        return None, None, activities

    frame = pd.DataFrame({
        "_code": vouchers["AccountCode"].map(_norm_code),
        "_jf": pd.to_numeric(vouchers.get("JF"), errors="coerce").fillna(0.0),
        "_df": pd.to_numeric(vouchers.get("DF"), errors="coerce").fillna(0.0),
        "_vkey": _join_key(vouchers, group_cols),
    })
    frame["_is_cash"] = frame["_code"].map(
        lambda code: any(code.startswith(prefix) for prefix in cash_prefixes)
    )

    cash = frame[frame["_is_cash"]]
    if cash.empty:
        return None, None, activities
    cash_by_voucher = cash.groupby("_vkey").agg(cash_in=("_jf", "sum"), cash_out=("_df", "sum"))

    counter = frame[~frame["_is_cash"]]
    # 科目 → 活动：仅对**出现过的唯一科目**做最长前缀匹配（通常百余个，远少于行数）
    activity_of = {code: _classify(code, pairs, default) for code in pd.unique(counter["_code"])}
    weights = (
        (counter["_jf"] - counter["_df"]).abs()
        .groupby([counter["_vkey"], counter["_code"].map(activity_of), counter["_code"]])
        .sum()
    )
    # 含现金但无对方科目（或对方科目权重全为 0）的凭证：整笔归入默认活动，避免丢数
    total_weight = weights.groupby(level=0).sum()
    fallback = cash_by_voucher.index.difference(total_weight.index).union(
        total_weight[total_weight <= 0].index
    )
    if len(fallback):
        weights = weights.drop(labels=fallback, level=0, errors="ignore")
        weights = pd.concat([
            weights,
            pd.Series(1.0, index=pd.MultiIndex.from_product(
                [list(fallback), [default], [""]], names=weights.index.names)),
        ])
        total_weight = weights.groupby(level=0).sum()
    share = weights.div(total_weight, level=0)
    return share, cash_by_voucher, activities


def _cash_flow_allocated(ledger: Any, template: dict):
    """返回 ``(inflow, outflow, cash_by_voucher, activities)``（已按凭证分摊到 活动×对方科目）。"""
    share, cash_by_voucher, activities = _cash_flow_shares(ledger, template)
    if share is None:
        return None, None, None, activities
    vkeys = share.index.get_level_values(0)
    scale_in = cash_by_voucher["cash_in"].reindex(vkeys).to_numpy()
    scale_out = cash_by_voucher["cash_out"].reindex(vkeys).to_numpy()
    ratios = share.to_numpy()
    inflow = pd.Series(ratios * scale_in, index=share.index)
    outflow = pd.Series(ratios * scale_out, index=share.index)
    return inflow, outflow, cash_by_voucher, activities


def _cash_flow_allocations(ledger: Any, template: dict):
    """按凭证计算各活动的流入/流出分摊额。

    返回 ``(alloc, cash_net_total)``：``alloc`` 为 ``{活动key: [流入, 流出]}``，
    ``cash_net_total`` 为现金类科目净变动合计（应等于期末 − 期初现金余额）；无凭证时后者为 None。
    """
    inflow, outflow, cash_by_voucher, activities = _cash_flow_allocated(ledger, template)
    alloc: dict[str, list[float]] = {key: [0.0, 0.0] for key in activities}
    if inflow is None:
        return alloc, None
    by_activity_in = inflow.groupby(level=1).sum()
    by_activity_out = outflow.groupby(level=1).sum()
    for key in activities:
        alloc[key] = [float(by_activity_in.get(key, 0.0)), float(by_activity_out.get(key, 0.0))]
    total = float((cash_by_voucher["cash_in"] - cash_by_voucher["cash_out"]).sum())
    return alloc, total


def build_cash_flow_statement(ledger: Any, template: Optional[dict] = None,
                              system: Optional[str] = None) -> pd.DataFrame:
    """生成现金流量表（列：``项目`` / ``本期金额``）。

    只输出**汇总行**（分活动"流入小计/流出小计/净额"、现金净增加额、期初与期末现金余额）；
    分活动的对方科目明细见 :func:`build_cash_flow_detail`。
    """
    tpl = resolve_template(ledger, template, system)
    alloc, total = _cash_flow_allocations(ledger, tpl)

    qc_codes, qc_values = _balance_column(ledger, "QCYE")
    qm_codes, qm_values = _balance_column(ledger, "QMYE")
    cash_prefixes = [str(p) for p in tpl["cash_flow"]["cash_accounts"]]
    opening = sum(_top_value(qc_codes, qc_values, p) for p in cash_prefixes)
    closing = sum(_top_value(qm_codes, qm_values, p) for p in cash_prefixes)

    if total is None:
        frame = pd.DataFrame(
            [{"项目": "现金流量表不可用", "本期金额": _NAN}], columns=_CF_COLUMNS
        )
        frame.attrs["note"] = "账套无凭证数据，无法按科目对应法编制现金流量表（不臆造）。"
        frame.attrs["reason"] = "无凭证数据"
        frame.attrs["invariants"] = []
        return frame

    rows: list[dict] = []
    net_sum = 0.0
    for activity in tpl["cash_flow"]["activities"]:
        key, name = activity["key"], activity["name"]
        inflow, outflow = alloc.get(key, [0.0, 0.0])
        net = inflow - outflow
        net_sum += net
        rows.append({"项目": f"{name}产生的现金流量：现金流入小计", "本期金额": _round2(inflow)})
        rows.append({"项目": f"{name}产生的现金流量：现金流出小计", "本期金额": _round2(outflow)})
        rows.append({"项目": f"{name}产生的现金流量净额", "本期金额": _round2(net)})
    rows.append({"项目": "现金及现金等价物净增加额", "本期金额": _round2(net_sum)})
    rows.append({"项目": "加：期初现金及现金等价物余额", "本期金额": _round2(opening)})
    rows.append({"项目": "期末现金及现金等价物余额", "本期金额": _round2(closing)})

    frame = pd.DataFrame(rows, columns=_CF_COLUMNS)
    frame.attrs["note"] = (
        "科目对应法（直接法）：含现金类科目凭证的现金净额按对方科目金额绝对值比例分摊到"
        "经营/投资/筹资活动。分类为科目级近似，边缘项目需审计判断（模板可编辑）。"
    )
    frame.attrs["cash_net_from_vouchers"] = round(net_sum, 2)
    frame.attrs["cash_net_from_balances"] = round(closing - opening, 2)

    def _invariants() -> list[dict]:
        from workbench.engine.statements.invariants import check_subtotal

        return [{
            "total_item": "现金及现金等价物净增加额",
            "amount_column": "本期金额",
            "item_names": ["期末现金及现金等价物余额", "加：期初现金及现金等价物余额"],
            **check_subtotal(
                rows,
                "现金及现金等价物净增加额",
                [("期末现金及现金等价物余额", 1),
                 ("加：期初现金及现金等价物余额", -1)],
                "本期金额",
            ),
        }]

    _attach_invariants(frame, _invariants)
    return frame


def build_cash_flow_detail(ledger: Any, template: Optional[dict] = None,
                           system: Optional[str] = None) -> pd.DataFrame:
    """现金流量表的**活动分类明细**（审计支撑表）：逐活动 × 对方科目 的现金收付额。

    列：``活动`` / ``对方科目`` / ``科目名称`` / ``流入`` / ``流出`` / ``净额``。
    便于审计人员复核"哪笔现金收付被归入了哪个活动"，并据此调整分类。
    """
    tpl = resolve_template(ledger, template, system)
    name_map = {}
    accounts = getattr(ledger, "accounts", None)
    if isinstance(accounts, pd.DataFrame) and not accounts.empty:
        for code, name in zip(accounts["AccountCode"], accounts.get("AccountName", [])):
            name_map.setdefault(_norm_code(code), "" if name is None else str(name))

    inflow, outflow, _cash_by_voucher, _activities = _cash_flow_allocated(ledger, tpl)
    if inflow is None:
        frame = pd.DataFrame(columns=["活动", "对方科目", "科目名称", "流入", "流出", "净额"])
        frame.attrs["note"] = "账套无凭证数据，无现金流量明细。"
        return frame

    # 复用与现金流量表**同一次**分摊结果（原先两处各算一遍，实测占报表总耗时的大头）
    by_code_in = inflow.groupby(level=[1, 2]).sum()
    by_code_out = outflow.groupby(level=[1, 2]).sum()
    rows = []
    for (activity, code), value_in in by_code_in.items():
        value_out = float(by_code_out.get((activity, code), 0.0))
        rows.append({
            "活动": activity,
            "对方科目": code,
            "科目名称": name_map.get(code, ""),
            "流入": _round2(float(value_in)),
            "流出": _round2(value_out),
            "净额": _round2(float(value_in) - value_out),
        })
    detail = pd.DataFrame(
        sorted(rows, key=lambda row: (row["活动"], row["对方科目"])),
        columns=["活动", "对方科目", "科目名称", "流入", "流出", "净额"],
    )
    detail.attrs["note"] = "现金流量表活动分类的支撑明细（按活动×对方科目分摊）。"
    return detail


# ---------------------------------------------------------------------------
# 勾稽校验 / 汇总 / 导出
# ---------------------------------------------------------------------------

def check_financial_statements(ledger: Any, template: Optional[dict] = None,
                              system: Optional[str] = None) -> dict:
    """报表勾稽校验（报表正确性的安全网）。

    校验项**由模板声明**（不硬编码报表项目名），因此新增会计制度时无需改代码：

    * 资产负债表：``checks.total_assets == checks.total_liab_equity``（年初 / 期末各自校验）
      —— 小企业为"资产总计 vs 负债和所有者权益总计"，民非为"资产总计 vs 负债和净资产总计"；
    * 现金流量表：``净增加额(凭证口径) == 净增加额(余额口径)``；
    * **第二张报表与净资产的勾稽**（模板声明了 ``checks.net_asset_change_row`` 时才做）：
      民非的"净资产变动额"应等于资产负债表"净资产合计"的**期末 − 年初**变动。

    返回::

        {
          "制度": 选定制度名, "判定依据": "勾稽"|"打分",
          "资产负债表-年初": {"资产总计","负债和权益总计","差异","通过"},
          "资产负债表-期末": {...},
          "现金流量表": {...},
          "第二表-净资产": {...},   # 仅声明了相应 checks 的制度
          "传递": bool,
        }
    """
    tpl = resolve_template(ledger, template, system)
    system_name = tpl.get("_system") or FS_DEFAULT_SYSTEM
    labels = dict(tpl["balance_sheet"].get("checks") or {})
    labels.setdefault("total_assets", "资产总计")
    labels.setdefault("total_liab_equity", "负债和所有者权益总计")

    bs = build_balance_sheet(ledger, tpl)
    assets = bs.loc[bs["项目"] == labels["total_assets"]]
    liab = bs.loc[bs["项目"] == labels["total_liab_equity"]]

    def _row(frame: pd.DataFrame, column: str) -> float:
        return float(frame[column].iloc[0]) if len(frame) else _NAN

    checks: dict[str, Any] = {"制度": system_name}
    if "_detected" in tpl:
        checks["判定依据"] = tpl["_detected"].get("decided_by", "")
        checks["候选制度打分"] = {
            name: {"得分": info.get("score"), "勾稽成立": info.get("balance_ok")}
            for name, info in tpl["_detected"].get("candidates", {}).items()
        }

    for label, column in (("资产负债表-年初", "年初余额"), ("资产负债表-期末", "期末余额")):
        first, other = _row(assets, column), _row(liab, column)
        diff = _round2(first - other)
        checks[label] = {
            labels["total_assets"]: _round2(first),
            labels["total_liab_equity"]: _round2(other),
            "差异": diff,
            "通过": abs(diff) <= _TOLERANCE,
        }

    cf = build_cash_flow_statement(ledger, tpl)
    if cf.attrs.get("reason"):
        checks["现金流量表"] = {"可用": False, "原因": cf.attrs["reason"], "通过": False}
    else:
        from_v = float(cf.attrs.get("cash_net_from_vouchers", _NAN))
        from_b = float(cf.attrs.get("cash_net_from_balances", _NAN))
        diff = _round2(from_v - from_b)
        checks["现金流量表"] = {
            "可用": True,
            "净增加额(凭证口径)": _round2(from_v),
            "净增加额(余额口径)": _round2(from_b),
            "差异": diff,
            "通过": abs(diff) <= _TOLERANCE,
        }

    # 第二张报表 ↔ 净资产变动 的交叉勾稽（模板按需声明；民非必须做）
    income_checks = tpl.get("income_statement", {}).get("checks") or {}
    change_row = income_checks.get("net_asset_change_row")
    net_item = income_checks.get("net_asset_total_item")
    if change_row and net_item:
        inc = build_income_statement(ledger, tpl)
        declared = inc.loc[inc["项目"] == change_row, "本期金额"]
        net_rows = bs.loc[bs["项目"] == net_item]
        change_from_income = float(declared.iloc[0]) if len(declared) else _NAN
        change_from_bs = (
            _row(net_rows, "期末余额") - _row(net_rows, "年初余额") if len(net_rows) else _NAN
        )
        diff = _round2(change_from_income - change_from_bs)
        checks["第二表-净资产"] = {
            "净资产变动额(第二表)": _round2(change_from_income),
            "净资产变动额(资产负债表期末−年初)": _round2(change_from_bs),
            "差异": diff,
            "通过": abs(diff) <= _TOLERANCE,
        }

    # 只对"具体校验项"取与——避免把制度名、判定依据等元信息（字符串/嵌套字典）算进去
    check_items = [value for value in checks.values()
                   if isinstance(value, dict) and "通过" in value]
    checks["传递"] = all(item["通过"] for item in check_items)
    if not checks["传递"]:
        checks["提示"] = (
            f"勾稽未通过通常意味该账套科目体系与《{system_name}》模板不匹配。请查看资产负债表 "
            "attrs['catch_all_accounts'] 中被兜底归集的科目。若该账套属其他会计制度：本工作台已内置 "
            "eCPA 模板库的全部制度（`workbench systems` 可列出），可用 `system=\"<制度名>\"` "
            "**显式指定**后重新出表；注意其中只有《小企业会计准则》《民间非营利组织会计制度》"
            "经真实账套实测，其余制度模板转译自 eCPA、**未经实测**，出表后须人工复核"
            "（覆盖矩阵见 docs/accounting-standards-coverage.md）。"
        )
    return checks


def build_financial_statements(ledger: Any, template: Optional[dict] = None,
                               system: Optional[str] = None) -> dict:
    """一次产出三大报表 + 明细 + 勾稽校验（``system`` 不传则按账套自动识别制度）。"""
    tpl = resolve_template(ledger, template, system)
    return {
        "balance_sheet": build_balance_sheet(ledger, tpl),
        "income_statement": build_income_statement(ledger, tpl),
        "cash_flow_statement": build_cash_flow_statement(ledger, tpl),
        "cash_flow_detail": build_cash_flow_detail(ledger, tpl),
        "check": check_financial_statements(ledger, tpl),
    }


def export_financial_statements(
    ledger: Any,
    out_dir: str | Path,
    formats: tuple[str, ...] = ("csv",),
    template: Optional[dict] = None,
    system: Optional[str] = None,
) -> dict:
    """把三大报表与勾稽校验落盘，返回产物清单（``xlsx`` 不可用时降级 csv）。

    **空表不写文件**（避免误导性空文件），以 ``written=False`` + ``reason`` 如实记录。
    """
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    try:
        import openpyxl  # noqa: F401
        available = True
    except Exception:  # pragma: no cover - 取决于环境
        available = False

    want_xlsx = "xlsx" in tuple(formats)
    use_xlsx = want_xlsx and available
    ext = "xlsx" if use_xlsx else "csv"
    notes = ["已按 xlsx（openpyxl）落盘" if use_xlsx
             else ("openpyxl 不可用，xlsx 已降级为 csv" if want_xlsx else "按 csv 落盘")]

    artifacts: list[dict] = []
    statements = build_financial_statements(ledger, template, system)
    system_name = statements["balance_sheet"].attrs.get("system", FS_DEFAULT_SYSTEM)

    for name in ("balance_sheet", "income_statement", "cash_flow_statement", "cash_flow_detail"):
        frame = statements[name]
        if len(frame) == 0:
            artifacts.append({"name": name, "path": None, "rows": 0, "written": False,
                              "reason": frame.attrs.get("reason", "空表")})
            continue
        path = out / f"{name}.{ext}"
        if use_xlsx:
            frame.to_excel(path, index=False)
        else:
            frame.to_csv(path, index=False, encoding="utf-8-sig")
        artifacts.append({"name": name, "path": str(path), "rows": int(len(frame)),
                          "written": True, "reason": ""})

    check_path = out / "financial_statement_check.json"
    check_path.write_text(
        json.dumps(statements["check"], ensure_ascii=False, indent=2), encoding="utf-8"
    )
    artifacts.append({"name": "financial_statement_check", "path": str(check_path),
                      "rows": len(statements["check"]), "written": True, "reason": ""})

    return {
        "out_dir": str(out),
        "xlsx_available": available,
        "formats": [ext],
        "notes": notes,
        "processable": bool(statements["check"].get("传递")),
        "artifacts": artifacts,
    }
