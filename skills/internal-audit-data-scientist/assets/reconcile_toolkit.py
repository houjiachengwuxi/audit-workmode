# -*- coding: utf-8 -*-
"""
reconcile_toolkit.py —— 通用两表核对攻坚工具箱（rt）

目的：任何两张明细表（序时账 vs 银行流水、销售 vs 收款、台账 vs 系统导出……）
做资金/交易核对时，把"无关联键 / 日期基准不一致 / 粒度不同 / 编码体系不同"
四类僵局的攻坚手法变成与列名、数据集无关的可复用函数。

设计原则：
1. 列探测基于关键词与取值分布，不硬编码任何具体列名；
2. 所有匹配计数强制双实现交叉验证（min-count 法 vs 逐笔贪心法），
   不一致即抛异常 —— 从机制上杜绝单实现 bug 造成的虚假匹配率；
3. 窗口匹配内置不变量：±0 天匹配数必须等于精确匹配数；
4. 交付合规检查（数字溯源 + 攻坚记录表完整性）内置，notebook 末尾直接调用。
"""
import datetime as dt
import itertools
import re
from collections import Counter, defaultdict

import numpy as np
import pandas as pd

# ---------------- 列探测 ----------------

KW = {
    'date': ('日期', 'date'),
    'amount': ('金额', '发生额', 'amount', 'amt'),
    'account': ('账号', '账户', '科目', 'account', 'acct', '号码'),
    'direction': ('方向', '借', '贷', 'direction'),
}


def detect(df, kind):
    """按关键词探测列。kind ∈ date/amount/account/direction"""
    return [c for c in df.columns if any(k in str(c).lower() for k in KW[kind])]


def profile(df, name, top=6):
    """全列画像：dtype、缺失、唯一值数、取值 top —— 用于发现可用关联字段"""
    rows = []
    for c in df.columns:
        vc = df[c].astype(str).value_counts(dropna=False)
        rows.append({
            '表': name, '列': c, 'dtype': str(df[c].dtype),
            '缺失': int(df[c].isna().sum()), '唯一值': int(df[c].nunique()),
            '取值top': '; '.join(f'{k}:{v}' for k, v in vc.head(top).items()),
        })
    return pd.DataFrame(rows)


def parse_dates(series):
    """把任意列尝试解析为日期（不可解析→NaT）。返回 datetime.date 序列。

    2026-09-10 段3 修（pandas 3.0.5 兼容性，工具箱 2.1.0 -> 2.1.1）：
    自由文本列（实测 A.摘要 4,936 个唯一值、B.行项目文本 1,595 个唯一值）中
    若部分值可解析为带时区、部分为不带时区，pd.to_datetime(errors='coerce')
    在 pandas 3.0.5 下不再静默 coerce，而是抛 ValueError: Mixed timezones detected
    —— 使 _col_roles / attention / deep_look 在任何含描述类文本列的表上直接失败
    （阻塞探索模式第2步“关注点清单每表必跑”与收敛条件④）。
    修法：原样试一次；抛 ValueError/TypeError 即判定该列不是可用日期列，返回全 NaT。
    语义安全：只有 pandas 自己都拒绝解析的列才走这条分支，正常日期列行为不变。
    """
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')  # 文本列探测时 dateutil 回退警告不影响判定，吞掉防污染输出
        try:
            return pd.to_datetime(series, errors='coerce').dt.date
        except (ValueError, TypeError):
            return pd.Series(pd.NaT, index=series.index, dtype='datetime64[ns]').dt.date


# ---------------- 编码对齐（局限四） ----------------

def _cand_fns():
    return {
        '原样': lambda x: str(x).strip(),
        '去前导0': lambda x: (str(x).strip().lstrip('0') or '0'),
        '去子户后缀': lambda x: re.sub(r'[-_]\d{1,4}$', '', str(x).strip()),
        '去前导0+后缀': lambda x: (re.sub(r'[-_]\d{1,4}$', '', str(x).strip()).lstrip('0') or '0'),
    }


def align_ids(sa, sb):
    """自动选择两表账号/编码字段的规范化策略。选优按 (唯一值交集, 行覆盖数) **双指标**：
    交集相同时取行覆盖更多者，避免平分保留先遍历策略而少覆盖行。
    （2026-09-10 资金核对实测缺陷：「原样/去前导0」与「去前导0+后缀」交集同为 5，
      旧版平分取先遍历者，少覆盖 11 行 B 侧记录。）
    返回 dict(交集数, 覆盖行数, A策略, B策略, fa, fb)；用 fa/fb 应用后再核对。
    覆盖行数 = A 侧取值落在交集内的行数 + B 侧同，衡量规范化后真正可参与核对的行量。"""
    best = None
    fns = _cand_fns()
    for na, fa in fns.items():
        ma = sa.map(fa)
        va = set(ma)
        for nb, fb in fns.items():
            mb = sb.map(fb)
            inter_set = va & set(mb)
            inter = len(inter_set)
            cov = int(ma.isin(inter_set).sum()) + int(mb.isin(inter_set).sum())
            if best is None or (inter, cov) > (best['交集数'], best['覆盖行数']):
                best = {'交集数': inter, '覆盖行数': cov,
                        'A策略': na, 'B策略': nb, 'fa': fa, 'fb': fb}
    return best


# ---------------- 匹配计数（局限一） ----------------

def match_mincount(keys_a, keys_b):
    ca, cb = Counter(keys_a), Counter(keys_b)
    return sum(min(c, cb.get(k, 0)) for k, c in ca.items())


def match_greedy(keys_a, keys_b):
    remain = Counter(keys_b)
    m = 0
    for k in keys_a:
        if remain.get(k, 0) > 0:
            remain[k] -= 1
            m += 1
    return m


def match_validated(keys_a, keys_b, label=''):
    """双实现交叉验证的匹配计数；不一致直接抛异常（禁止采信未验证数字）"""
    m1 = match_mincount(keys_a, keys_b)
    m2 = match_greedy(keys_a, keys_b)
    if m1 != m2:
        raise AssertionError(
            f'匹配数交叉验证失败({label}): min-count={m1} vs 贪心={m2}，先查实现 bug')
    return m1


def window_match(pairs_a, pairs_b, days, return_offsets=False):
    """窗口匹配：pairs = [(前缀键元组, 日期)]，前缀键通常=(账号,金额)。
    按前缀分组 + 日期排序贪心（区间图最优匹配）。"""
    fb = defaultdict(list)
    for pre, d in pairs_b:
        fb[pre].append(d)
    for k in fb:
        fb[k].sort()
    ptr, offs = {}, Counter()
    m = 0
    for pre, d in sorted(pairs_a, key=lambda x: (str(x[0]), x[1])):
        lst = fb.get(pre)
        if not lst:
            continue
        i = ptr.get(pre, 0)
        lo, hi = d - dt.timedelta(days=days), d + dt.timedelta(days=days)
        while i < len(lst) and lst[i] < lo:
            i += 1
        if i < len(lst) and lst[i] <= hi:
            offs[(lst[i] - d).days] += 1
            m += 1
            i += 1
        ptr[pre] = i
    return (m, offs) if return_offsets else m


def window_schedule(pairs_a, pairs_b, n_a, n_b, days_list=(0, 1, 3, 7, 14, 30)):
    """窗口匹配率表；内置不变量：±0 必须等于 (前缀键+日期) 精确匹配数"""
    exact = match_validated([pre + (d,) for pre, d in pairs_a],
                            [pre + (d,) for pre, d in pairs_b], '精确')
    rows = []
    for w in days_list:
        m = window_match(pairs_a, pairs_b, w)
        if w == 0 and m != exact:
            raise AssertionError(f'不变量被破坏: ±0窗口={m} != 精确匹配={exact}')
        rows.append({'窗口±天': w, '匹配对数': m,
                     'A覆盖率%': round(m / n_a * 100, 2),
                     'B覆盖率%': round(m / n_b * 100, 2)})
    return pd.DataFrame(rows), exact


# ---------------- 方向映射（全组合实测） ----------------

def explore_direction(prefix_a, dirs_a, prefix_b, dirs_b, label=''):
    """prefix_x = [(账号,日期,金额)]（不含方向），dirs_x = 方向取值序列。
    对取值 ≤3 的方向字段做全映射组合实测，按匹配数排序。"""
    ua = sorted(set(dirs_a.astype(str)))
    ub = sorted(set(dirs_b.astype(str)))
    if len(ua) > 3 or len(ub) > 3:
        raise ValueError(f'方向取值过多({ua} / {ub})，请先画像确认字段含义')
    rows = []
    for perm in itertools.permutations(ub, len(ua)):
        mapping = dict(zip(ua, perm))
        ka = [p + (mapping[d],) for p, d in zip(prefix_a, dirs_a.astype(str))]
        kb = [p + (d,) for p, d in zip(prefix_b, dirs_b.astype(str))]
        rows.append({'映射': str(mapping),
                     '匹配数': match_validated(ka, kb, label + str(mapping))})
    return pd.DataFrame(rows).sort_values('匹配数', ascending=False).reset_index(drop=True)


# ---------------- 日净额对平与符号约定（局限二） ----------------

def daily_net_recon(dates_a, signed_a, dates_b, signed_b, tol=0.01, common_range=True):
    """两表带符号金额按日净额对平。
    返回 dict(对平天数, 总天数, 占比%, 单侧无数据天数, 口径, 差额最大日)

    common_range=True（默认）：分母裁到两表的**共同日期区间** [max(起), min(止)]，而非日期并集。
    并集口径会把大量"单侧根本没数据"的日子算进分母，对平占比失去审计意义
    （2026-09-10 实测：并集口径 118/819 天 = 14.41%）。
    传 common_range=False 可回到旧的并集口径；返回值的「口径」字段会标明用的哪种。"""
    na = pd.Series(list(signed_a), index=list(dates_a)).groupby(level=0).sum()
    nb = pd.Series(list(signed_b), index=list(dates_b)).groupby(level=0).sum()
    all_days = na.index.union(nb.index)
    if len(na) == 0 or len(nb) == 0:
        return {'对平天数': 0, '总天数': len(all_days), '对平占比%': 0.0,
                '单侧无数据天数': len(all_days), '口径': '一侧为空，无法对平',
                '差额最大日': {}}
    lo, hi = max(na.index.min(), nb.index.min()), min(na.index.max(), nb.index.max())
    if common_range and lo <= hi:
        days = all_days[(all_days >= lo) & (all_days <= hi)]
        scope = f'共同区间 {lo} ~ {hi}'
    else:
        days = all_days
        scope = '日期并集（未裁剪，占比无审计意义，慎用）'
    ra, rb = na.reindex(days), nb.reindex(days)
    diff = ra.fillna(0) - rb.fillna(0)
    bal = int((diff.abs() <= tol).sum())
    worst = diff.abs().sort_values(ascending=False).head(5)
    return {'对平天数': bal, '总天数': len(days),
            '对平占比%': round(bal / len(days) * 100, 2) if len(days) else 0.0,
            '单侧无数据天数': int((ra.isna() | rb.isna()).sum()),
            '口径': scope,
            '差额最大日': worst.to_dict()}


def explore_sign(dates_a, signed_a, dates_b, amounts_b, dirs_b, tol=0.01):
    """B 表金额无符号、方向编码未知时，枚举方向取值→±1 的全部指派，
    用日净额对平天数选优。"""
    ua = sorted(set(dirs_b.astype(str)))
    if len(ua) > 3:
        raise ValueError(f'方向取值过多: {ua}')
    rows = []
    for signs in itertools.product([1, -1], repeat=len(ua)):
        conv = dict(zip(ua, signs))
        sb = amounts_b * dirs_b.astype(str).map(conv)
        r = daily_net_recon(dates_a, signed_a, dates_b, sb, tol)
        rows.append({'符号约定': str(conv), '对平天数': r['对平天数'],
                     '总天数': r['总天数'], '对平占比%': r['对平占比%']})
    return pd.DataFrame(rows).sort_values('对平天数', ascending=False).reset_index(drop=True)


# ---------------- 拆分/聚合匹配（局限二） ----------------

def split_match(keys_a, keys_b, max_parts=3, bucket_limit=400):
    """先精确匹配扣减；残余 A 笔试图用同前缀同日 ≤max_parts 笔 B 之和解释。
    keys = [(账号, 日期, 金额)]。返回 dict(精确匹配数, 未匹配数, 拆分补匹配数)"""
    remain = Counter(keys_b)
    unmatched = []
    exact = 0
    for k in keys_a:
        if remain.get(k, 0) > 0:
            remain[k] -= 1
            exact += 1
        else:
            unmatched.append(k)
    buckets = defaultdict(Counter)
    for (b, d, a), c in remain.items():
        buckets[(b, d)][a] += c
    hit = 0
    for (acct, d, target) in unmatched:
        bucket = buckets.get((acct, d))
        if not bucket:
            continue
        amts = sorted(a for a, c in bucket.items() for _ in range(c))
        found = None
        lo, hi = 0, len(amts) - 1
        while lo < hi:
            s = round(amts[lo] + amts[hi], 2)
            if abs(s - target) < 0.005:
                found = [amts[lo], amts[hi]]
                break
            elif s < target:
                lo += 1
            else:
                hi -= 1
        if found is None and max_parts >= 3 and len(amts) <= bucket_limit:
            for x in set(amts):
                rem = target - x
                lo, hi = 0, len(amts) - 1
                while lo < hi:
                    s = round(amts[lo] + amts[hi], 2)
                    if abs(s - rem) < 0.005:
                        found = [x, amts[lo], amts[hi]]
                        break
                    elif s < rem:
                        lo += 1
                    else:
                        hi -= 1
                if found:
                    break
        if found:
            tmp = Counter(found)
            if all(bucket.get(a, 0) >= c for a, c in tmp.items()):
                for a, c in tmp.items():
                    bucket[a] -= c
                hit += 1
    return {'精确匹配数': exact, '未匹配数': len(unmatched), '拆分补匹配数': hit}


# ---------------- 交付合规检查 ----------------

RECORD_COLS = ['局限', '已尝试手法', '证据cell', '关键结果', '结论']
VERDICTS = ('推翻', '改写', '已解决', '保留')


def make_record(rows):
    """攻坚记录表：rows 为 5 元组列表，列 = RECORD_COLS"""
    return pd.DataFrame([dict(zip(RECORD_COLS, r)) for r in rows])


def check_record(record_df):
    errs = []
    if list(record_df.columns) != RECORD_COLS:
        errs.append(f'记录表列必须为 {RECORD_COLS}')
    for i, row in record_df.iterrows():
        for c in RECORD_COLS:
            v = str(row[c]).strip()
            if not v or v.lower() in ('nan', 'none'):
                errs.append(f'第{i}行[{c}]为空')
        if str(row['结论']) not in VERDICTS:
            errs.append(f'第{i}行结论必须为 {VERDICTS} 之一')
        if str(row['结论']) == '保留' and not re.search(r'\d', str(row['关键结果'])):
            errs.append(f'第{i}行结论为"保留"但关键结果无量化失败证据')
    return errs


_NUM_PAT = re.compile(r'-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|-?\d+(?:\.\d+)?')


def _tokens(text):
    out = []
    for t in _NUM_PAT.findall(text):
        p = t.replace(',', '').lstrip('-')
        if p.startswith('0') and '.' not in p:
            continue
        out.append(p)
    return out


def check_numbers(concl_text, log_lines):
    """结论数字溯源：concl_text 中每个数字 token 必须在 log_lines（真实执行输出）中独立出现"""
    log_txt = '\n'.join(str(x) for x in log_lines)
    log_tokens = set(_tokens(log_txt))
    bad = sorted(set(_tokens(concl_text)) - log_tokens, key=lambda x: (len(x), x))
    return bad


def compliance_check(concl_text, log_lines, record_df, nb=None, journal_path=None,
                     strict_nb=True):
    """交付前合规自查：数字溯源 + 攻坚记录表完整性 + （给了 nb 就）notebook 级凭据核验。
    不合格直接 assert 失败。

    **nb / journal_path（2026-09-10 加，正式交付必须传）**：多跑两道 notebook 级检查
      · check_numbers_nb —— markdown 里的数字必须能追溯到**之前**一个**带内核凭据**的
        code cell 输出。这堵住"用 bash 算完只写进 markdown、不写 code cell"这条
        check_numbers 看不见的绕过路径（check_numbers 的 log_lines 由调用方自己喂，
        喂什么仍然是自律；check_numbers_nb 直接吃 notebook，无法选择喂什么）。
      · guard_verify —— 源码匹配 / 跑了却没留下 / 凭据 / 哈希链四类检查，硬问题必须 0 条。

    所有诊断**先全部算完打印、再统一 assert** —— 一次看到全部问题，不用逐轮试错
    （2026-09-10 第 2 段首次 compliance_check 报 34 个未溯源数字，逐轮修花了十几轮）。
    strict_nb=False 只打印不拦截（中途自检用；**正式交付不要用**）。"""
    bad = check_numbers(concl_text, log_lines)
    errs = check_record(record_df)
    print('攻坚记录表:')
    print(record_df.to_markdown(index=False, disable_numparse=True))
    print('结论数字溯源:', '全部命中 ✓' if not bad else f'未溯源: {bad}')
    print('记录表完整性:', '通过 ✓' if not errs else errs)

    nb_bad, hard_n = None, None
    if nb is not None:
        print('')
        print('-- notebook 级核验（凭据 + 顺序 + 哈希链）--')
        nb_bad = check_numbers_nb(nb, journal_path=journal_path)
        rep = guard_verify(nb, journal_path=journal_path)
        _HARD = '存疑|跑了却没留下|缺内核凭据|凭据无效|哈希链|无法进行'
        hard = rep[rep['说明'].str.contains(_HARD)] if len(rep) else rep
        hard_n = len(hard)
        if not strict_nb:
            print(f'（strict_nb=False：只报告不拦截 —— 无合格来源 {len(nb_bad)} 个 / '
                  f'守护硬问题 {hard_n} 条）')
            nb_bad, hard_n = None, None

    assert not bad, f'存在无源数字: {bad}'
    assert not errs, f'记录表不合规: {errs}'
    # **先报根因、再报症状**：格子缺凭据是根因，"markdown 数字无合格来源"是它的下游症状。
    # 顺序反了的话报错会指向症状，让人去查数字而不是去查"这格为什么没凭据"。
    # （2026-09-10 写测试时实测到这个坑：两个 assert 都会拦，但只有根因那条能指导修复。）
    if hard_n is not None:
        assert hard_n == 0, (f'守护核对存在 {hard_n} 条硬问题'
                             '（缺凭据 / 凭据无效 / 哈希链断 / 输出存疑）—— 这是**根因**，'
                             '先修它，数字溯源的症状多半随之消失')
    if nb_bad is not None:
        assert len(nb_bad) == 0, (
            f'notebook 里有 {len(nb_bad)} 个 markdown 数字无合格来源'
            f'（无源 {int((nb_bad["判定"] == "无源").sum())} / '
            f'源缺凭据 {int((nb_bad["判定"] == "源缺凭据").sum())}）：\n'
            + nb_bad.head(20).to_string(index=False))
    print('合规自查通过 ✓' + ('（含 notebook 级凭据核验）' if nb is not None else ''))


# ---------------- 多表审计：单表画像与疑点扫描 ----------------

def _is_signed_col(df, col):
    """金额列是否带符号记账：存在方向/借贷类伴生列（取值≤3种）且负值占比≥10%
    时视为带符号列，其负值是方向表达而非异常。"""
    neg_mean = (pd.to_numeric(df[col], errors='coerce') < 0).mean()
    if neg_mean < 0.1:
        return False
    for c in detect(df, 'direction'):
        if c != col and df[c].nunique() <= 3:
            return True
    return False


def audit_profile(df, name):
    """单表审计画像（多表任务第一步：先看每个表的情况）。
    返回 dict：行数、列数、全重复行数、日期列(名→min~max)、金额列(名→描述)、
    高缺失列(>10%)、低基数文本列(唯一值≤12，取值分布) —— 供后续审计判断。"""
    info = {'表': name, '行数': len(df), '列数': df.shape[1],
            '全重复行数': int(df.duplicated().sum())}
    info['日期列'] = {}
    for c in detect(df, 'date'):
        d = parse_dates(df[c])
        ds = d.dropna()
        if len(ds):
            info['日期列'][c] = f'{ds.min()} ~ {ds.max()}（缺失 {int(d.isna().sum())}）'
    info['金额列'] = {}
    for c in detect(df, 'amount'):
        s = pd.to_numeric(df[c], errors='coerce')
        if s.notna().sum() > len(df) * 0.5:
            d = s.describe()[['count', 'min', '50%', 'max']].round(2).to_dict()
            d['带符号记账'] = _is_signed_col(df, c)
            if (s < 0).any():
                # 带符号列的 50% 分位数落在符号边界上、无业务含义。
                # 2026-09-10 历史任务实测：报 0.01，实际 abs 中位数数万级 —— 险被误判为重大异常。
                a = s.abs()
                d['abs中位数'] = round(float(a.median()), 2)
                d['abs_P95'] = round(float(a.quantile(0.95)), 2)
                d['负值占比%'] = round(float((s < 0).mean() * 100), 4)
                d['读数提示'] = '本列含负值：50% 分位数落在符号边界、不可直读，请看 abs中位数/abs_P95'
            info['金额列'][c] = d
    info['高缺失列'] = {c: f'{df[c].isna().mean() * 100:.1f}%'
                        for c in df.columns if df[c].isna().mean() > 0.1}
    info['低基数文本列'] = {}
    for c in df.columns:
        if _is_text(df[c]) and df[c].nunique() <= 12:
            info['低基数文本列'][c] = dict(df[c].astype(str).value_counts(dropna=False).head(8))
    return info


def scan_anomalies(df, name, key_cols=None):
    """单表疑点扫描：规则化初筛，每条疑点带量化证据（供下钻，不是结论）。
    规则：整数金额占比、负金额、同键重复笔、日期缺口、单日聚集、月末聚集。
    返回 DataFrame(疑点, 度量, 证据)；无任何发现时返回空表。

    key_cols：显式指定"同键重复笔"的键列。**宽表（几十列）必须显式传** —— 自动 detect
    在宽表上会误识（2026-09-10 历史任务 81 列实测：把「贷方控制范围」当 direction、
    「金税发票号码」当 account），导致重复笔数字失真。不传时自动剔除缺失>50%的列并去重。"""
    rows = []
    n = len(df)
    dup_full = int(df.duplicated().sum())
    if dup_full > 0:
        rows.append({'疑点': f'[{name}] 整行完全重复', '度量': dup_full,
                     '证据': f'{dup_full} 行与前面某行全部字段相同，需核实重复导入/重复记账'})
    date_cols = [c for c in detect(df, 'date') if parse_dates(df[c]).notna().mean() > 0.5]
    amt_cols = [c for c in detect(df, 'amount')
                if pd.to_numeric(df[c], errors='coerce').notna().mean() > 0.5]
    if key_cols is None:
        key_cols = detect(df, 'account') + detect(df, 'direction')
    key_cols = [c for c in dict.fromkeys(key_cols)
                if c in df.columns and df[c].notna().mean() > 0.5]
    for c in amt_cols:
        s = pd.to_numeric(df[c], errors='coerce').dropna()
        if len(s) == 0:
            continue
        int_ratio = (s.abs() % 1 == 0).mean()
        if int_ratio > 0.6:
            rows.append({'疑点': f'[{name}.{c}] 整数金额占比高',
                         '度量': round(int_ratio * 100, 2),
                         '证据': f'{int_ratio * 100:.2f}% 金额为整数，需核实是否汇总记账/人为凑整'})
        neg = int((s < 0).sum())
        if neg > 0 and not _is_signed_col(df, c):
            rows.append({'疑点': f'[{name}.{c}] 存在负金额', '度量': neg,
                         '证据': f'{neg} 笔负金额（占 {neg / len(s) * 100:.2f}%），需核实冲销逻辑'})
    if date_cols and amt_cols:
        d0, a0 = date_cols[0], amt_cols[0]
        dd = parse_dates(df[d0])
        if key_cols:
            dup = df.duplicated(subset=key_cols + [d0, a0], keep=False)
            if dup.sum() > 0:
                rows.append({'疑点': f'[{name}] 同键同日同金额重复笔',
                             '度量': int(dup.sum()),
                             '证据': f'键={key_cols}+{d0}+{a0} 重复 {int(dup.sum())} 笔，需核实重复记账'})
        ds = dd.dropna()
        if len(ds):
            full = pd.date_range(ds.min(), ds.max()).date
            missing = sorted(set(full) - set(ds))
            wd_missing = [x for x in missing if x.weekday() < 5]
            if wd_missing:
                rows.append({'疑点': f'[{name}.{d0}] 日期缺口',
                             '度量': len(wd_missing),
                             '证据': f'{ds.min()}~{ds.max()} 缺 {len(missing)} 天（其中工作日 {len(wd_missing)} 天），示例: {wd_missing[:5]}'})
        per_day = dd.value_counts()
        if len(per_day) and per_day.max() >= 1000 and per_day.max() / n > 0.2:
            top_day = per_day.index[0]
            rows.append({'疑点': f'[{name}.{d0}] 单日笔数高度聚集',
                         '度量': int(per_day.max()),
                         '证据': f'{top_day} 单日 {int(per_day.max())} 笔（占 {per_day.max() / n * 100:.2f}%），需核实批量/汇总记账'})
        if len(ds):
            month_end = int(pd.Series(ds).map(lambda x: x.day >= 28).sum())
            if month_end / len(ds) > 0.25:
                rows.append({'疑点': f'[{name}.{d0}] 月末(28-31日)聚集',
                             '度量': month_end,
                             '证据': f'{month_end} 笔落在每月28-31日（占 {month_end / len(ds) * 100:.2f}%），需核实期末集中记账'})
    return pd.DataFrame(rows, columns=['疑点', '度量', '证据'])


# ---------------- 多表审计：自动关系发现 ----------------

_LINK_MAX = 300000


def _is_text(s):
    """文本列判定（兼容 pandas 2 的 object dtype 与 pandas 3 的 str dtype）"""
    return s.dtype == object or pd.api.types.is_string_dtype(s)


def _id_candidates(df, max_card=5000):
    """启发式识别"编码/账号/标识"类列：名称含 account 关键词或低基数文本列。
    排除日期/金额/方向类列（它们的对齐由窗口匹配/符号探索专门处理，
    不参与实体关联发现，避免日期交集淹没真正的键关联）。"""
    excl = set(detect(df, 'date')) | set(detect(df, 'amount')) | set(detect(df, 'direction'))
    cands = [c for c in detect(df, 'account') if c not in excl]
    for c in df.columns:
        if c in excl:
            continue
        if c not in cands and _is_text(df[c]) and 2 <= df[c].nunique() <= max_card:
            cands.append(c)
    return cands


def discover_links(tables, min_overlap=2, top=20):
    """多表关系发现：对所有表对的候选标识列两两计算取值交集（自动套用 align_ids 的
    规范化策略），交集 ≥ min_overlap 即输出为候选关联。禁止凭列名拍脑袋断言
    "两表无关联"——必须用本函数输出证据。
    tables = {表名: DataFrame}；返回 DataFrame(表A,列A,表B,列B,交集数,A唯一值,B唯一值,
    交集占比%,A策略,B策略) 按交集数降序。"""
    sig = {}
    for n, df in tables.items():
        for c in _id_candidates(df):
            s = df[c].head(_LINK_MAX)
            if len(s) < min_overlap:
                continue
            sig[(n, c)] = set(s.astype(str))
    rows = []
    names = list(tables)
    for ia in range(len(names)):
        for ib in range(ia + 1, len(names)):
            na, nb = names[ia], names[ib]
            for (n1, c1), v1 in sig.items():
                if n1 != na:
                    continue
                for (n2, c2), v2 in sig.items():
                    if n2 != nb:
                        continue
                    # 始终用 align_ids 选最优规范化策略（含"原样"），不因原样交集达标而漏掉更优策略
                    al = align_ids(tables[na][c1].head(_LINK_MAX),
                                   tables[nb][c2].head(_LINK_MAX))
                    if al['交集数'] < min_overlap:
                        continue
                    rows.append({'表A': n1, '列A': c1, '表B': n2, '列B': c2,
                                 '交集数': al['交集数'], 'A唯一值': len(v1), 'B唯一值': len(v2),
                                 '交集占比%': round(al['交集数'] / min(len(v1), len(v2)) * 100, 2),
                                 'A策略': al['A策略'], 'B策略': al['B策略']})
    out = pd.DataFrame(rows)
    if len(out):
        out = out.sort_values('交集数', ascending=False).reset_index(drop=True).head(top)
    return out
# =====================================================================
# 探索审计模式扩展（2026-08 升级）
# 与上方核对攻坚部分一致的设计原则：数据集无关、内部断言、明确报错；
# 所有匹配/检出类函数强制双实现全量交叉验证（禁止抽样替代）。
# =====================================================================

# ---------------- 会话状态（账本 / 覆盖 / attention 历史 / 轮次） ----------------

_STATE = {
    'tables': {},          # 表名 -> DataFrame（已登记的"必须覆盖"的表）
    'seen': defaultdict(set),   # 表名/视图名 -> 已观察列集合
    'attn': defaultdict(list),  # 视图名 -> [{'sigs':set, 'new':int}]（逐次运行记录）
    'ledger': [],          # 疑点账本（dict 列表）
    'rounds': [],          # 每轮 {'轮':k, '新增疑点数':x, '账本剩余追查中':y}
    'qseq': 0,
    'guard': None,
}

def reset_state():
    """开始一次新审计前调用，清空账本/覆盖/轮次等会话状态。"""
    guard_stop()
    _STATE['tables'] = {}
    _STATE['seen'] = defaultdict(set)
    _STATE['attn'] = defaultdict(list)
    _STATE['ledger'] = []
    _STATE['rounds'] = []
    _STATE['qseq'] = 0
    _STATE['guard'] = None

def register_table(name, df):
    """登记一张"必须被完整观察"的表（探索模式开始时每张数据表登记一次）。"""
    _STATE['tables'][name] = df
    _STATE['seen'][name]  # 触发 key 建立

def register_view(name, columns):
    """登记对某视图/表观察过的列（观察=画像或分析动作实际触达）。"""
    _STATE['seen'][name].update(columns)

# ---------------- 列角色识别（deep_look / attention 共用） ----------------

_NAME_KW = ('名称', '户名', '姓名', '单位', '供应商', '客户', '员工', '对方',
            '对手', '企业', '公司', 'name', '付款方', '收款方', '付方', '收方',
            '往来', '交易方', '负责人', '经办人', '收款人', '付款人')
_ID_KW = ('账号', '账户', '科目', '编号', '代码', '卡号', '凭证号', '户号',
          'id', 'no', '编号')
_AMT_KW_EXTRA = ('余额', '单价', '费用', '佣金', '收入', '支出', '本金', '利息',
                 '税费', '工资', '报销')

def _col_roles(df):
    """识别每列角色：标识/名称/金额/日期/方向/类别/数值/文本。
    依据：名称关键词 + 取值分布证据（不只靠列名）。返回 {列: (角色, 判据)}"""
    roles = {}
    n = max(len(df), 1)
    dir_like = {'借', '贷', '收', '支', 's', 'h', '收方', '付方', '收入', '支出'}
    for c in df.columns:
        cname = str(c).lower()
        s = df[c]
        nun = int(s.nunique())
        ratio = nun / n
        is_txt = _is_text(s)
        # 方向
        if any(k in cname for k in KW['direction']) or (
                is_txt and nun <= 4 and
                len({str(v).strip().lower() for v in s.dropna().unique()} & dir_like) >= 1
                and nun >= 1):
            roles[c] = ('方向', '名称/取值提示借贷收支方向')
            continue
        # 日期
        if any(k in cname for k in KW['date']) or (
                parse_dates(s).notna().mean() > 0.5 and not pd.api.types.is_numeric_dtype(s)):
            roles[c] = ('日期', '可解析为日期占比>50%')
            continue
        # 金额
        if (any(k in cname for k in KW['amount']) or any(k in cname for k in _AMT_KW_EXTRA)) \
                and pd.to_numeric(s, errors='coerce').notna().mean() > 0.5:
            roles[c] = ('金额', '名称提示货币且数值化率>50%')
            continue
        # 标识
        if any(k in cname for k in _ID_KW) or (is_txt and nun >= 50 and ratio > 0.9):
            roles[c] = ('标识', '名称提示编号/账号' if any(k in cname for k in _ID_KW)
                        else f'文本高基数(唯一占比{ratio:.0%})')
            continue
        # 名称（主体）
        if is_txt and any(k in cname for k in _NAME_KW):
            roles[c] = ('名称', '名称提示主体（人/机构）')
            continue
        # 数值（非金额）
        if pd.api.types.is_numeric_dtype(s) or pd.to_numeric(s, errors='coerce').notna().mean() > 0.9:
            roles[c] = ('数值', '数值型但无金额名称提示')
            continue
        # 类别
        if is_txt and 1 < nun <= max(20, 0.05 * n):
            roles[c] = ('类别', f'低基数(唯一值{nun}个)')
            continue
        roles[c] = ('文本', '自由文本' if is_txt else '未识别类型')
    return roles

# ---------------- 深看画像（会说话，不是 metadata 摘要） ----------------

def deep_look(df, name):
    """深看画像：逐列给出角色 + 真实取值样本/分布形状/头部取值 + 结构提示
    （有双向主体→可建网络、有日期→可看时序、多表→提示 discover_links）。
    自打印 markdown，返回结构提示列表。"""
    register_table(name, df)
    register_view(name, list(df.columns))
    roles = _col_roles(df)
    rows = []
    for c in df.columns:
        role, why = roles[c]
        s = df[c]
        miss = s.isna().mean() * 100
        vc = s.astype(str).value_counts()
        head_vals = '；'.join(f'{k}×{v}' for k, v in vc.head(3).items())
        sample = '，'.join(str(x)[:18] for x in
                         s.dropna().iloc[:3].tolist()) or '（全缺失）'
        note = ''
        if role in ('金额', '数值'):
            x = pd.to_numeric(s, errors='coerce').dropna()
            if len(x):
                q = x.quantile([0, .5, 1]).round(2)
                skew = float(x.skew()) if len(x) > 2 else 0.0
                shape = '右偏（长尾大额）' if skew > 1 else ('左偏' if skew < -1 else '近似对称')
                note = f'min{q[0]:,}／中位{q[.5]:,}／max{q[1]:,}，{shape}'
        elif role == '日期':
            d = parse_dates(s).dropna()
            if len(d):
                note = f'{d.min()} ~ {d.max()}，共{d.nunique()}个不同日期'
        elif role in ('类别', '方向'):
            note = f'{int(s.nunique())} 种取值'
        elif role == '标识':
            note = f'{int(s.nunique())} 个唯一值（占比{int(s.nunique())/max(len(s),1):.0%}）'
        rows.append({'列': c, '角色': role, '非空率%': round(100 - miss, 1),
                     '唯一值': int(s.nunique()), '取值样本': sample[:80],
                     '分布/头部取值': (note + '｜' + head_vals)[:110]})
    prof = pd.DataFrame(rows)
    hints = []
    role_of = {c: r[0] for c, r in roles.items()}
    names = [c for c in df.columns if role_of[c] == '名称']
    amts = [c for c in df.columns if role_of[c] == '金额']
    dates = [c for c in df.columns if role_of[c] == '日期']
    dirs = [c for c in df.columns if role_of[c] == '方向']
    if len(names) >= 2 and amts:
        hints.append(f'存在 {len(names)} 个主体列（{names}）+ 金额列（{amts}），'
                     f'可用 rt.entity_network() 建主体流量网络')
    if dates:
        hints.append(f'存在日期列（{dates}），可看时序特征：缺口/聚集/月末冲量')
    if names and amts and dirs:
        hints.append(f'主体+金额+方向齐全，可用 rt.roundtrip_detect() 做跨表/表内回流闭环检测')
    if amts:
        hints.append(f'金额列（{amts}）候选检查：rt.benford()（先过适用性门槛）、整数/尾数聚集、极端值')
    hints.append('若存在多张表，先逐表 rt.deep_look()，再 rt.discover_links() 找表间关系——禁止凭列名断言无关')
    print(f'===== 深看画像：{name}（{len(df)} 行 × {df.shape[1]} 列） =====')
    print(prof.to_markdown(index=False, disable_numparse=True))
    print('----- 结构提示 -----')
    for h in hints:
        print('· ' + h)
    return hints

# ---------------- 关注点清单（attention：程序化提取"惹眼项"） ----------------

_ATT_COLS = ['编号', '位置', '类型', '严重度', '度量', '证据']

def attention(df, name, top_k=30):
    """对任意 DataFrame 程序化提取惹眼项：极端值、稀有取值、整数金额/尾数聚集、
    完全重复、同键同额重复、关键列缺失、两列吻合度过高、日期缺口/聚集、负值方向异常。
    检测器按列角色过滤（Benford/IQR 不上标识列与类别列）；同类合并去重；按严重度
    排序返回 Top-K。观察 cell 必须对输出清单逐条表态（跟进/忽略+理由）。"""
    register_view(name, list(df.columns))
    roles = _col_roles(df)
    role_of = {c: r[0] for c, r in roles.items()}
    n = len(df)
    items = []

    def add(pos, typ, sev, met, ev):
        items.append({'位置': pos, '类型': typ, '严重度': sev, '度量': met, '证据': ev})

    if n == 0:
        return pd.DataFrame(columns=_ATT_COLS)

    # 完全重复
    dup_full = int(df.duplicated().sum())
    if dup_full > 0:
        add(name, '整行完全重复', 4, dup_full,
            f'{dup_full} 行与前行完全相同，疑似重复录入/重复记账')

    ids = [c for c in df.columns if role_of[c] == '标识']
    amts = [c for c in df.columns if role_of[c] == '金额']
    nums = [c for c in df.columns if role_of[c] in ('金额', '数值')]
    cats = [c for c in df.columns if role_of[c] == '类别']
    dts = [c for c in df.columns if role_of[c] == '日期']

    # 同键同额重复（主体[+日期]+金额 取键——贴近重复记账/重复支付的真实形态）
    # 主体键优先名称列（人/机构），凭证号类唯一编号放最后（唯一编号取不出重复）；
    # 连名称列都没有时用低基数类别列兜底
    ents = ([c for c in df.columns if role_of[c] == '名称']
            + [c for c in df.columns if role_of[c] == '类别'] + ids)
    if ents and amts:
        sub = ents[:1] + dts[:1] + amts[:1]
        dup = df.duplicated(subset=sub, keep=False)
        cnt = int(dup.sum())
        if cnt > 0:
            add(f'{name}[{"+".join(sub)}]', '同键同额重复', 5, cnt,
                f'同一主体相同金额重复出现 {cnt} 笔，疑似重复支付/重复记账')

    # 金额列：整数/尾数聚集（合并为一条）＋极端值＋负值
    for c in amts:
        s = pd.to_numeric(df[c], errors='coerce').dropna()
        if len(s) < 30:
            continue
        int_ratio = float((s.abs() % 1 == 0).mean())
        # 尾数检查仅对到元级以上的金额有意义（比分比/单价类小数值必然“尾数为0”）
        tail05 = float(((s.abs().round()) % 10).isin([0, 5]).mean()) \
            if float(s.abs().median()) >= 10 else 0.0
        if int_ratio > 0.6 or tail05 > 0.6:
            add(f'{name}.{c}', '整数/尾数0或5金额聚集', 4,
                round(max(int_ratio, tail05) * 100, 1),
                f'整数占比 {int_ratio*100:.1f}%，个位为0或5占比 {tail05*100:.1f}%（均匀分布理论40%），'
                '疑似凑整/虚报，需抽凭核实')
        q1, q3 = s.quantile(0.25), s.quantile(0.75)
        iqr = q3 - q1
        if iqr > 0:
            ext = s[(s < q1 - 1.5 * iqr) | (s > q3 + 1.5 * iqr)]
            if len(ext) > 0:
                top3 = ext.abs().sort_values(ascending=False).head(3).round(2).tolist()
                add(f'{name}.{c}', '极端值', 3, len(ext),
                    f'IQR 离群 {len(ext)} 笔（占{len(ext)/len(s)*100:.1f}%），最大示例: {top3}')
        elif s.nunique() > 1:
            # IQR=0（众数高度集中）但存在偏离众数的少数行——"篡改了少数行"的典型形态
            mode_v = s.mode().iloc[0]
            dev = s[s != mode_v]
            if 0 < len(dev) <= max(20, int(0.05 * len(s))):
                add(f'{name}.{c}', '极端值', 4, len(dev),
                    f'该列高度集中于众数 {mode_v}，但有 {len(dev)} 行偏离'
                    f'（占{len(dev)/len(s)*100:.1f}%），偏离值示例: '
                    f'{sorted(dev.unique())[:5]}，疑似少数行被篡改')
        neg = int((s < 0).sum())
        if neg > 0 and not _is_signed_col(df, c):
            add(f'{name}.{c}', '负值方向异常', 3, neg,
                f'{neg} 笔负金额（占{neg/len(s)*100:.1f}%），无方向列共存，疑似红冲/异常')

    # 稀有取值（类别列）
    for c in cats:
        vc = df[c].astype(str).value_counts()
        rare = vc[vc / n < 0.01]
        if len(rare) > 0:
            ex = '；'.join(f'{k}×{v}' for k, v in rare.head(5).items())
            add(f'{name}.{c}', '稀有取值', 2, len(rare),
                f'{len(rare)} 种取值占比<1%，示例: {ex}，可能是录入错误或特殊业务')

    # 两列吻合度过高（镜像列）
    num_pairs = list(itertools.combinations(nums, 2))
    for a, b in num_pairs[:10]:
        x = pd.to_numeric(df[a], errors='coerce')
        y = pd.to_numeric(df[b], errors='coerce')
        ok = x.notna() & y.notna()
        if ok.sum() >= 30 and x[ok].nunique() > 1 and y[ok].nunique() > 1:
            r = float(np.corrcoef(x[ok], y[ok])[0, 1])
            if abs(r) > 0.98:
                add(f'{name}[{a}×{b}]', '两列数值吻合度过高', 5, round(r, 4),
                    f'Pearson r={r:.4f}，疑似同数两记/冗余镜像，需核实两列业务含义')
    txt_cols = [c for c in df.columns if role_of[c] in ('名称', '类别', '文本')]
    for a, b in list(itertools.combinations(txt_cols, 2))[:10]:
        idn = (df[a].astype(str) == df[b].astype(str)).mean()
        if idn >= 0.9 and df[a].nunique() > 1:
            add(f'{name}[{a}×{b}]', '两列文本高度一致', 4, round(idn * 100, 1),
                f'{idn*100:.1f}% 行两列取值相同，疑似复制粘贴造数/冗余')

    # 关键列缺失
    for c in df.columns:
        if role_of[c] in ('标识', '金额', '日期'):
            miss = int(df[c].isna().sum())
            if miss > 0:
                add(f'{name}.{c}', '关键列缺失', 2, miss,
                    f'缺失 {miss} 行（占{miss/n*100:.1f}%），需核实漏记/数据导出问题')

    # 日期：缺口 / 单日聚集 / 月末聚集
    for c in dts:
        d = parse_dates(df[c]).dropna()
        if len(d) < 10:
            continue
        full = pd.date_range(d.min(), d.max()).date
        missing = sorted(set(full) - set(d))
        wd_missing = [x for x in missing if x.weekday() < 5]
        if wd_missing:
            add(f'{name}.{c}', '工作日日期缺口', 2, len(wd_missing),
                f'{d.min()}~{d.max()} 缺工作日 {len(wd_missing)} 天，示例: {wd_missing[:5]}')
        per_day = d.value_counts()
        if len(per_day) and per_day.max() >= 1000 and per_day.max() / n > 0.2:
            add(f'{name}.{c}', '单日笔数高度聚集', 3, int(per_day.max()),
                f'{per_day.index[0]} 单日 {int(per_day.max())} 笔（占{per_day.max()/n*100:.1f}%）')
        me = int(d.map(lambda x: x.day >= 28).sum())
        if me / len(d) > 0.25:
            add(f'{name}.{c}', '月末(28-31日)聚集', 3, me,
                f'{me} 笔落在月末（占{me/len(d)*100:.1f}%），疑似期末集中记账/冲量')

    out = pd.DataFrame(items, columns=['位置', '类型', '严重度', '度量', '证据'])
    if len(out):
        out = out.sort_values(['严重度', '度量'], ascending=False).head(top_k)
        out = out.reset_index(drop=True)
        out.insert(0, '编号', [f'A{ i+1 }' for i in range(len(out))])
    else:
        out = pd.DataFrame(columns=_ATT_COLS)
    # 收敛④：记录本次运行与新增量
    sigs = set(zip(out['位置'], out['类型'])) if len(out) else set()
    prev = set().union(*[r['sigs'] for r in _STATE['attn'][name]]) if _STATE['attn'][name] else set()
    _STATE['attn'][name].append({'sigs': sigs, 'new': len(sigs - prev)})
    return out

# ---------------- 主体流量网络 ----------------

def entity_network(df, src_col, dst_col, amt_col, top=10):
    """主体网络：聚合 src→dst 流量。输出 Top 边、净流出/净流入 Top 主体、
    双向大额对手方（同一主体既有大额流入又有大额流出——回流的直接显形器）。"""
    for c in (src_col, dst_col, amt_col):
        if c not in df.columns:
            raise KeyError(f'列不存在: {c}')
    amt = pd.to_numeric(df[amt_col], errors='coerce')
    ok = amt.notna() & df[src_col].notna() & df[dst_col].notna()
    if ok.sum() == 0:
        raise ValueError('src/dst/amt 三列无共同有效行，先画像确认字段')
    g = df.loc[ok].assign(_amt=amt[ok])
    edges = g.groupby([src_col, dst_col])['_amt'].agg(['sum', 'count'])
    edges = edges.sort_values('sum', ascending=False)
    out_flow = g.groupby(src_col)['_amt'].sum().rename('流出合计')
    in_flow = g.groupby(dst_col)['_amt'].sum().rename('流入合计')
    bal = pd.concat([out_flow, in_flow], axis=1).fillna(0)
    bal['净流入'] = bal['流入合计'] - bal['流出合计']
    both = bal[(bal['流出合计'] > 0) & (bal['流入合计'] > 0)].copy()
    both['双向较小侧'] = both[['流出合计', '流入合计']].min(axis=1)
    thr = both['双向较小侧'].quantile(0.75) if len(both) else 0
    hot = both[both['双向较小侧'] >= thr] if len(both) else both
    print(f'===== 主体网络（{int(ok.sum())} 条边，{len(bal)} 个主体） =====')
    print('-- Top边（按金额） --')
    print(edges.head(top).reset_index().rename(columns={'sum': '金额合计', 'count': '笔数'})
          .to_markdown(index=False, floatfmt=',.2f'))
    print('-- 净流出 Top --')
    print(bal.sort_values('净流入').head(top).reset_index()
          .rename(columns={'index': '主体'}).to_markdown(index=False, floatfmt=',.2f'))
    print('-- 净流入 Top --')
    print(bal.sort_values('净流入', ascending=False).head(top).reset_index()
          .to_markdown(index=False, floatfmt=',.2f'))
    print(f'-- 双向大额主体（两侧均≥第75分位 {thr:,.2f}，回流的直接显形器） --')
    print(hot.sort_values('双向较小侧', ascending=False).head(top).reset_index()
          .to_markdown(index=False, floatfmt=',.2f'))
    return {'Top边': edges.head(top).reset_index(),
            '净流出Top': bal.sort_values('净流入').head(top),
            '净流入Top': bal.sort_values('净流入', ascending=False).head(top),
            '双向大额主体': hot.sort_values('双向较小侧', ascending=False)}

# ---------------- 回流闭环检测（支持跨表；全量双实现，禁止抽样） ----------------

def _rt_pairs_vec(o_dates, o_amts, o_parties, i_dates, i_amts, i_parties,
                  win_days, rel_tol, abs_tol, require_diff):
    """实现A（numpy 二分窗口）：对每个流出笔在按金额排序的流入数组中取容差窗口。"""
    order = np.argsort(i_amts, kind='stable')
    sa, sd = i_amts[order], i_dates[order]
    sp = i_parties[order]
    oidx_of_order = np.arange(len(i_amts))[order]
    pairs = []
    for oi in range(len(o_amts)):
        tol = max(abs_tol, rel_tol * o_amts[oi])
        lo = np.searchsorted(sa, o_amts[oi] - tol, side='left')
        hi = np.searchsorted(sa, o_amts[oi] + tol, side='right')
        for k in range(lo, hi):
            dd = int((sd[k] - o_dates[oi]).days)
            if 0 <= dd <= win_days:
                if require_diff and str(sp[k]) == str(o_parties[oi]):
                    continue
                pairs.append((oi, int(oidx_of_order[k])))
    return set(pairs)

def _rt_pairs_scan(o_dates, o_amts, o_parties, i_dates, i_amts, i_parties,
                   win_days, rel_tol, abs_tol, require_diff):
    """实现B（纯 Python 独立路径：桶定界 + 逐个判定）。与实现A无共享代码。"""
    from bisect import bisect_left, bisect_right
    order = sorted(range(len(i_amts)), key=lambda k: i_amts[k])
    sa = [i_amts[k] for k in order]
    pairs = set()
    for oi in range(len(o_amts)):
        tol = abs_tol if abs_tol >= rel_tol * o_amts[oi] else rel_tol * o_amts[oi]
        lo = bisect_left(sa, o_amts[oi] - tol)
        hi = bisect_right(sa, o_amts[oi] + tol)
        for j in range(lo, hi):
            ii = order[j]
            span = (i_dates[ii] - o_dates[oi]).days
            if 0 <= span <= win_days:
                if require_diff and str(i_parties[ii]) == str(o_parties[oi]):
                    continue
                pairs.add((oi, ii))
    return pairs

_RT_COLS = ['流出方', '流出日期', '流出金额', '流入方', '流入日期', '流入金额',
            '间隔天数', '金额差额']

def roundtrip_detect(out_df, date_col, amt_col, party_col,
                     in_df=None, in_date_col=None, in_amt_col=None,
                     in_party_col=None, win_days=7, rel_tol=0.01, abs_tol=0.0,
                     require_diff_party=True, top=50, sig=200, seed=42):
    """回流闭环检测：流出笔 → win_days 天内流入近似金额（容忍 rel_tol/abs_tol）。
    单表用法：调用方先用方向列筛出"流出子集"传入 out_df、in_df 传"流入子集"（可同表派生）；
    跨表用法：in_df 传另一张表及其列名。全量双实现交叉验证（禁止抽样），不一致直接抛异常。
    sig>0 时做巧合基线检验：把流入侧日期随机重排 sig 次（固定 seed），估计"纯巧合能碰出什么
    对数"的分布。输出经验 p 值：p 大 = 候选数不超巧合水平（无系统性回流证据），p<0.05 才
    说明候选显著多于巧合。注意这是对基线的模拟，数据本身始终全量双实现，不抽样。
    返回 候选闭环清单 DataFrame（按金额降序，最多 top 条，attrs 含巧合基线）。"""
    in_df = out_df if in_df is None else in_df
    in_date_col = in_date_col or date_col
    in_amt_col = in_amt_col or amt_col
    in_party_col = in_party_col or party_col
    for c in (date_col, amt_col, party_col):
        if c not in out_df.columns:
            raise KeyError(f'流出表缺列: {c}')
    for c in (in_date_col, in_amt_col, in_party_col):
        if c not in in_df.columns:
            raise KeyError(f'流入表缺列: {c}')
    o_date = pd.to_datetime(out_df[date_col], errors='coerce')
    i_date = pd.to_datetime(in_df[in_date_col], errors='coerce')
    o_amt = pd.to_numeric(out_df[amt_col], errors='coerce')
    i_amt = pd.to_numeric(in_df[in_amt_col], errors='coerce')
    ok_o = o_date.notna() & o_amt.notna() & (o_amt > 0) & out_df[party_col].notna()
    ok_i = i_date.notna() & i_amt.notna() & (i_amt > 0) & in_df[in_party_col].notna()
    if ok_o.sum() == 0 or ok_i.sum() == 0:
        raise ValueError('流出/流入侧无有效行，先画像确认日期金额主体列')
    od = o_date[ok_o].dt.normalize().tolist()
    oa = o_amt[ok_o].astype(float).to_numpy()
    op = out_df[party_col][ok_o].astype(str).to_numpy()
    idd = i_date[ok_i].dt.normalize().tolist()
    ia = i_amt[ok_i].astype(float).to_numpy()
    ip = in_df[in_party_col][ok_i].astype(str).to_numpy()
    od = np.array([d.to_pydatetime() for d in od])
    idd = np.array([d.to_pydatetime() for d in idd])
    p1 = _rt_pairs_vec(od, oa, op, idd, ia, ip, win_days, rel_tol, abs_tol, require_diff_party)
    p2 = _rt_pairs_scan(od, oa, op, idd, ia, ip, win_days, rel_tol, abs_tol, require_diff_party)
    if p1 != p2:
        raise AssertionError(f'回流检测双实现不一致: 向量化{len(p1)} 对 vs 遍历{len(p2)} 对，先查实现 bug')
    of = out_df[ok_o].reset_index(drop=True)
    inf = in_df[ok_i].reset_index(drop=True)
    rows = []
    if sig and sig > 0:
        rs = np.random.default_rng(seed)
        base = []
        for _ in range(sig):
            perm = rs.permutation(len(idd))
            base.append(len(_rt_pairs_vec(od, oa, op, idd[perm], ia, ip,
                                          win_days, rel_tol, abs_tol, require_diff_party)))
        base = np.array(base)
        pval = float((1 + (base >= len(p1)).sum()) / (1 + sig))
        print(f'巧合基线（流入侧日期重排{sig}次）: 中位 {np.median(base):.0f} 对, '
              f'P95 {np.percentile(base, 95):.0f} 对；观察 {len(p1)} 对，经验 p={pval:.3f}')
        if pval >= 0.05:
            print('判定: 候选对数不超过巧合水平——不构成系统性回流证据，仅可作个别线索下钻')
        else:
            print('判定: 候选对数显著超过巧合水平（p<0.05）——系统性回流疑点，应逐对下钻')
        baseline = {'观察对数': len(p1), '基线中位': float(np.median(base)),
                    '基线P95': float(np.percentile(base, 95)), '经验p值': pval}
    else:
        baseline = None
    for oi, ii in sorted(p1, key=lambda t: -oa[t[0]]):
        rows.append({'流出方': str(of[party_col].iloc[oi]),
                     '流出日期': od[oi].date(),
                     '流出金额': float(oa[oi]),
                     '流入方': str(inf[in_party_col].iloc[ii]),
                     '流入日期': idd[ii].date(),
                     '流入金额': float(ia[ii]),
                     '间隔天数': int((idd[ii] - od[oi]).days),
                     '金额差额': round(float(ia[ii] - oa[oi]), 2)})
    out = pd.DataFrame(rows, columns=_RT_COLS)
    print(f'回流候选（窗口{win_days}天，容差{rel_tol:.0%}±{abs_tol}，'
          f'双实现一致 {len(p1)} 对）: 流出{int(ok_o.sum())} 笔 × 流入{int(ok_i.sum())} 笔')
    if len(out):
        print(out.head(top).to_markdown(index=False, floatfmt=',.2f'))
    else:
        print('（未发现候选闭环）')
    out = out.head(top).reset_index(drop=True)
    out.attrs['巧合基线'] = baseline
    return out

# ---------------- Benford（内置适用性门槛） ----------------

def benford(s, name='金额'):
    """Benford 首位数字检验。适用性门槛（不过直接拒跑报错）：
    ① 正数取值跨越 ≥2 个数量级；② 样本量 ≥100（100~300 仅给"须声明"警告级输出）。
    返回 dict(检验表, 卡方p值, 偏离最大数字, 下钻指引)。"""
    v = pd.to_numeric(s, errors='coerce').dropna().abs()
    v = v[v > 0]
    if len(v) < 30:
        raise ValueError(f'benford 不适用: 有效样本 {len(v)} < 30')
    mag = float(np.log10(v.max() / v.min()))
    if mag < 2:
        raise ValueError(
            f'benford 不适用: [{name}] 仅跨 {mag:.1f} 个数量级（需≥2）。'
            '此类数据（如集中区间的报销/工资）不适用首位数检验，改用整数/尾数聚集与时序检查')
    warn = '样本量 <300，结论仅作线索不作证据' if len(v) < 300 else None
    fd = np.floor(v / 10 ** np.floor(np.log10(v))).astype(int).clip(1, 9)
    obs = fd.value_counts().reindex(range(1, 10), fill_value=0)
    theo = pd.Series({d: np.log10(1 + 1 / d) for d in range(1, 10)}) * len(v)
    from scipy.stats import chisquare
    p = float(chisquare(obs, theo).pvalue)
    tab = pd.DataFrame({'首位': range(1, 10), '实际占比%': (obs / len(v) * 100).round(2),
                        '理论占比%': (theo / len(v) * 100).round(2),
                        '偏离': (obs / len(v) - theo / len(v)).round(4)})
    worst = tab.iloc[tab['偏离'].abs().argsort()[::-1][:3]]
    drill = v[fd.isin(worst['首位'])].sort_values(ascending=False).head(5).round(2).tolist()
    print(f'===== Benford[{name}] n={len(v)}, 跨量级 {mag:.1f}, 卡方p={p:.4f} =====')
    print(tab.to_markdown(index=False))
    print(f'偏离最大: 首位{worst["首位"].tolist()}；大额示例(下钻起点): {drill}')
    if warn:
        print('注意: ' + warn)
    if p < 0.05:
        print('判定: 显著偏离 Benford 分布（p<0.05）——列为疑点，须下钻凭证明细核实')
    else:
        print('判定: 未显著偏离（不能据此排除异常，只说明本方法无发现）')
    return {'检验表': tab, '卡方p值': p, '偏离最大数字': worst, '下钻指引': drill,
            '警告': warn}

# ---------------- 方法适用性门槛（gate_*：动手前必过） ----------------

def _verdict(method, verdict, basis, declares=None):
    """verdict ∈ 适用 / 适用·须声明 / 不适用"""
    out = {'方法': method, '结论': verdict, '依据': basis, '声明事项': declares or []}
    print(f'===== 适用性门槛: {method} → {verdict} =====')
    for b in basis:
        print('· ' + b)
    for d in out['声明事项']:
        print('（须在 markdown 声明）' + d)
    return out

def gate_zscore(s):
    """z-score 离群法门槛：样本量≥30 且分布大致对称（|偏度|≤1），否则应改用 IQR。"""
    x = pd.to_numeric(s, errors='coerce').dropna()
    basis = [f'n={len(x)}（需≥30）']
    if len(x) < 30:
        return _verdict('z-score', '不适用', basis + ['样本量不足'])
    sk = float(x.skew())
    basis.append(f'偏度={sk:.2f}（|偏度|≤1 才算大致对称）')
    if abs(sk) > 1:
        return _verdict('z-score', '不适用', basis,
                        ['分布偏斜，应改用 IQR 稳健离群法'])
    return _verdict('z-score', '适用', basis)

def gate_iqr(s):
    """IQR 离群法门槛：n≥20；n<50 或不止一个明显"堆"时须声明结论弱。"""
    x = pd.to_numeric(s, errors='coerce').dropna()
    basis = [f'n={len(x)}（需≥20）']
    if len(x) < 20:
        return _verdict('IQR', '不适用', basis + ['样本量不足'])
    dec = _verdict('IQR', '适用', basis) if len(x) >= 50 else \
        _verdict('IQR', '适用·须声明', basis, ['n<50，结论仅作线索'])
    return dec

def gate_ols(X, y=None):
    """OLS 回归门槛：n≥max(30, 5×特征数)；各特征方差>0；两两|相关系数|<0.9。"""
    Xn = X.select_dtypes(include='number').dropna()
    k = Xn.shape[1]
    n = len(Xn)
    basis = [f'n={n}, k={k}（需 n≥max(30, 5k)={max(30, 5*k)}）']
    if n < max(30, 5 * k):
        return _verdict('OLS回归', '不适用', basis + ['样本量不足'])
    zero = [c for c in Xn.columns if Xn[c].std() == 0]
    if zero:
        return _verdict('OLS回归', '不适用', basis + [f'方差为0的列: {zero}'])
    if k >= 2:
        cor = Xn.corr().abs()
        high = [(a, b, round(cor.loc[a, b], 2))
                for i, a in enumerate(Xn.columns) for b in Xn.columns[i + 1:]
                if cor.loc[a, b] > 0.9]
        if high:
            return _verdict('OLS回归', '适用·须声明', basis +
                            [f'高相关特征对: {high[:3]}，系数方向不可单独解读'])
    basis.append('还需在 markdown 声明：R² 与残差形态，模型不成立则残差不得用于下结论')
    return _verdict('OLS回归', '适用', basis)

def gate_logit(y, X):
    """逻辑回归门槛：每变量事件数(EPV)≥10；少数类占比≥5%；单特征不能 100% 分开两类。"""
    yy = pd.Series(y).dropna()
    pos = int(yy.sum()) if set(yy.unique()) <= {0, 1} else None
    Xn = X.select_dtypes(include='number').dropna()
    k = Xn.shape[1]
    if pos is None:
        return _verdict('逻辑回归', '不适用', ['y 必须是 0/1 二分类'])
    nmin = min(pos, len(yy) - pos)
    basis = [f'少数类样本={nmin}, 特征数 k={k}（EPV 需≥10）']
    if nmin < 10 * max(k, 1):
        return _verdict('逻辑回归', '不适用', basis + ['事件数不足，改为描述性对比'])
    share = nmin / len(yy) * 100
    basis.append(f'少数类占比 {share:.1f}%（需≥5%）')
    if share < 5:
        return _verdict('逻辑回归', '适用·须声明', basis,
                        ['类不平衡，系数与阈值解释受限'])
    for c in Xn.columns:
        ts = Xn[c].unique()
        if len(ts) > 1000:
            ts = np.quantile(Xn[c], np.linspace(0, 1, 200))
        yarr = yy.loc[Xn.index].to_numpy()
        for t in ts:
            pred = (Xn[c] >= t).to_numpy()
            if (pred == yarr).mean() == 1.0 or (pred != yarr).mean() == 1.0:
                return _verdict('逻辑回归', '不适用', basis +
                                [f'特征[{c}]在阈值{t}处完全分开两类（完全分离）'])
    return _verdict('逻辑回归', '适用', basis)

def gate_isoforest(X, contamination=0.02):
    """孤立森林门槛：全部数值特征、方差>0、n≥max(100, 10k)；contamination 必须有依据。"""
    non_num = [c for c in X.columns if not pd.api.types.is_numeric_dtype(X[c])]
    basis = []
    if non_num:
        return _verdict('孤立森林', '不适用',
                        [f'非数值列: {non_num}，先做编码/剔除后再来'])
    Xn = X.dropna()
    k = Xn.shape[1]
    n = len(Xn)
    basis.append(f'n={n}, k={k}（需 n≥max(100, 10k)={max(100, 10*k)}）')
    if n < max(100, 10 * k):
        return _verdict('孤立森林', '不适用', basis + ['样本量不足'])
    return _verdict('孤立森林', '适用·须声明', basis,
                    [f'contamination={contamination} 的依据（行业经验/历史异常率）',
                     '特征已统一量纲（标准化）',
                     'top N 异常必须回查业务字段，给得出业务解释才可升级疑点'])

def gate_lof(X, n_neighbors=20):
    """LOF 门槛：n_neighbors < 样本量；维度 k≤20（距离度量在高维失效）；先标准化。"""
    non_num = [c for c in X.columns if not pd.api.types.is_numeric_dtype(X[c])]
    if non_num:
        return _verdict('LOF', '不适用', [f'非数值列: {non_num}'])
    n, k = X.dropna().shape
    basis = [f'n={n}, k={k}']
    if n_neighbors >= n:
        return _verdict('LOF', '不适用', basis + ['n_neighbors ≥ 样本量'])
    if k > 20:
        return _verdict('LOF', '不适用', basis + [f'维度{k}>20，距离失真，改用孤立森林'])
    return _verdict('LOF', '适用·须声明', basis,
                    ['特征已标准化；n_neighbors < 最小组规模', '结论须说明"相对谁异常"'])

def gate_ts_decompose(s, period):
    """时序分解门槛：等间隔时间序列，且长度 ≥2×周期。"""
    n = len(s)
    basis = [f'序列长度 {n}, 周期 {period}（需≥{2*period}）']
    if n < 2 * period:
        return _verdict('时序分解', '不适用', basis + ['不足两个完整周期'])
    if hasattr(s.index, 'to_series') and pd.api.types.is_datetime64_any_dtype(s.index):
        gaps = s.index.to_series().diff().dropna().unique()
        if len(gaps) > 1:
            return _verdict('时序分解', '不适用', basis + [f'间隔不规整: {list(gaps)[:3]}'])
    return _verdict('时序分解', '适用·须声明', basis,
                    ['声明加法/乘法模型的选择依据；残差异常须回到原始凭证核实'])

def gate_montecarlo(n_iter, seed=None):
    """蒙特卡洛/置换检验门槛：固定随机种子；次数≥10000；参数分布假设须有依据。"""
    basis = [f'迭代次数 n_iter={n_iter}（需≥10000）']
    if seed is None:
        return _verdict('蒙特卡洛/置换检验', '不适用', basis + ['未固定种子，结果不可复现'])
    if n_iter < 10000:
        return _verdict('蒙特卡洛/置换检验', '不适用', basis + ['次数不足，区间不稳'])
    basis.append(f'种子={seed}')
    return _verdict('蒙特卡洛/置换检验', '适用·须声明', basis,
                    ['参数建模为哪个分布、依据是什么，须写入 markdown'])

_GATES = {'benford': None, 'zscore': gate_zscore, 'iqr': gate_iqr, 'ols': gate_ols,
          'logit': gate_logit, 'isoforest': gate_isoforest, 'lof': gate_lof,
          'ts': gate_ts_decompose, 'montecarlo': gate_montecarlo}

def gate(method, *args, **kwargs):
    """统一门槛入口：rt.gate('ols', X) 等。benford 的门槛内置在 rt.benford() 里。
    返回 不适用 的方法不得使用——强行使用并在 markdown 隐瞒门槛结果即违规。"""
    m = method.lower()
    if m == 'benford':
        return benford(*args, **kwargs)
    if m not in _GATES:
        raise KeyError(f'未知方法: {method}，可用: {sorted(_GATES)}')
    return _GATES[m](*args, **kwargs)

# ---------------- 疑点账本 ----------------

VERDICT_Q = ('证实', '证否', '待补材料', '无法再查')

def ledger():
    """查看疑点账本（DataFrame）。疑点由 add_q 开立、close_q 终态。"""
    cols = ['编号', '疑点', '来源观察', '开立cell', '状态', '终态', '证据',
            '复核方法', '复核cell', '所需材料', '获取渠道/责任方', '预期证明', '无法再查理由']
    if not _STATE['ledger']:
        return pd.DataFrame(columns=cols)
    return pd.DataFrame(_STATE['ledger'])[cols]

def add_q(question, source, cell=None):
    """开疑点：来源观察必须写明（哪一次 attention/观察输出引发）。"""
    if not str(question).strip() or not str(source).strip():
        raise ValueError('疑点与来源观察均不能为空')
    _STATE['qseq'] += 1
    qid = f'Q{_STATE["qseq"]}'
    _STATE['ledger'].append({'编号': qid, '疑点': question, '来源观察': source,
                             '开立cell': cell, '状态': '追查中', '终态': '',
                             '证据': '', '复核方法': '', '复核cell': '',
                             '所需材料': '', '获取渠道/责任方': '', '预期证明': '',
                             '无法再查理由': ''})
    print(f'疑点入账 {qid}（追查中）: {question}')
    return qid

def close_q(qid, verdict, evidence='', cell=None, verify_method=None, verify_cell=None,
            need_material=None, material_channel=None, can_prove=None, reason=None):
    """疑点终态（四选一）：
    证实 = 已有证据 + 第二条不同方法路径的独立复核（verify_method/verify_cell 必填）；
    证否 = 附排除依据；待补材料 = 必填三要素（需要什么材料、找谁要、拿到能证明什么）；
    无法再查 = 必填理由。"""
    if verdict not in VERDICT_Q:
        raise ValueError(f'终态必须为 {VERDICT_Q} 之一')
    q = next((x for x in _STATE['ledger'] if x['编号'] == qid), None)
    if q is None:
        raise KeyError(f'账本无此编号: {qid}')
    if q['状态'] == '已关闭':
        raise ValueError(f'{qid} 已关闭（终态: {q["终态"]}），如需重开请 add_q 新疑点')
    if verdict == '证实':
        if not evidence:
            raise ValueError('证实必须附证据（引用具体输出数值）')
        if not verify_method or verify_cell is None:
            raise ValueError('证实必须经第二条不同方法路径独立复核（verify_method/verify_cell 必填）')
    if verdict == '证否' and not evidence:
        raise ValueError('证否必须附排除依据')
    if verdict == '待补材料':
        if not need_material or not material_channel or not can_prove:
            raise ValueError('待补材料必填三要素: 所需材料 / 获取渠道·责任方 / 预期能证实或证否什么')
    if verdict == '无法再查' and not reason:
        raise ValueError('无法再查必须写明理由')
    q.update({'状态': '已关闭', '终态': verdict, '证据': evidence,
              '复核方法': verify_method or '', '复核cell': verify_cell,
              '所需材料': need_material or '', '获取渠道/责任方': material_channel or '',
              '预期证明': can_prove or '', '无法再查理由': reason or ''})
    print(f'疑点 {qid} 终态关闭: {verdict}')

def round_stat():
    """每轮收尾记录：距上一轮新增的疑点数与当前悬空数。供收敛条件③。"""
    prev_total = sum(r['新增疑点数'] for r in _STATE['rounds'])
    new = _STATE['qseq'] - prev_total
    open_n = sum(1 for q in _STATE['ledger'] if q['状态'] == '追查中')
    _STATE['rounds'].append({'轮': len(_STATE['rounds']) + 1,
                             '新增疑点数': new, '账本剩余追查中': open_n})
    print(pd.DataFrame(_STATE['rounds']).to_markdown(index=False))

# ---------------- 收敛校验（四条件 assert，不过不得写总结 cell） ----------------

def coverage_check():
    """收敛四条件（任一不满足即抛 AssertionError，禁止写总结 cell）：
    ① 每张登记表的每列至少被观察一轮（deep_look/attention/register_view 触达）；
    ② 账本无"追查中"悬空项；③ 连续 2 轮新增疑点数为 0（rt.round_stat 记录）；
    ④ 每个跑过 attention 的视图，其最后一次运行无新增类型项。"""
    fails = []
    if not _STATE['tables']:
        fails.append('未登记任何数据表，无法校验覆盖范围（需先 register_table）')
    # ①
    miss_rows = []
    for tname, df in _STATE['tables'].items():
        missing = [c for c in df.columns if c not in _STATE['seen'].get(tname, set())]
        miss_rows.append({'表': tname, '总列数': df.shape[1],
                          '已覆盖': df.shape[1] - len(missing),
                          '未覆盖列': ', '.join(map(str, missing)) or '—'})
        if missing:
            fails.append(f'表[{tname}] 未覆盖列: {missing}')
    print('① 覆盖矩阵:')
    print(pd.DataFrame(miss_rows).to_markdown(index=False, disable_numparse=True))
    # ②
    open_q = [q['编号'] for q in _STATE['ledger'] if q['状态'] == '追查中']
    print(f'② 账本悬空疑点: {open_q or "无"}')
    if open_q:
        fails.append(f'账本无终态: {open_q}')
    # ③
    r = _STATE['rounds']
    ok3 = len(r) >= 2 and r[-1]['新增疑点数'] == 0 and r[-2]['新增疑点数'] == 0
    print(f'③ 连续两轮零新增疑点: {"满足" if ok3 else "不满足"}（最近轮次: {r[-2:] if r else "无"}）')
    if not ok3:
        fails.append('未达成连续 2 轮零新增疑点（需 rt.round_stat 至少 2 轮且末尾两轮新增=0）')
    # ④
    unattn = []
    for v, hist in _STATE['attn'].items():
        if not hist or hist[-1]['new'] != 0:
            unattn.append(v)
    if not _STATE['attn']:
        fails.append('从未运行 rt.attention')
    if unattn:
        fails.append(f'以下视图最后一次 attention 仍有新增项: {unattn}')
    print(f'④ 末次 attention 无新增: {"满足" if not unattn and _STATE["attn"] else "不满足: " + str(unattn)}')
    if fails:
        raise AssertionError('收敛校验未通过：' + '；'.join(fails))
    print('收敛四条件全部满足 ✓ —— 可以写总结 cell')

# ---------------- 收敛报告 ----------------

def convergence_report():
    """收敛报告：覆盖矩阵、账本全表、每轮新增疑点数、补充材料清单（markdown）。"""
    print('===== 收敛报告 =====')
    rows = [{'表': t, '总列数': df.shape[1],
             '已覆盖': len(_STATE["seen"].get(t, set()) & set(df.columns)),
             '未覆盖列': ', '.join(str(c) for c in df.columns
                                if c not in _STATE["seen"].get(t, set())) or '—'}
            for t, df in _STATE['tables'].items()]
    cov = pd.DataFrame(rows)
    print('-- ① 覆盖矩阵 --')
    print(cov.to_markdown(index=False, disable_numparse=True))
    print('-- ② 疑点账本全表 --')
    ld = ledger()
    print(ld.to_markdown(index=False, disable_numparse=True) if len(ld) else '（账本为空）')
    print('-- ③ 每轮新增疑点数 --')
    rd = pd.DataFrame(_STATE['rounds'])
    print(rd.to_markdown(index=False) if len(rd) else '（未记录轮次）')
    print('-- ④ 补充材料清单（交付用户去要凭证的任务单） --')
    mats = [{'疑点': q['编号'] + ' ' + q['疑点'], '所需材料': q['所需材料'],
             '获取渠道/责任方': q['获取渠道/责任方'], '拿到后能证实/证否': q['预期证明']}
            for q in _STATE['ledger'] if q['终态'] == '待补材料']
    mat_df = pd.DataFrame(mats, columns=['疑点', '所需材料', '获取渠道/责任方', '拿到后能证实/证否'])
    print(mat_df.to_markdown(index=False, disable_numparse=True) if len(mat_df) else '（无待补材料项）')
    return {'覆盖矩阵': cov, '账本': ld, '每轮新增疑点数': rd, '补充材料清单': mat_df}

# ---------------- 作图基建（图必须落进 notebook 的 output，不是只存个文件） ----------------


def plot_setup(figsize=(11, 5), dpi=110, savefig_dpi=150, grid=True):
    """统一作图设置：无头后端 + 中文字体 + 负号 + 尺寸 + 网格。**第一个作图格必须调。**

    不设中文字体 → 图上中文全是方框（Windows 实测，matplotlib 默认 DejaVu Sans 无中文字形）。
    axes.unicode_minus=False 否则负号也变方框。返回 plt。"""
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    plt.rcParams['font.sans-serif'] = ['SimHei', 'Microsoft YaHei', 'Arial Unicode MS']
    plt.rcParams['axes.unicode_minus'] = False
    plt.rcParams['figure.dpi'] = dpi
    plt.rcParams['savefig.dpi'] = savefig_dpi
    plt.rcParams['figure.figsize'] = figsize
    plt.rcParams['axes.grid'] = grid
    plt.rcParams['grid.alpha'] = 0.3
    plt.rcParams['axes.spines.top'] = False
    plt.rcParams['axes.spines.right'] = False
    return plt


def fig_payload(fig, path=None, close=True):
    """把 matplotlib figure 转成可直接塞进 nbformat cell outputs 的 display_data payload，
    并（给了 path 就）另存 PNG。返回 (output_dict, png_path)。

    为什么需要它：notebook 由内核用 nbformat 写盘（不经 Jupyter UI），所以 plt.show()
    的图**不会自动进 cell output**。用本函数拿到 payload 再交给 save_cells 回填，
    图才真的落在 notebook 里（铁律 4：code 格必须有真实输出 —— 图就是它的输出）。
    另存 PNG 是为了报告/PPT 复用。close=True 防图堆积耗内存。

    v2.1.2（nb-cli 内容哈希命名移植）：path 传**目录**时自动命名 fig_<sha8>.png——
    同一张图重存同名（幂等、不覆盖别人的图），不同图必不同名；sha8/尺寸/字节数/落盘
    路径一并写进 output 的 metadata.rt_fig，图进了 notebook 也能从元数据追溯到文件。
    path 传完整文件名则沿用你给的名字（向后兼容）。"""
    import base64, hashlib, io as _io, os
    buf = _io.BytesIO()
    fig.savefig(buf, format='png', bbox_inches='tight')
    raw = buf.getvalue()
    sha8 = hashlib.sha256(raw).hexdigest()[:8]
    if path:
        path = os.path.join(path, f'fig_{sha8}.png') if os.path.isdir(path) else path
        fig.savefig(path, bbox_inches='tight')
    b64 = base64.b64encode(raw).decode('ascii')
    w, h = fig.get_size_inches()
    out = {'output_type': 'display_data',
           'data': {'image/png': b64, 'text/plain': f'<Figure {w:g}x{h:g}>'},
           'metadata': {'rt_fig': {'sha8': sha8, 'bytes': len(raw),
                                    'w': round(float(w), 2), 'h': round(float(h), 2),
                                    'png': os.path.abspath(path) if path else None}}}
    if close:
        import matplotlib.pyplot as _plt
        _plt.close(fig)
    return out, path


# ---------------- 内核执行守护（防"内核里跑了但没进 notebook"） ----------------

# 单次执行源码写入日志的上限。旧值 8000 会截断长 cell，使 guard_verify 的包含匹配失效；
# 20 万字足够覆盖任何真实分析格，并同时记录 src_len/truncated 让校验能识别截断。
_GUARD_SRC_LIMIT = 200_000


def _guard_h(s):
    """凭据哈希：sha256 前 16 位十六进制。够短（能写进 cell metadata 不脏 notebook），
    够长（审计规模下碰撞可忽略）。归一化后再哈希，使排版差异不影响凭据。"""
    import hashlib
    return hashlib.sha256(str(s).encode('utf-8')).hexdigest()[:16]


def _guard_read_prev_hash(path):
    """读已有日志最后一条的 rec_hash，使**分段追加仍接在同一条哈希链上**。

    这是为审计场景专门要的：一次作业往往跨多个运行段（agent 分段派发），每段都 append
    同一个日志文件。若每段都从 GENESIS 起链，段与段之间的记录就能被整段抽换而不被发现。
    日志不存在 / 为空 / 末条无 rec_hash（改造前的旧格式）→ 返回 'GENESIS'。"""
    import json, os
    if not os.path.exists(path):
        return 'GENESIS'
    last = None
    try:
        with open(path, encoding='utf-8') as f:
            for line in f:
                if line.strip():
                    last = line
    except OSError:
        return 'GENESIS'
    if not last:
        return 'GENESIS'
    try:
        return json.loads(last).get('rec_hash') or 'GENESIS'
    except Exception:
        return 'GENESIS'


def guard_start(journal_path=None):
    """开启执行守护：此后内核每一次真实执行的代码+时间戳追加写入旁路日志。
    收尾用 guard_verify(notebook) 比对——任何"跑了但没进 notebook"的执行都会现形。

    每条记录带**凭据三件套**：`src_hash`（源码凭据）/ `ret_hash`（返回值凭据）/
    `prev_hash` + `rec_hash`（哈希链，防删改抽换；跨段 append 自动从末条续链）。
    notebook 侧由 save_cells 把 src_hash 写进 `cell.metadata['guard']`，guard_verify
    据此把"数字只能来自内核"从**自律**变成**机制**：本地 bash/python 算的数字拿不到
    凭据；缺凭据的格子全线报红 —— **连"干脆不开守护"都会因写不出凭据而暴露**。"""
    try:
        from IPython import get_ipython
    except ImportError:
        raise ImportError('guard 需在 IPython 内核中使用')
    ip = get_ipython()
    if ip is None:
        raise RuntimeError('当前不在 IPython 内核中，无法开启 guard')
    guard_stop()
    import json, os
    path = journal_path or os.path.abspath('rt_guard_journal.jsonl')
    fh = open(path, 'a', encoding='utf-8')
    # 从已有日志末条续链：跨运行段 append 仍是同一条不可篡改的链（见 _guard_read_prev_hash）
    state = {'seq': 0, 'fh': fh, 'path': path,
             'prev_hash': _guard_read_prev_hash(path)}

    def _after(result):
        # post_run_cell 传入 ExecutionResult：源码在 result.info.raw_cell，结果在 result.result
        state['seq'] += 1
        info = getattr(result, 'info', result)
        src = getattr(info, 'raw_cell', '') or ''
        out = ''
        try:
            if getattr(result, 'result', None) is not None:
                out = repr(result.result)[:200]
        except Exception:
            out = ''
        rec = {'seq': state['seq'], 'ts': dt.datetime.now().isoformat(timespec='seconds'),
               'source': src[:_GUARD_SRC_LIMIT], 'src_len': len(src),
               'truncated': len(src) > _GUARD_SRC_LIMIT, 'result_head': out,
               # ---- 凭据三件套（2026-09-10 加：把"数字只能来自内核"从自律变成机制）----
               # src_hash：本格源码的凭据。notebook 里每个 code cell 的
               #           metadata['guard']['src_hash'] 必须能在日志里找到，否则该格判为
               #           "未经内核执行"——本地 bash/python 算出来的数字拿不到这个凭据，
               #           写进 markdown 也会被 check_numbers_nb 判为无源。
               # ret_hash：返回值摘要的凭据（best-effort；stdout 由 agent 的零转写包装层
               #           自行捕获、不经此处，故不用它做输出绑定，只用 src_hash 绑定源码）。
               # prev_hash + rec_hash：把记录串成链。删改/抽换任何一条，后续全部对不上。
               'src_hash': _guard_h(_guard_norm(src)),
               'ret_hash': _guard_h(out),
               'prev_hash': state['prev_hash']}
        rec['rec_hash'] = _guard_h(json.dumps(rec, ensure_ascii=False, sort_keys=True))
        state['prev_hash'] = rec['rec_hash']
        fh.write(json.dumps(rec, ensure_ascii=False) + '\n')
        fh.flush()

    ip.events.register('post_run_cell', _after)
    _STATE['guard'] = {'callback': _after, 'ip': ip, 'state': state}
    print(f'执行守护已开启 → {path}')
    return path

def guard_stop():
    """关闭执行守护并落盘。"""
    g = _STATE.get('guard')
    if not g:
        return
    g['ip'].events.unregister('post_run_cell', g['callback'])
    g['state']['fh'].close()
    _STATE['guard'] = None

_ADMIN_PAT = re.compile(r'save_cells|nbformat|guard_|capture_cell|\.to_markdown\(\)\s*$|\bmd\(')


def _guard_norm(t):
    """源码归一化：压掉所有空白差异，使"同一段代码的不同排版"可比。"""
    return ' '.join(str(t).split())


def _guard_strength(cell_src, j_src, min_len=20, fuzzy_ratio=0.90):
    """匹配强度：3=完全相等；2=一方包含另一方；1=高度近似（difflib ratio ≥ fuzzy_ratio）；0=不匹配。

    强度 2 是为「零转写回填」模式准备的：agent 在内核里用 exec(compile(src)) +
    redirect_stdout 重跑某格源码并机器捕获输出，再把 src 原样写成 notebook cell。
    此时守护日志记的是**包装层代码**（内含 src 字符串字面量），cell 记的是**内层代码**，
    两者严格相等比较必然 100% 失配 —— 2026-09-10 历史任务实测：旧版 40 条需解释（其中 37 条
    是 cell 侧假阳性），改用包含匹配后降到 4 条。

    强度 1 兜住剩下那类：包装层里嵌的字面量与最终 cell 有微小差异（执行后又微调过 cell），
    包含关系断了但相似度极高（实测 0.981 / 0.988）。这类**不是编造**，但也不是逐字一致，
    所以单列出来要求人工看一眼 —— 而不是静默放过、也不是当硬问题报警。
    min_len 防止空串/极短片段造成伪包含。"""
    if cell_src == j_src:
        return 3
    if len(cell_src) >= min_len and cell_src in j_src:
        return 2
    if len(j_src) >= min_len and j_src in cell_src:
        return 2
    if fuzzy_ratio and len(cell_src) >= min_len and len(j_src) >= min_len:
        import difflib
        if difflib.SequenceMatcher(None, _guard_canon(cell_src), _guard_canon(j_src)).ratio() >= fuzzy_ratio:
            return 1
    return 0


def _guard_line_cov(cell_raw, j_raw, min_line_len=8):
    """cell 源码的**行覆盖率**：有多少非平凡行原样出现在某条执行记录里。

    比 difflib 整体相似度更适合"包装层"场景：一次执行里可能同时写 code cell 和 markdown
    cell（cc(...) + md(...)），中间夹着大段说明文字，整体 ratio 被稀释（2026-09-10 历史任务
    实测 cell[24] ratio 仅 0.642、包含匹配也断），但它的每一行代码都确实在记录里。
    返回 (覆盖率, 命中行数, 参与比对行数)；只对长度 ≥ min_line_len 的行计分，避免空行
    和孤立括号白送分。"""
    cell_raw = _guard_canon(cell_raw)      # 折叠转义差异，只看代码本身
    j_raw = _guard_canon(j_raw)
    lines = [x.strip() for x in str(cell_raw).splitlines() if len(x.strip()) >= min_line_len]
    if not lines:
        return 0.0, 0, 0
    jr = str(j_raw)
    hit = sum(1 for x in lines if x in jr)
    return hit / len(lines), hit, len(lines)


def _guard_canon(t):
    """把"外层字符串字面量里的转义"与"求值后的字符串"归一：折叠反斜杠加倍。

    零转写回填模式下 agent 常把内层代码写成 EC = '''...''' 再 exec 并写入 cell。若内层
    含正则（如 r'\\d'），**日志记的是原始源码文本 `\\\\d`，notebook cell 记的是求值后的
    字符串值 `\\d`** —— 纯反斜杠加倍差异，与代码内容无关。

    2026-09-10 历史任务实测：这一条让 cell[54] 的行覆盖率停在 88.5%（阈值 90%）而被误判为
    硬问题；归一后 4 个残格全部 100% 覆盖，且经子 agent 独立验证**不产生任何新的假匹配**
    （唯一新配对 cell[38]↔seq23 在归一前 ratio 已 0.945，r_raw == r_can）。
    **只在近似档用，不动包含档**，把放宽范围压到最小。"""
    s = str(t)
    while '\\\\' in s:
        s = s.replace('\\\\', '\\')
    return s

def guard_verify(nb, journal_path=None, admin_pats=None, min_contain_len=20,
                 fuzzy_ratio=0.90, strict_order=False):
    """比对 notebook 与守护日志，**四类检查**：
    ① 每个 code cell 的源码必须真被内核执行过（三档强度匹配）；
    ② 日志中未被匹配的非管理性执行 = "跑了却没进 notebook"（需逐条解释）；
    ③ 每个 code cell 必须带**合格内核凭据** `metadata['guard']['src_hash']`，且该 hash
       能在日志里找到。这是 2026-09-10 加的，把"数字只能来自内核"从**自律变成机制**：
       本地 bash/python 算出数字、只写进 markdown 而不写 code cell —— 这条唯一的绕过
       路径被堵死（没有 code cell 就没有凭据；有 code cell 但没在内核跑过，也没凭据）。
       日志为旧格式（无 src_hash）时**如实报"无法进行"，不静默当通过**。
    ④ 守护日志**哈希链**完整（rec_hash 逐条重算 + prev_hash 链接）—— 封"改日志来圆谎"。
    nb 可为 nbformat Notebook 或 cells 列表；返回报告 DataFrame（建议性，不硬 assert）。

    匹配走三档强度（见 _guard_strength）：3=完全相等，2=包含（零转写包装层），
    1=高度近似（ratio ≥ fuzzy_ratio，通常是执行后微调过 cell），0=不匹配。
    查找顺序：先在 jpos 之后按顺序找 3、再找 2；都找不到且 strict_order=False 时回退到
    **全日志无序查找**（命中记为"顺序外匹配"，通常来自末尾补算格或重跑）；仍找不到才试
    近似档（命中记为"近似匹配"，要求人工看一眼）。传 strict_order=True 回到旧的严格顺序
    口径，传 fuzzy_ratio=None 关闭近似档。

    报告列：项 / 说明 / 强度 [/ 源码]。**硬问题四类**：输出存疑 / 跑了却没留下 /
    缺内核凭据或凭据无效 / 哈希链断（含"凭据检查无法进行"）。顺序外匹配与近似匹配是
    软提示，打印时分开计数，不要把软提示当成造假。"""
    import json, os
    cells = nb.cells if hasattr(nb, 'cells') else nb
    g = _STATE.get('guard')
    path = journal_path or (g['state']['path'] if g else 'rt_guard_journal.jsonl')
    if not os.path.exists(path):
        return pd.DataFrame([{'项': '守护日志缺失', '说明': f'未找到 {path}'}])
    journal = [json.loads(x) for x in open(path, encoding='utf-8') if x.strip()]
    # ---- ① 哈希链完整性（封"改日志来圆谎"）----
    chain_ok, chain_bad, chain_stat = guard_chain_verify(path)
    # ---- ② 内核凭据集合（2026-09-10 加：堵住"bash 算数字只写 markdown"绕过路径）----
    # cred_mode=False 意味日志是改造前的旧格式（无 src_hash），凭据检查无法进行 ——
    # 此时如实报"无法验证"，**不静默当成通过**：一段验不了的日志本身就是需要解释的事。
    j_hashes = {r['src_hash'] for r in journal if r.get('src_hash')}
    cred_mode = bool(j_hashes)
    pats = (re.compile(admin_pats) if isinstance(admin_pats, str)
            else (_ADMIN_PAT if admin_pats is None else re.compile('|'.join(admin_pats))))

    j_src = [_guard_norm(r.get('source', '')) for r in journal]
    c_idx = [i for i, c in enumerate(cells) if c.cell_type == 'code']
    c_src = {i: _guard_norm(cells[i].get('source', '')) for i in c_idx}

    rows = []
    jpos = 0
    used = set()
    j_raw = [r.get('source', '') for r in journal]      # 行覆盖率要用未归一化原文
    c_raw = {i: cells[i].get('source', '') for i in c_idx}
    for i in c_idx:
        src = c_src[i]
        hit, strength, note = None, 0, ''
        for want in (3, 2):                        # 顺序内：先严格相等，后包含
            for j in range(jpos, len(journal)):
                if _guard_strength(src, j_src[j], min_contain_len, fuzzy_ratio) == want:
                    hit, strength = j, want
                    break
            if hit is not None:
                break
        if hit is None and not strict_order:       # 顺序外回退（末尾补算格 / 重跑）
            for want in (3, 2):
                for j in range(len(journal)):
                    if j in used:
                        continue
                    if _guard_strength(src, j_src[j], min_contain_len, fuzzy_ratio) == want:
                        hit, strength = j, want
                        note = '顺序外匹配（补算格/重跑；非编造，但需留意）'
                        break
                if hit is not None:
                    break
        if hit is None and fuzzy_ratio:            # 近似档：高度相似但不逐字一致
            import difflib
            for allow_used in (False, True):       # 先找未被占用的执行；找不到再允许共享
                best_j, best_desc, best_rank = None, '', -1.0
                for j in range(len(journal)):
                    if j in used and not allow_used:
                        continue
                    desc, rank = '', -1.0
                    if min(len(src), len(j_src[j])) >= min_contain_len:
                        r = difflib.SequenceMatcher(None, _guard_canon(src), _guard_canon(j_src[j])).ratio()
                        if r >= fuzzy_ratio:
                            desc, rank = f'整体相似度 ratio={r:.3f}', r
                    if not desc:                   # ratio 被包装层说明文字稀释时走行覆盖
                        cov, h, t = _guard_line_cov(c_raw[i], j_raw[j])
                        if cov >= fuzzy_ratio:
                            desc, rank = f'行覆盖 {cov * 100:.1f}%（{h}/{t} 行原样见于该次执行）', cov
                    if rank > best_rank:
                        best_j, best_desc, best_rank = j, desc, rank
                if best_j is not None:
                    hit, strength = best_j, 1
                    # 一次执行写入多个 cell 是合法的（包装层里连续调两次 cc()），
                    # 不能因为"这次执行已被别的 cell 认领"就把本格判成硬问题。
                    shared = '；该次执行已被别的 cell 认领（一次执行写多格，属正常）' if best_j in used else ''
                    note = (f'近似匹配（{best_desc}{shared}）：不逐字一致，'
                            f'可能执行后改过 cell —— 请人工看一眼')
                    break
        if hit is None:
            trunc = any(r.get('truncated') for r in journal)
            rows.append({'项': f'cell[{i}]', '强度': '',
                         '说明': '未在守护日志中找到对应执行！该 cell 的输出存疑'
                                 + ('（注意：日志中存在被截断的执行记录）' if trunc else '')})
        else:
            used.add(hit)
            jpos = hit + 1
            if note:
                rows.append({'项': f'cell[{i}]', '强度': strength, '说明': note})

    for j, rec in enumerate(journal):
        s = j_src[j]
        if pats.search(s) or j in used:
            continue
        if any(_guard_strength(c_src[i], s, min_contain_len, fuzzy_ratio) for i in c_idx):
            continue
        rows.append({'项': f'日志#{rec.get("seq", j)} {rec.get("ts", "")}', '强度': '',
                     '说明': '执行过但未进 notebook（跑了却没留下）', '源码': s[:200]})

    # ---- ③ 内核凭据检查（独立一遍，不动上面的源码匹配逻辑）----
    if cred_mode:
        for i in c_idx:
            md = cells[i].get('metadata', {}) or {}
            sh = (md.get('guard') or {}).get('src_hash')
            if not sh:
                rows.append({'项': f'cell[{i}]', '强度': '',
                             '说明': '缺内核凭据（metadata.guard.src_hash 不存在）—— 该格不是由 '
                                     'save_cells+guard_credential 写入的，或根本没在内核执行过'})
            elif sh not in j_hashes:
                rows.append({'项': f'cell[{i}]', '强度': '',
                             '说明': f'凭据无效（src_hash={str(sh)[:12]}… 在守护日志中查无对应执行'
                                     '记录）—— 疑为伪造'})
    else:
        rows.append({'项': '凭据检查', '强度': '',
                     '说明': f'守护日志为改造前旧格式（{len(journal)} 条均无 src_hash），'
                             '凭据检查**无法进行** —— 这不是通过，是验不了'})
    # ---- ④ 哈希链异常入表 ----
    for x in chain_bad[:20]:
        rows.append({'项': '哈希链', '强度': '', '说明': x})
    if len(chain_bad) > 20:
        rows.append({'项': '哈希链', '强度': '',
                     '说明': f'…另有 {len(chain_bad) - 20} 处异常未列'})

    cols = ['项', '说明', '强度']
    if any('源码' in r for r in rows):
        cols.append('源码')
    rep = pd.DataFrame(rows, columns=cols)
    # 硬问题四类：输出存疑（源码在日志里找不到）/ 跑了却没留下 / 缺凭据或凭据无效 / 哈希链断
    _HARD = '存疑|跑了却没留下|缺内核凭据|凭据无效|哈希链|无法进行'
    if len(rep):
        hard = rep[rep['说明'].str.contains(_HARD)]
        print(f'守护核对：{len(rep)} 条需解释（**硬问题 {len(hard)} 条** / '
              f'软提示（顺序外/近似匹配）{len(rep) - len(hard)} 条）')
        print(f'  哈希链: {"完整 ✓" if chain_ok else f"{len(chain_bad)} 处异常"}'
              f'（可验证 {chain_stat.get("可验证", 0)} 条 / 旧格式不可验证 '
              f'{chain_stat.get("旧格式不可验证", 0)} 条）')
        print(f'  凭据检查: {"已执行" if cred_mode else "旧格式日志，无法执行"}')
        # disable_numparse 同 check_numbers_nb：防 tabulate 把 `cell[24]`、金额、
        # 时间戳这类文本重排成数字格式（审计报告不接受科学计数法与失真编号）。
        print(rep.to_markdown(index=False, disable_numparse=True))
    else:
        print('守护核对通过 ✓（notebook 与内核真实执行一一对应，每格均带合格凭据，哈希链完整）')
    return rep


# ---------------- 断点落盘与内核凭据（跨段续跑 / 防编造机制化） ----------------
# 2026-09-10 加。两个动机都是实测事故，不是假想需求：
#   ① 父会话上下文一压缩 → pi-subagents 的 children.list 被清空 → run 变不可 resume。
#      当时全靠"段末不杀内核"兜住（活内核里的 df 与 rt 账本就是断点）—— 那是运气，不是设计。
#      紧接着第 2 段撞轮次预算被 abort（80 轮 = soft 75 + grace 5，而 agent frontmatter 配的
#      250+10 根本没生效），**段末检查点一个字都没写出来**，成果只散在 notebook 与过程记录
#      文档里，父会话得自己去翻。断点不落盘 = 只能靠 run 机制或运气。
#   ② "数字只能来自内核"这条防线原本**只是自律**：guard 只 hook 内核的 post_run_cell，
#      模型完全可以用 bash 跑本地 python 读业务数据算出数字，然后**只写进 markdown 格、
#      不写对应 code cell** —— guard_verify 与 check_numbers 都看不见。这是唯一真实的绕过
#      路径，也是整个防编造体系里唯一没有机制兜底的一环。
# 解法：断点落盘（不依赖 resume）+ 源码凭据（堵住绕过路径）+ 严格 token（消掉已知假阳性）。

# v2.1.4（2026-09-26）：JE 凭证测试族（外部 25 个测试 + 本地 2 个 + 复合评分 + 前置完整性闸）
#   为什么做：v2.1.3 补了"多表关联"，但"序时账内部的凭证级异常特征"仍是空白——
#   外部调研抓到一份完整的 25 测试清单（时序/金额/科目/过账人与审批四大家族）与
#   一套复合评分模型，而**历史任务 B 表（序时账）**，可以立刻用真数据验证，
#   不像审计抽样那样缺参数空转。
#   新增：
#     je_map_cols(df, cols=None)      列→角色映射（18 个角色，中文/SAP 列名关键词探测）；
#                                     显式 cols= 覆盖；未映射角色一律报 ✗ 不静默跳过。
#     je_profile(df, tb=None, …)      **前置闸**：三项完整性检查（借贷平衡 / 期间字段一致 /
#                                     勾稽科目余额表）+ 凭证类型分布 + 关键字段缺失率 +
#                                     制单人审核人分布。外部原文把这步放在所有测试之前，
#                                     理由是"完整性证明做不出来，后面所有命中率都是对一个
#                                     未知总体的比率"。tb= 不传则如实报"未执行"并说明这一项
#                                     正是"找出没人导出来的那批分录"的检查。
#     je_tests(df, manual_types=None, params=None, baseline_df=None, …)
#                                     26 个测试全清单，每个如实标状态：
#                                       ✓ 做了且命中 / ○ 做了零命中 / ⊘ 做了但阈值缺来源
#                                       / ✗ 字段或参数不足做不了（**绝不静默跳过**）
#     je_score(df, res=None, amount_bands=None, …)
#                                     复合风险评分：权重 5/4/3/2/1 + 金额乘数 1.0/1.5/2.0/3.0
#                                     + 绝对分档(>15/10-15/5-10/<5) 与归一化分档(实得/可得，
#                                     跨数据集可比) + 强制检查清单(五分测试每次命中必查) +
#                                     低分随机自检抽样（不查低分＝假设模型完美）。
#   四条硬纪律（每条都对应外部原文的一处坑）：
#     1. **手工口径须声明**：不传 manual_types 则按凭证类型名里的"记/转/付/收/现"等字自动
#        识别并打印警告（外部原文：自动分录量大且行为可预测，混进来会稀释命中率）。
#     2. **阈值须声明来源**：params 里每个阈值带 *_src；未声明则该测试标 ⊘ 并写
#        "阈值缺来源"，不装作做了。外部原文的默认值（>1000 / >1M / 7 天 / 50%）是
#        **它那个案例的口径，不是普适值**，硬编死就是造数字。
#     3. **缺字段如实报 ✗**：26 个测试里 U1(用户主数据)/U3(岗位主数据)/U4(离职名单)/
#        A12(科目性质字典) 都要外部主数据，拿不到就是做不了，报告里写清缺什么。
#     4. **金额乘数不凭空来**：未传 amount_bands 则乘数一律 1.0 并打印"大额定性缺失"，
#        此时排序不代表审计优先级。
#   真数据验证：历史项目历史序时账 约 18 万行 × 数十列（制单人/审核人/记账人/
#   凭证日期/过帐日期/凭证号/科目编号/借方金额/贷方金额/凭证类型 全齐），见 SKILL.md v2.1.4 条。
#   另：6 处既有 to_markdown 加 disable_numparse=True（攻坚记录表/深看画像/覆盖矩阵/疑点账本/
#   补充材料清单）——防 tabulate 把文本列里的长数字重排。Benford 表(1087)与轮次表
#   (1318/1384) **不改**：Benford 加 floatfmt=',.2f' 会把 round(4) 的偏离值压成 2 位丢精度，
#   轮次表是纯整数计数。先前"9 处违反铁律 5"是过度报警，逐处核查后修正为 6 处 numparse 加固。
#   ── v2.1.4 落地后的 10 轮修复（补丁⑥~⑮，均由真数据/合成数据实测触发，非假想）──
#   背景：JE 族首版跑通历史项目真数据（约 18 万行 × 数十列）后，逐轮核查输出发现 10 处
#   会导致**错判、漏判或误读**的问题。全部修完并补进测试块 T13（78 条断言，
#   含反例证明非恒真），套件总数 131 → 209 条全过。
#   ⑥ tabulate 的 disable_numparse=True 会让 floatfmt **完全失效**（禁用数字解析后
#      直接 str() 每个值）。实测后果：命中金额 7578620.919999999、占比 0.2、基础分 667.0。
#      → 新增 _je_fmt() 把数值列**先格式化成字符串**，5 处打印站点统一走它。
#   ⑦ tabulate 0.10.0 穷举 8 组合实测：maxcolwidths 一遇千分位字符串就抛
#      ValueError: could not convert string to float: '20,119,953,983.78'（与 disable_numparse
#      取值无关）；而 dn=False + floatfmt=',.2f' 虽能格式化金额，却把凭证编号 600000004
#      变成 600,000,004.00。→ 定案：_je_fmt 预格式化 + disable_numparse=True +
#      **本族一律不用 maxcolwidths**，长文本由 _je_fmt 按 width 截断。
#      同时：勾稽科目余额表增列 总差/净差 —— 历史项目实测 6702030000 信用减值损失
#      序时账 借283,167.96/贷120,577.10、余额表 借162,590.90/贷0.00，净额 162,590.86
#      ≈ 162,590.90（差 0.04 舍入）→ **毛额不符但净额相符**，是红字冲销的列示口径差异
#      不是错账。只报毛额会把这类科目全部误报成缺口。
#   ⑧⑨ 勾稽③ 的判读：毛额/净额两个口径**并列输出**，下钻表按净差排序并给相对量标签。
#      历史项目实测毛额差 491,502.22（相对 3.967e-06）vs 净额差 3,570.63（相对 2.882e-08），
#      21 个科目属"毛额不符净额相符"。逐科目标签改为按 净差/该科目净额 判三档
#      （口径差异 / 舍入级 / 须查）——绝对阈值 0.01 在跨量级科目上必然失真：
#      1221010400 净差 1,272.00 相对其 19.3 亿净额只有 6.6e-10，与净差 801.98 相对
#      802 万净额（1.0e-04）不能同判"须查"。
#      教训（本轮犯了三次同类错）：**库源码里不得写死"本次实测数字"**。
#      ③ 的判读文案先后写死过 262.62/619.4亿、491,502.22/4.0e-6，每改一次逻辑就过时一次，
#      而读者会把它当权威。库里只写判读规则，数字一律现场算；数据源的稳定属性
#      （历史项目 .md 抽取件按 7 位有效数字截断）可以写，那是管道事实不是本次结果。
#   ⑩ **quiet=True 不得吞掉计算与校验**。AST 扫全部 je_*/join_*/id_*/gap_*/stratify/aging
#      发现 v2.1.3 那 5 个函数的 if-not-quiet 块里只有 print（干净），JE 族有 3 个把
#      计算和校验也包了进去：je_map_cols 的**必需角色校验**（quiet 下缺凭证编号的表会
#      静默跑完全族，而凭证主键是评分与强制清单的分组依据）；je_profile 的
#      **三项完整性检查整块**（245 行 75 处赋值，quiet 下只返回 4 个键，调用方会误读成
#      "检查都通过了"而实际一项都没查）；je_score 的**自检抽样**（quiet 下 else 分支
#      直接给空列表，等于悄悄取消"每轮送查低分凭证"这道外部原文明确要求的控制）。
#      → 改为局部 _pr()（quiet 下 no-op）+ if True 保留原缩进，只把行首 print 换 _pr；
#      je_map_cols 的校验整段上移。不逐行反缩进是因为本项目已有过 IndentationError 事故。
#   ⑪ JE 族三处 nan 直接进输出：T1/T5 的「滞后中位 nan 天」、T2 的「窗口日均/全期日均
#      = nan 倍」（win 为空时 win.mean() 是 nan，原代码只挡了 day_cnt.mean()==0）。
#      另 T2 的**窗口定义与命中掩码不一致**：掩码按 dim（当月天数）算"月末最后
#      period_end_days 天"，算倍数却硬编码 x.day > 25 —— 31 天月里那是 6 天，
#      于是打印的倍数与命中行数描述的不是同一个窗口，读者按倍数核命中必然对不平。
#      → 倍数窗口改用与掩码同一套判据；未命中/空窗口如实写「—（无命中）」「0.00 倍
#      （窗口内无任何过账日）」，不塞 nan。
#   ⑫ **je_score 的评分总体必须与测试总体完全一致**。26 项测试每个都 AND 了 ctx['manual']，
#      但上卷到凭证级时用的是 groupby(ctx['key']) 对**全部行**分组。三个后果：合计行
#      （键 '||'）被当凭证评分并混进低分自检抽样；从未受测的自动凭证全部得 0 分涌入
#      ④<5分 档（历史项目实测 17,647 张里 16,404 张落 ④ 档，其中绝大多数是占全表 82% 的
#      JA 自动凭证）→"低分自检抽样"抽到的多是从未测过的凭证，这道控制形同虚设；
#      凭证占比% 与归一化分档的分母也错。→ ent/ent_abs/first 一律先过 ctx['manual']；
#      返回增 '评分总体凭证数' 与 '全表凭证数'，并打印「排除 N 张（**不是"没问题"，
#      是"没测"**）」。历史项目修复后：评分总体 1,342 张、④<5分 从 16,404 降到 99。
#   ⑬ je_score 返回的 '凭证评分' 表原为 groupby 键序，只有内部打印用的 show 排过序 ——
#      一个自称"输出检查优先级"的函数，主表却没有优先级顺序，调用方 head(30) 会拿到
#      凭证号最小的 30 张。→ 返回前按 (最终分, 凭证金额绝对值) 降序。
#   ⑭ 两处：· mask_names=True 把 '（空）' 掩成 '（**'（先 fillna 再 _mask_pii）。
#      这不是显示瑕疵——U7（审核人缺失）是 5 分强制检查项，**它的证据本体就是"空"**，
#      而 Top 表正是审计师最先看的地方；掩掉后读者既认不出是空值、也可能误当真实姓名去查。
#      → 掩码时原样保留占位符。· 新增**低区分度警告**：历史项目实测 C3（关联方属性为空）
#      命中手工总体 36.46% 的行、**83.08% 的评分凭证**（1,115/1,342），权重 4 分，
#      Top 15 榜几乎每张都带 C3 —— 命中面这么广已不是在判别异常、而是在描述这份数据的
#      完整性特征，却照样按权重推高一批凭证的分数，**排序被它主导而读者看不出来**。
#      → je_score 按 params['low_disc_rate']（默认 0.20）列出超阈测试并明示"回调权重前
#      不得把排序直接当作检查优先级"；命中率写进返回 dict。合成数据反例：U1 在无
#      expected_posters 白名单时改用"低频过账人"代理，7 张凭证人人低频 → 命中率 100%。
#   ⑮ 完整性检查② 的假阳性：原写法 (fy != post_date.dt.year).fillna(False).sum()，
#      而 **NaN != NaN 在 pandas 里是 True**，fillna(False) 根本挡不住 —— 合计行与
#      任何日期缺失的行都被算成"不一致"。合成数据实测：所有行年度都是 2023，却报
#      年度不一致 1 行（就是那行合计行）；历史项目报的 期间不一致 60 行/年度不一致 2 行
#      同含此污染。更普遍的问题是这个数字混合了"字段真对不上"与"字段根本没填"两种
#      完全不同的情况。→ 两项检查都先过 ctx['valid'] 且要求两侧非空，并把
#      "参与比较行数/因合计行或缺值排除行数"如实打出（分母不说清，比率就没意义）。
#   测试块 T13（78 条断言）覆盖上述每一条，关键反例：干净表 26 项命中总行数必须为 0；
#      篡改会计年度/埋不平衡凭证/篡改余额表 → 三项检查必须抓到；缺凭证编号在 quiet=True
#      下也必须抛；合计行删掉/保留 → total_rows 必须 0↔1；评分表不得含 '||'；
#      low_disc_rate 0→13 项、0.99→只剩命中率 100% 的 U1；mask_names=False 时真实姓名
#      必须出现（证明掩码那条非恒真）；红字数据下借方列合计 ≠ 正金额合计（证明补丁⑤
#      "借贷发生额直接汇总借/贷列、不按符号拆"的必要性）。
# v2.1.3（2026-09-26，多表关联/派生表原语 + IDEA 标配缺口补齐）：
#   新增 join_tables（六项强制纪律：键完整性/基数声明与证实/行数爆炸护栏/未匹配率/双实现交叉验证/
#   口径声明；派生表自动 register_table 进覆盖矩阵与断点、可落盘 CSV 并生成指纹）、
#   id_collision（跨表身份撞库，标识值输出即掩码）、gap_detect（编号断号，强制声明连续性假设、
#   支持 prefix_col 分组避免假断号）、stratify（分层/集中度，累计金额占比即帕累托）、
#   aging（账龄，ref_date 默认取数据内最大日而非 today 并写明来源）。
#   动机（实测缺口，不是假想需求）：v2.1.2 前本文件 pd.merge 出现 **0 次**、收 ≥2 张表的函数
#   只有 roundtrip_detect 一个、抽样类函数 0 个。多表交叉验证只能由调用方在 cell 里手写 join，
#   而手写 join 的三类错误全部**静默**：右表键不唯一→行数爆炸使比率失真；两表键 dtype 不一致
#   （int64 vs object）→ merge 出 0 行且不报错、被当成"两表无关联"；未匹配行直接消失→没人知道
#   洞有多大。外部实务对照：JE 分析要求日记账与科目表/用户主数据/HR 离职表/审批工作流日志/
#   关账日历六表关联，且"关联率本身就是发现"（8% 关联不上 = 每个审批测试都有 8% 的洞）。
#   本版把 join 从"能跑"提到"有纪律"，沿用本工具箱既有哲学：用机制代替自律、双实现不一致即抛。
#
# 补记（归属如实）：v2.1.2 之后、v2.1.3 之前，另一会话在本文件加入 capture_cell /
#   _atomic_write / save_notebook，并扩展 check_numbers_nb、coverage_check，save_checkpoint
#   改用原子写，测试 73 → 77；当时**未升版本号也未记 changelog**（只能靠 SHA8 区分）。
#   本次一并补记，那部分改动不属于 v2.1.3。
#   ⚠ 日期存疑待人工裁决：本文件 v2.1.2 条目与 SKILL.md 多处写"2026-09-17"，但 SKILL.md
#     mtime 为 2026-09-24 16:58、agent 契约为 2026-09-24 15:33；目录非 git 仓库，无权威
#     提交时间可查，**不足以判定 09-17 是笔误还是确为该日**。故此处不擅改历史日期，只标出。
# v2.1.2（2026-09-17，nb-cli 三设计移植，评估记录见 SKILL.md 修订表）：
#   ① nb_outline / nb_cell_dump：notebook 紧凑读视图——回看结构时图与长输出只报
#      类型+大小、内容不进上下文，要看按格索取（历史任务那本 231 格约 1MB，全量回读
#      必塞爆 agent 上下文，此前每段都要手写一次性过滤脚本）；
#   ② fig_payload 内容哈希命名：path 传目录时自动 fig_<sha8>.png（防覆盖、幂等、
#      可追溯），sha8 一并写进 output 的 metadata.rt_fig；
#   ③ trust_manifest 信任清单 + load_checkpoint 补内核核对（换过内核要标注，
#      不能只打印原 kernel_id 就当没事）。
_RT_VERSION = '2.1.4'


def _kernel_id():
    """尽力取当前内核 id（写进 checkpoint 与凭据，供段末回报与事后追溯）。

    ipykernel 的 connection_file 通常形如 .../kernel-<uuid>.json，那个 uuid 就是内核 id。
    取不到就退环境变量、再退 'unknown' —— **绝不抛异常**：取 id 失败不该毁掉一次落盘。"""
    import os, re
    try:
        from IPython import get_ipython
        ip = get_ipython()
        k = getattr(ip, 'kernel', None)
        for attr in ('id', 'kernel_id'):
            v = getattr(k, attr, None)
            if isinstance(v, str) and v:
                return v
        cf = str(getattr(k, 'connection_file', '') or '')
        if not cf:
            # ipykernel 7.x（内核实测 7.3.0）：`get_ipython().kernel` 上既无 id/kernel_id
            # 也无 connection_file，上面两条全返空 → 只能落到 'unknown'。
            # 但 `ipykernel.get_connection_file()` 直接给得出，2026-09-10 在真内核
            # d91dd711 上验过：这是唯一能取到 id 的路径。
            try:
                import ipykernel
                cf = str(ipykernel.get_connection_file() or '')
            except Exception:
                cf = ''
        if cf:
            b = os.path.basename(cf)
            m = re.search(r'kernel-([0-9a-fA-F-]{36})', b)
            if m:
                return m.group(1)
            return b.replace('kernel-', '').replace('.json', '') or b
    except Exception:
        pass
    return os.environ.get('JPY_SESSION_NAME') or 'unknown'


def _tokens_strict(text):
    """比 _tokens 严一档的数字抽取，消掉 2026-09-10 历史任务第 2 段实测到的两类假阳性。

    `compliance_check` 首次 assert 失败时报了 **34 个"未溯源数字"**，逐 token 定位后其中
    两类根本不是数据：
      · **章节编号** —— `## 4.2 结果` 抽出 `4.2`；
      · **标识符碎片** —— 内核 id `d91dd711` 被拆成 `91` 与 `711`，`rt2`/`L1`/`E7` 同理。
    模型当时只能手工逐条解释，白费了十几轮。这里直接从源头滤掉：
      ① 跳过 markdown **标题行**（以 `#` 开头）里的数字；
      ② 跳过**紧跟在字母/数字/下划线后面**的数字（`d91dd711`→`91` 前面是 `d`，弃）。
    单位后缀不受影响：`0.86pp`、`62.97%`、`1.78亿` 前面都不是字母数字，照常保留；
    `±30`、`(685行)` 同理保留。

    不动 _tokens 本体 —— check_numbers / compliance_check 的既有口径保持不变，
    需要严格口径的新代码（check_numbers_nb）走这个。"""
    out = []
    for line in str(text).splitlines():
        if line.lstrip().startswith('#'):
            continue
        for m in _NUM_PAT.finditer(line):
            pre = line[m.start() - 1] if m.start() > 0 else ''
            if pre.isalnum() or pre == '_':
                continue
            p = m.group(0).replace(',', '').lstrip('-')
            if p.startswith('0') and '.' not in p:
                continue
            out.append(p)
    return out


def guard_credential(src, journal_path=None):
    """取一段源码的**内核执行凭据**，供 save_cells 写进 cell.metadata['guard']。

    返回 dict（seq / ts / src_hash / kernel_id / rec_hash）；**守护未开启、或日志里查无
    此源码时返回 None**。None 不是 bug 而是信号：没有凭据的 code cell 会被 guard_verify
    报成"缺内核凭据"，所以"忘了开守护"和"这格根本没在内核跑过"都藏不住。

    用法（内核里，零转写回填之后）：
        cell = nbformat.v4.new_code_cell(source=EC)
        cell.outputs = [nbformat.v4.new_output('display_data', data=...)]
        cred = rt.guard_credential(EC)
        if cred:
            cell.metadata['guard'] = cred      # 渲染时不可见，机器可验
    """
    import json, os
    h = _guard_h(_guard_norm(src))
    g = _STATE.get('guard')
    path = journal_path or (g['state']['path'] if g else None)
    if not path or not os.path.exists(path):
        return None
    hit = None
    try:
        with open(path, encoding='utf-8') as f:
            for line in f:
                if not line.strip():
                    continue
                try:
                    r = json.loads(line)
                except Exception:
                    continue
                if r.get('src_hash') == h:
                    hit = r            # 取最后一条：同一段源码重跑时以最近一次为准
    except OSError:
        return None
    if hit is None:
        return None
    return {'seq': hit.get('seq'), 'ts': hit.get('ts'), 'src_hash': h,
            'kernel_id': _kernel_id(), 'rec_hash': hit.get('rec_hash')}


def capture_cell(src):
    """在守护下执行源码，返回带真实输出与内层凭据的 notebook code cell。"""
    from IPython import get_ipython
    from IPython.utils.capture import capture_output
    import nbformat, traceback
    ip = get_ipython()
    if ip is None:
        raise RuntimeError('当前不在 IPython 内核中，无法捕获执行')
    if _STATE.get('guard') is None:
        raise RuntimeError('执行守护未开启，拒绝无凭据执行；请先 guard_start')
    with capture_output() as captured:
        result = ip.run_cell(src, store_history=False, silent=False,
                             shell_futures=True)
    outputs = []
    if captured.stdout:
        outputs.append(nbformat.v4.new_output('stream', name='stdout',
                                              text=captured.stdout))
    if captured.stderr:
        outputs.append(nbformat.v4.new_output('stream', name='stderr',
                                              text=captured.stderr))
    for out in captured.outputs:
        outputs.append(nbformat.v4.new_output(
            'update_display_data' if out.update else 'display_data',
            data=out.data, metadata=out.metadata))
    error = result.error_in_exec or result.error_before_exec
    if error is not None:
        outputs.append(nbformat.v4.new_output(
            'error', ename=type(error).__name__, evalue=str(error),
            traceback=traceback.format_exception(
                type(error), error, error.__traceback__)))
    cred = guard_credential(src)
    if cred is None:
        raise RuntimeError('执行后未取得内层源码凭据，拒绝生成无凭据 cell')
    cell = nbformat.v4.new_code_cell(
        src, execution_count=result.execution_count, outputs=outputs)
    cell.metadata['guard'] = cred
    return cell


def _data_fingerprint(path, df=None):
    """数据源指纹：绝对路径 + size + mtime（给了 df 再加行列数与列名 hash）。

    接续时用它回答"这还是不是同一批数据"。**数据被换过还当同一批跑，前面所有匹配率和
    金额全部失效** —— 这是实质风险不是洁癖，所以 load_checkpoint 默认不符即拒绝接续。"""
    import os
    st = os.stat(path)
    fp = {'path': os.path.abspath(path), 'size': int(st.st_size),
          'mtime': dt.datetime.fromtimestamp(st.st_mtime).isoformat(timespec='seconds')}
    if df is not None:
        fp['rows'] = int(len(df))
        fp['cols'] = int(df.shape[1])
        fp['cols_hash'] = _guard_h('|'.join(map(str, df.columns)))
    return fp


def _jsonable(o):
    """递归转 JSON 可序列化：set→sorted list、numpy 标量→python 原生、
    datetime/date→isoformat、DataFrame/Series→行列数摘要（**本体不入档，太大**）、
    文件句柄等→repr 占位。落盘失败会毁掉整个断点，所以**宁可降级不可抛**。"""
    if isinstance(o, dict):
        return {str(k): _jsonable(v) for k, v in o.items()}
    if isinstance(o, (set, frozenset)):
        return sorted(_jsonable(x) for x in o)
    if isinstance(o, (list, tuple)):
        return [_jsonable(x) for x in o]
    if isinstance(o, pd.DataFrame):
        return {'__df__': True, 'rows': int(len(o)), 'cols': int(o.shape[1])}
    if isinstance(o, pd.Series):
        return {'__series__': True, 'len': int(len(o))}
    if isinstance(o, (dt.datetime, dt.date)):
        return o.isoformat()
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, np.floating):
        return float(o)
    if isinstance(o, np.bool_):
        return bool(o)
    if o is None or isinstance(o, (str, int, float, bool)):
        return o
    try:
        import json as _j
        _j.dumps(o)
        return o
    except Exception:
        return repr(o)


def trust_manifest(checkpoint_path=None):
    """开工信任清单（nb-cli Trust Boundary 的本体系适配）：一次调用打印并返回
    工具箱身份（路径/SHA256 前 8/版本）、python 与内核 id、内核 cwd —— 证明
    「接下来喂数据的这套传输」就是档案里那套。返回 dict，直接塞 notebook 元信息块。

    给了 checkpoint_path 就顺带核对 kernel_id：不一致**不阻塞**（凭据核验走
    guard_journal 分段日志、不依赖当前内核；账本/指纹由 load_checkpoint 自己把关），
    但必须在清单里如实标注「换过内核」——这个事实消失了，下一段就会误以为
    旧格凭据该能在本内核里查到。"""
    import hashlib, json, os, sys
    tk_path = os.path.abspath(globals().get('__file__') or '')  # 不走 sys.modules：spec_from_file_location 加载的模块不一定注册（测试环境即如此）
    sha8 = ''
    try:
        h = hashlib.sha256()
        with open(tk_path, 'rb') as f:
            for chunk in iter(lambda: f.read(1 << 16), b''):
                h.update(chunk)
        sha8 = h.hexdigest()[:8]
    except OSError:
        sha8 = '(读不到，异常)'
    cur = _kernel_id()
    man = {'工具箱路径': tk_path, '工具箱SHA8': sha8, '工具箱版本': _RT_VERSION,
           'python': sys.version.split()[0], 'python路径': sys.executable,
           'kernel_id': cur, '内核cwd': os.getcwd()}
    if checkpoint_path and os.path.exists(checkpoint_path):
        try:
            with open(checkpoint_path, encoding='utf-8') as f:
                old = (json.load(f) or {}).get('kernel_id') or ''
            man['内核核对'] = (f'换过内核：档内 {(old or "?")[:8]}… ≠ 当前 {cur[:8]}…'
                              '（账本/指纹照常恢复；旧格凭据核验走 guard_journal'
                              '分段日志，不依赖本内核）' if old and old != cur else '一致 ✓')
        except (ValueError, OSError) as e:
            man['内核核对'] = f'checkpoint 读失败（{type(e).__name__}），按无档开工'
    else:
        man['内核核对'] = '未提供 checkpoint（首次开工）'
    for k, v in man.items():
        print(f'  {k}: {v}')
    return man


def _atomic_write(path, write):
    """同目录临时文件完整写入并同步后原子替换；失败时清理临时文件。"""
    import os, tempfile
    path = os.path.abspath(path)
    directory = os.path.dirname(path)
    fd, tmp = tempfile.mkstemp(prefix=f'.{os.path.basename(path)}.',
                               suffix='.tmp', dir=directory)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as f:
            write(f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    return path


def save_notebook(nb, path):
    """原子保存 notebook，写坏时不覆盖上一版可读文件。"""
    import nbformat
    return _atomic_write(path, lambda f: nbformat.write(nb, f))


def save_checkpoint(path, mode=None, data_sources=None, notebook_path=None,
                    kernel_id=None, next_plan='', extra=None, dfs=None):
    """把续跑所需的**全部非 DataFrame 状态**落盘，使任何新会话/新内核都能接续，
    **不依赖 pi-subagents 的 resume 机制**。

    固定约定：写到 `<作业目录>/checkpoint.json`。新段开工第一件事是 ls 作业目录找最新、
    读它 —— 零依赖父会话记忆、零依赖 run 是否可 resume。

    入档：模式、疑点账本全表、attention 历史、轮次、覆盖矩阵(seen)、数据源指纹、
    notebook 路径、kernel_id、下一段计划、守护链头、工具箱版本。
    **不入档：DataFrame**（太大）—— 靠 `data_sources[].口径` + 指纹在新内核里重读重建。
    历史任务那两张表（21,082×13 与 17,347×81）实测重读约 40 秒，比整段重跑便宜两个数量级。

    data_sources: [{'name','path','df'(可选),'口径'(可选)}] 或裸路径列表。
    dfs: {'name': df}，可选，仅为把行列数写进指纹。
    返回落盘的 dict（便于直接打印进 notebook 留痕）。"""
    import json, os
    dfs = dfs or {}
    srcs = []
    for s in (data_sources or []):
        if isinstance(s, str):
            s = {'path': s}
        p = s.get('path')
        name = s.get('name') or os.path.basename(str(p))
        df = s.get('df') if s.get('df') is not None else dfs.get(name)
        item = {'name': name, '口径': s.get('口径', ''), 'path': str(p)}
        try:
            item['fingerprint'] = _data_fingerprint(p, df)
        except OSError as e:
            item['fingerprint'] = None
            item['指纹失败'] = f'{type(e).__name__}: {e}'
        srcs.append(item)

    g = _STATE.get('guard')
    ck = {
        'schema': 'rt-checkpoint/1',
        'toolkit_version': _RT_VERSION,
        'saved_at': dt.datetime.now().isoformat(timespec='seconds'),
        'mode': mode,
        'kernel_id': kernel_id or _kernel_id(),
        'notebook_path': os.path.abspath(notebook_path) if notebook_path else None,
        'next_plan': next_plan,
        'data_sources': srcs,
        'state': {
            'ledger': _jsonable(_STATE.get('ledger', [])),
            'rounds': _jsonable(_STATE.get('rounds', [])),
            'qseq': int(_STATE.get('qseq', 0)),
            'seen': {str(k): sorted(str(x) for x in v)
                     for k, v in dict(_STATE.get('seen', {})).items()},
            'attn': {str(k): _jsonable(v) for k, v in dict(_STATE.get('attn', {})).items()},
            'tables': sorted(str(x) for x in _STATE.get('tables', {}).keys()),
        },
        'guard': ({'path': g['state']['path'], 'seq': g['state']['seq'],
                   'chain_head': g['state'].get('prev_hash')} if g else None),
        'extra': _jsonable(extra) if extra is not None else None,
    }
    _atomic_write(path, lambda f: json.dump(ck, f, ensure_ascii=False, indent=1))
    st = ck['state']
    print(f'断点已落盘 → {os.path.abspath(path)}')
    print(f'  模式={ck["mode"]}  账本={len(st["ledger"])} 条  轮次={len(st["rounds"])}  '
          f'数据源={len(srcs)}  kernel={str(ck["kernel_id"])[:13]}')
    print(f'  守护链头={str((ck["guard"] or {}).get("chain_head"))[:16]}  '
          f'notebook={ck["notebook_path"]}')
    print('  接续方式：任何新会话/新内核读此文件即可，**不依赖 pi-subagents resume**')
    # 状态空转告警（2026-09-10 历史任务第 1+2 段的实测缺口）：整段分析做完了、
    # guard_journal 涨到 362KB、record/rec2 在手，但账本与轮次一条没喂 ——
    # 疑点只活在 DataFrame 和 markdown 里。后果是 coverage_check / convergence_report
    # 永远不可能通过，agent 也报不出"差哪几条"。当场说破，不等到收尾才发现。
    if not st['ledger'] and not st['rounds']:
        print('  ⚠️ **状态空转**：账本 0 条、轮次 0 条 —— 你没调 rt.record_issue / '
              'rt.add_round / rt.attn_add。')
        print('     后果：coverage_check / convergence_report 全是空转，永远不可能通过；'
              '疑点换个内核就散。')
        print('     补救：把已在手的疑点补记进账本（record_issue）、跑过的轮次补记'
              '（add_round），再 save 一次；')
        print('     至少用 extra= 把关键 DataFrame 摘要塞进断点，别让成果只依赖内核内存。')
    return ck


def _fp_label(fp):
    """指纹的人读标签。存断点时若没给 df，指纹只有 size/mtime（故意的：锁文件而不锁
    口径子集，否则续读原始表会被行数不符误判为"数据被换过"）。那种情况下打 `?行`
    看着像 bug，改成说清楚锁的是什么。"""
    fp = fp or {}
    if 'rows' in fp:
        return f"{fp['rows']}行×{fp.get('cols', '?')}列+size+mtime"
    return '文件级指纹 size+mtime'


def load_checkpoint(path, dfs=None, strict_fingerprint=True):
    """恢复 _STATE 并校验数据源指纹。返回摘要 dict（供打印进 notebook 留痕）。

    **strict_fingerprint=True（默认）：size/mtime/行列数/列名 hash 任一不符 → 抛
    RuntimeError 拒绝接续。** 理由：数据被换过还当同一批跑，前面所有匹配率与金额全部
    失效，这比"接续失败"严重得多。确认确实是同一批数据、只是 mtime 被碰过（另存、
    杀毒扫描、网盘同步）时，才显式传 False 放行 —— 放行的异常会如实打印出来。

    dfs: {'name': df}，重读后的表，用于恢复登记并核对行列数与列名 hash。
    DataFrame 不在档里：按 `data_sources[].口径` 重读重建后再调本函数校验。
    断点登记的每张表都必须在 dfs 中提供；缺表时拒绝接续。"""
    import json, os
    with open(path, encoding='utf-8') as f:
        ck = json.load(f)
    if ck.get('schema') != 'rt-checkpoint/1':
        raise ValueError(f'checkpoint schema 不认识: {ck.get("schema")!r}（期望 rt-checkpoint/1）')

    dfs = dfs or {}
    st = ck.get('state', {})
    table_names = st.get('tables', [])
    bad = []
    for s in ck.get('data_sources', []):
        fp0 = s.get('fingerprint') or {}
        name = s.get('name')
        p = fp0.get('path') or s.get('path')
        if not p or not os.path.exists(p):
            bad.append(f'{name}: 文件不存在 {p}')
            continue
        try:
            fp1 = _data_fingerprint(p, dfs.get(name))
        except OSError as e:
            bad.append(f'{name}: 取指纹失败 {type(e).__name__}: {e}')
            continue
        for k in ('size', 'mtime', 'rows', 'cols', 'cols_hash'):
            if k in fp0 and fp0.get(k) != fp1.get(k):
                bad.append(f'{name}.{k}: 档内 {fp0.get(k)} ≠ 现场 {fp1.get(k)}')
    missing_tables = [name for name in table_names if dfs.get(name) is None]
    if missing_tables:
        raise RuntimeError('缺少断点登记表的 DataFrame，拒绝接续：'
                           + ', '.join(missing_tables)
                           + '；请在 dfs 中提供全部重读后的表。'
                           + ('\n  ' + '\n  '.join(bad) if bad else ''))
    if bad and strict_fingerprint:
        raise RuntimeError('数据源指纹不符，**拒绝接续**（数据可能已被更换，续跑会得出'
                           '与原始数据无关的结论）：\n  ' + '\n  '.join(bad)
                           + '\n确认是同一批数据后传 strict_fingerprint=False 放行。')

    _STATE['tables'] = {name: dfs[name] for name in table_names}
    _STATE['ledger'] = list(st.get('ledger', []))
    _STATE['rounds'] = list(st.get('rounds', []))
    _STATE['qseq'] = int(st.get('qseq', 0))
    _STATE['seen'] = defaultdict(set, {k: set(v) for k, v in st.get('seen', {}).items()})
    _STATE['attn'] = defaultdict(list, {
        k: [{'sigs': set(x.get('sigs', [])), 'new': x.get('new', 0)} for x in v]
        for k, v in st.get('attn', {}).items()})

    cur_kid, old_kid = _kernel_id(), (ck.get('kernel_id') or '')
    summary = {'模式': ck.get('mode'), '工具箱版本': ck.get('toolkit_version'),
               '原落盘时间': ck.get('saved_at'), '原 kernel_id': ck.get('kernel_id'),
               'notebook': ck.get('notebook_path'),
               '账本条数': len(_STATE['ledger']), '轮次数': len(_STATE['rounds']),
               '已恢复登记的表': table_names,
               '数据源': [f"{s.get('name')}({_fp_label(s.get('fingerprint'))})"
                          for s in ck.get('data_sources', [])],
               '指纹异常': bad or '无 ✓',
               '内核核对': (f'换过内核：档内 {old_kid[:8]}… ≠ 当前 {cur_kid[:8]}…'
                             '（账本/指纹照常恢复；旧格凭据核验走 guard_journal'
                             '分段日志、不依赖本内核）'
                             if old_kid and old_kid != cur_kid else '一致 ✓'),
               '下一段计划': ck.get('next_plan', '')}
    print(f'断点已恢复 ← {os.path.abspath(path)}')
    for k, v in summary.items():
        print(f'  {k}: {v}')
    return summary


def guard_chain_verify(journal_path=None):
    """校验守护日志**哈希链**完整性。返回 (ok, 问题列表, 统计 dict)。

    逐条重算 rec_hash（对**去掉 rec_hash 后**的记录做 sort_keys JSON 再 sha256），并检查
    prev_hash 是否等于上一条的 rec_hash。任何删改、抽换、截断都会在这里断链 —— 这是
    "模型自己改日志来圆谎"这条路的封堵。

    旧格式记录（改造前生成，无 rec_hash）单独计为"不可验证段"，不算断裂，但**如实报出**：
    一段无法验证的日志本身就是需要解释的事，不能静默当成通过。"""
    import json, os
    g = _STATE.get('guard')
    path = journal_path or (g['state']['path'] if g else 'rt_guard_journal.jsonl')
    if not os.path.exists(path):
        print(f'守护日志缺失: {path}')
        return False, [f'日志缺失: {path}'], {}
    recs = []
    for ln, line in enumerate(open(path, encoding='utf-8'), 1):
        if not line.strip():
            continue
        try:
            recs.append((ln, json.loads(line)))
        except Exception as e:
            recs.append((ln, {'__parse_error__': f'{type(e).__name__}: {e}'}))
    bad, legacy, prev = [], 0, 'GENESIS'
    for ln, r in recs:
        if '__parse_error__' in r:
            bad.append(f'行{ln}: JSON 解析失败 —— {r["__parse_error__"]}')
            continue
        rh = r.get('rec_hash')
        if not rh:
            legacy += 1
            prev = 'GENESIS'   # 旧格式段之后重新起链（guard_start 的续链逻辑也是这样）
            continue
        body = {k: v for k, v in r.items() if k != 'rec_hash'}
        if _guard_h(json.dumps(body, ensure_ascii=False, sort_keys=True)) != rh:
            bad.append(f'行{ln} seq{r.get("seq")}: rec_hash 不匹配 —— 记录内容被改过')
        if r.get('prev_hash') != prev:
            bad.append(f'行{ln} seq{r.get("seq")}: prev_hash 断链（期望 {str(prev)[:12]}… '
                       f'实为 {str(r.get("prev_hash"))[:12]}…）—— 前面有记录被删除或抽换')
        prev = rh
    stat = {'总记录': len(recs), '可验证': len(recs) - legacy,
            '旧格式不可验证': legacy, '链头': prev, '异常条数': len(bad)}
    verifiable = len(recs) - legacy
    # 空转假绿灯防护（2026-09-10 实测）：历史任务第 1+2 段的 119 条记录全产生于哈希链机制
    # 上线前，「可验证=0、异常=0」时若仍报 ok=True 打「完整 ✓」，就是把"什么都没验"
    # 当成"验过了"—— 与 coverage_check 在空账本上恒过是同一类缺陷。本函数 docstring
    # 早已声明"一段无法验证的日志本身就是需要解释的事，不能静默当成通过"，这里让实现与声明一致。
    vacuous = verifiable == 0
    if vacuous:
        if len(recs) == 0:
            bad.append('日志为空（0 条记录）—— 没有任何执行被守护记录，哈希链无从校验。')
        else:
            bad.append(f'全部 {legacy} 条记录为旧格式（无 rec_hash），哈希链完整性**未被证明**'
                       f' —— 不是"完整"，是"无从校验"；须在交付说明里写明这段日志不可验证。')
    ok = not bad
    stat['空转'] = vacuous
    print('守护日志哈希链:',
          '**无可验证记录（完整性未被证明）**' if vacuous
          else ('完整 ✓' if ok else f'**{len(bad)} 处异常**'))
    for k, v in stat.items():
        print(f'  {k}: {v}')
    for x in bad[:20]:
        print('  !', x)
    if len(bad) > 20:
        print(f'  …（另有 {len(bad) - 20} 条未列）')
    return ok, bad, stat


def _cell_output_text(c):
    """把一个 code cell 的全部输出拍平成文本（供 token 溯源）。
    覆盖 stream(text) / execute_result 与 display_data(data 的 text|plain、markdown、html) /
    error(ename+evalue+traceback)。图这类二进制输出没有文本，自然不贡献 token。"""
    parts = []
    for o in (c.get('outputs', []) or []):
        ot = o.get('output_type')
        if ot == 'stream':
            t = o.get('text', '')
            parts.append(t if isinstance(t, str) else ''.join(t))
        elif ot == 'error':
            parts.append(str(o.get('ename', '')) + ' ' + str(o.get('evalue', '')))
            tb = o.get('traceback', []) or []
            parts.append('\n'.join(str(x) for x in tb))
        else:
            d = o.get('data', {}) or {}
            for k in ('text/plain', 'text/markdown', 'text/html', 'text/latex'):
                if k in d:
                    v = d[k]
                    parts.append(v if isinstance(v, str) else ''.join(v))
    return '\n'.join(parts)


def check_numbers_nb(nb, journal_path=None, require_credential=True):
    """数字须源于前置凭据格；rt_summary_sources 指定的摘要可引用后置格，但须校验源码、记录和完整链。"""
    import json, os
    cells = nb.cells if hasattr(nb, 'cells') else nb
    hashes, legacy = set(), True
    records = {}
    g = _STATE.get('guard')
    path = journal_path or (g['state']['path'] if g else None)
    if path and os.path.exists(path):
        for line in open(path, encoding='utf-8'):
            if not line.strip():
                continue
            try:
                r = json.loads(line)
            except Exception:
                continue
            if r.get('src_hash'):
                hashes.add(r['src_hash'])
                legacy = False
                if r.get('rec_hash'):
                    records[r['rec_hash']] = r

    referenced_outputs = {}
    if any('rt_summary_sources' in (c.get('metadata') or {}) for c in cells):
        chain_ok = bool(path and os.path.exists(path) and guard_chain_verify(path)[0])
        ids = [c.get('id') for c in cells]
        for c in cells:
            cid = c.get('id')
            if c.get('cell_type') != 'code' or not cid or ids.count(cid) != 1:
                continue
            cred = (c.get('metadata') or {}).get('guard') or {}
            record = records.get(cred.get('rec_hash')) or {}
            source_hash = _guard_h(_guard_norm(c.get('source', '')))
            valid = (chain_ok and c.get('execution_count') is not None
                     and source_hash == cred.get('src_hash') == record.get('src_hash'))
            referenced_outputs[cid] = (set(_tokens_strict(_cell_output_text(c))), valid)

    cred_out, all_out = set(), set()
    n_cred, n_nocred = 0, 0
    rows = []
    for i, c in enumerate(cells):
        ctype = c.get('cell_type') if isinstance(c, dict) else getattr(c, 'cell_type', None)
        if ctype == 'code':
            toks = set(_tokens_strict(_cell_output_text(c)))
            all_out |= toks
            md = (c.get('metadata', {}) or {}) if isinstance(c, dict) else \
                 (getattr(c, 'metadata', {}) or {})
            sh = (md.get('guard') or {}).get('src_hash')
            ok_cred = (not require_credential) or bool(hashes) and sh in hashes
            if ok_cred:
                cred_out |= toks
                n_cred += 1
            else:
                n_nocred += 1
            continue
        src = c.get('source', '') if isinstance(c, dict) else getattr(c, 'source', '')
        src = src if isinstance(src, str) else ''.join(src)
        allowed_out, seen_out = cred_out, all_out
        scope = '该 markdown 格之前的 code cell'
        metadata = c.get('metadata') or {}
        if 'rt_summary_sources' in metadata:
            allowed_out, seen_out = set(), set()
            scope = '显式引用的摘要证据格'
            refs = metadata['rt_summary_sources']
            for cid in refs if isinstance(refs, list) else []:
                toks, valid = referenced_outputs.get(cid, (set(), False)) if isinstance(cid, str) else (set(), False)
                seen_out |= toks
                if valid:
                    allowed_out |= toks
        for t in sorted(set(_tokens_strict(src))):
            if t in allowed_out:
                continue
            if t in seen_out:
                verdict = '源缺凭据'
                why = f'数字见于{scope}输出，但该格的执行凭据或哈希链无效'
            elif require_credential and legacy and not hashes:
                verdict = '无源'
                why = ('守护日志缺少可校验的 src_hash，无法验凭据；'
                       f'且该数字未出现在{scope}输出里')
            else:
                verdict = '无源'
                why = f'{scope}输出里找不到这个数字'
            rows.append({'数字': t, '首现格': i, '判定': verdict, '说明': why})
    rep = pd.DataFrame(rows, columns=['数字', '首现格', '判定', '说明'])
    if len(rep):
        rep = rep.drop_duplicates(subset=['数字'], keep='first').reset_index(drop=True)
    print(f'notebook 数字溯源：code 格 {n_cred + n_nocred} 个'
          f'（有凭据 {n_cred} / 缺凭据 {n_nocred}）')
    if len(rep):
        n1 = int((rep['判定'] == '无源').sum())
        n2 = int((rep['判定'] == '源缺凭据').sum())
        print(f'  **{len(rep)} 个数字无合格来源**（无源 {n1} / 源缺凭据 {n2}）')
        # disable_numparse：tabulate 默认会把数字-looking 的字符串重新格式化，
        # '5725069172.37' 会被渲染成 '5.72507e+09' —— 审计报告里出现科学计数法的金额
        # 不可接受（与工具箱"to_markdown 无科学计数法"的既有约定一致）。实测 2026-09-10。
        print(rep.head(40).to_markdown(index=False, disable_numparse=True))
        if len(rep) > 40:
            print(f'  …（另有 {len(rep) - 40} 个未列）')
    else:
        print('  通过：数字均可追溯到前置凭据格或显式引用的摘要证据格输出')
    return rep


# ------- notebook 紧凑读视图（v2.1.2，nb-cli AI-Optimized 思想移植：读视图而非写协议） -------
# 写协议不动（存量 231 格的格式必须兼容），动的是「回看」：agent / 父会话要核对
# notebook 结构时，用 nb_outline 每格一行——图与长输出只报类型+大小，内容永不进
# 上下文；确实要看哪格，再用 nb_cell_dump 按格索取。外部化=上下文安全。

def nb_outline(path_or_nb):
    """notebook 紧凑大纲：每格返回一行字符串（list[str]）。

    行格式：[索引] 类型 凭据 执行序 src字节数 输出摘要 首行内容。
    类型 md/CO；凭据 ✓g=带内核凭据 ·=code 格但无凭据（空=markdown）；
    输出摘要只给 类型:格式:大小（如 stream:312B / display_data:image/png:5.2kB /
    error:ValueError），**绝不返回输出内容**（base64 图、长表格都不可能从这进来）。
    接受 .ipynb 路径，或已 nbformat.read / 内存中构造的 nb 对象。"""
    import nbformat
    nb = path_or_nb if hasattr(path_or_nb, 'cells') else nbformat.read(path_or_nb, as_version=4)
    rows = []
    for i, c in enumerate(nb.cells):
        s = c.source or ''
        first = next((ln.strip() for ln in s.splitlines() if ln.strip()), '')
        outs = []
        for o in (c.get('outputs', []) or []):
            ot = o.get('output_type')
            if ot == 'stream':
                t = o.get('text', '')
                outs.append(f"stream:{len(t if isinstance(t, str) else ''.join(t))}B")
            elif ot == 'error':
                outs.append(f"error:{o.get('ename', '?')}")
            else:
                d = o.get('data') or {}
                kinds = ','.join(k.split('/', 1)[-1] for k in d if k != 'text/plain')
                n = max((len(v) for v in d.values() if isinstance(v, str)), default=0)
                outs.append(f"{ot}:{kinds or 'plain'}:{n}B")
        g = '✓g' if c.metadata.get('guard') else ('·' if c.cell_type == 'code' else '')
        seq = str(c.get('execution_count') or '-')
        rows.append(f'[{i:>3}] {c.cell_type[:2].upper():2s} {g:2s} #{seq:<4} '
                    f'src{len(s):>5}B {"|".join(outs) if outs else "—":<28.28} {first[:40]}')
    return rows


def nb_cell_dump(path_or_nb, i, part='src', max_chars=2500):
    """按格索取内容（nb_outline 看结构、本函数看细节）。

    part='src' 返回第 i 格源码（超出 max_chars 截断、结尾加 …）；
    part='out' 返回输出**文本**（复用 _cell_output_text：stream/文本类/error 都有），
    图仍只给 [image/png NNNNB] 标记——二进制本来就不该进上下文。"""
    import nbformat
    nb = path_or_nb if hasattr(path_or_nb, 'cells') else nbformat.read(path_or_nb, as_version=4)
    c = nb.cells[i]
    if part == 'src':
        t = c.source or ''
    elif part == 'out':
        marks = []
        for o in (c.get('outputs', []) or []):
            d = o.get('data') or {}
            for k, v in d.items():
                if k.startswith('image/') and isinstance(v, str):
                    marks.append(f'[{k} {len(v)}B base64，不入上下文]')
        t = (_cell_output_text(c) + (('\n' + '\n'.join(marks)) if marks else '')) if c.cell_type == 'code' else '(markdown 格无输出)'
    else:
        raise ValueError("part 只认 'src' 或 'out'")
    t = t.rstrip()
    return t if len(t) <= max_chars else t[:max_chars] + '\n…（截断，全长 ' + str(len(t)) + ' 字符）'


# ---------------- 多表关联与派生表（v2.1.3，2026-09-24 加） ----------------
#
# 为什么单独成节：v2.1.2 之前本工具箱 pd.merge 出现 0 次，收 ≥2 张表的函数只有
# roundtrip_detect 一个。多表交叉验证只能由调用方在 cell 里手写 join，而手写 join 恰恰
# 最容易错在三处且都**静默**：① 右表键不唯一 → 行数爆炸，比率类结论全部失真；
# ② 两表键 dtype 不一致（int64 vs object）→ merge 出 0 行且不报错，被当成"两表无关联"；
# ③ 未匹配的行直接消失 → 没人知道有多大一个洞。
# 外部实务把 ③ 说得更重：日记账要与科目表/用户主数据/HR 离职表/审批工作流日志/关账日历
# 六表关联，且**关联率本身就是发现**——"8% 手工凭证关联不上工作流 = 每个审批测试都有 8%
# 的洞，这个洞就是第一个发现"。所以本节把 join 从"能跑"提到"有纪律"。
#
# 六项强制纪律（join_tables 每次执行都打印证据，缺一项即视为未验证）：
#   ① 键完整性：两侧键列缺失/空值行数
#   ② 基数证实：调用方声明 1:1 / 1:N / N:1 / N:M，实测不符直接抛异常（预期 vs 实测）
#   ③ 行数爆炸：爆炸倍数 = 结果行数 / 左表行数，超 max_explosion 抛异常
#   ④ 未匹配率：左/右各多少行没配上、占比多少，未匹配行原样返回（洞要看得见）
#   ⑤ 双实现交叉验证：pd.merge vs 逐笔倒排索引法，行数与匹配数不一致即抛异常
#   ⑥ 口径声明：含税/汇率/单位/日期基准等写进 declare，随结果一起打印与返回


_NUMK = {'i', 'u', 'f'}


def _isnull(x):
    """安全的空值判断：pd.isna 对 list/dict 之类会返回数组，直接 if 会抛 ambiguous truth。"""
    try:
        r = pd.isna(x)
    except (TypeError, ValueError):
        return False
    return bool(r) if not hasattr(r, '__len__') else False


def _jkv(k):
    """复合键元组 → 单一字符串（\x1f 单元分隔符，业务编码里不会出现）。"""
    return '\x1f'.join(k) if isinstance(k, tuple) else k


def _key_modes(left, right, lcols, rcols):
    """为每个键列对决定规范化模式：'int' / 'num' / 'dt' / 'str'。

    为什么必须有这一步（实测，不是假想需求）：pandas 3.x **直接拒绝** int64 与 str
    列合并（ValueError: You are trying to merge on int64 and str columns），而"系统导出
    把编号存成文本、台账存成数值"是常态；就算版本宽容，数值 1 与文本 '1' 也会静默配不上。
    所以先定口径、再关联，并把定口径的过程如实报出——口径是关联结论的一部分。

    返回 (modes, dtype_clash, notes)。"""
    modes, clash, notes = [], [], []
    for lc, rc in zip(lcols, rcols):
        lk, rk = left[lc].dtype.kind, right[rc].dtype.kind
        if lk in _NUMK and rk in _NUMK:
            modes.append('int' if {lk, rk} <= {'i', 'u'} else 'num')
        elif lk in 'Mm' and rk in 'Mm':
            modes.append('dt')
        elif lk in _NUMK or rk in _NUMK:
            num_side, num_col = (left, lc) if lk in _NUMK else (right, rc)
            txt_side, txt_col = (right, rc) if lk in _NUMK else (left, lc)
            clash.append(f'{lc}({left[lc].dtype}) vs {rc}({right[rc].dtype})')
            raw = txt_side[txt_col]
            parsed = pd.to_numeric(raw.astype(str).str.strip(), errors='coerce')
            nn, ok = int(raw.notna().sum()), int(parsed.notna().sum())
            integ = (num_side[num_col].dtype.kind in 'iu' and nn > 0 and ok == nn
                     and bool(((parsed.dropna() % 1) == 0).all()))
            if nn and ok == nn:
                modes.append('int' if integ else 'num')
                notes.append(f'{lc}/{rc}: 文本侧 {ok}/{nn} 全部可解析为数值 → '
                             f'按{"整数" if integ else "数值"}关联')
            else:
                modes.append('str')
                notes.append(f'{lc}/{rc}: 文本侧仅 {ok}/{nn} 可解析为数值 → 退回按字符串关联'
                             f'（很可能配不上；先看未匹配率，再决定要不要清洗编号口径）')
        elif lk in 'Mm' or rk in 'Mm':
            clash.append(f'{lc}({left[lc].dtype}) vs {rc}({right[rc].dtype})')
            modes.append('str')
            notes.append(f'{lc}/{rc}: 一侧日期一侧非日期 → 按字符串关联'
                         f'（几乎必然配不上，先把两侧转成同一日期口径）')
        else:
            modes.append('str')
    return modes, clash, notes


def _jkey(df, cols, modes, side):
    """把键列规范化成可比较的字符串序列（复合键为元组）。

    三条口径纪律：
      · **空值/空串永不互配**：哨兵带 side 与行号（如 '\x00L3\x00'），左表第 3 行的空键
        不会跟右表第 3 行的空键配上——与 pandas 的 NaN≠NaN 合并语义一致。空键行另计并报出。
      · **整数不走 float**：身份证号/银行卡号常被存成 int64，18 位整数转 float 会丢精度、
        让不同号码撞成同一个键，所以 'int' 模式用 str(int(x))。
      · **不做**去前导零/大小写折叠——那是 align_ids 的职责，混在这里会让调用方
        搞不清到底按哪个口径关联的。
    返回 (keys, changed, empty)：changed = 因首尾空白被改写的非空值数，empty = 空键行数。"""
    parts, changed, empty = [], 0, 0
    for c, mode in zip(cols, modes):
        s = df[c]
        norm = []
        if mode in ('int', 'num'):
            v = pd.to_numeric(s, errors='coerce') if s.dtype.kind in _NUMK \
                else pd.to_numeric(s.astype(str).str.strip(), errors='coerce')
            for i, x in enumerate(v):
                if _isnull(x):
                    norm.append(f'\x00{side}{i}\x00')
                    empty += 1
                elif mode == 'int':
                    try:
                        norm.append(str(int(x)))
                    except (ValueError, OverflowError):
                        norm.append(repr(float(x)))
                else:
                    norm.append(repr(float(x)))
        elif mode == 'dt':
            v = pd.to_datetime(s, errors='coerce')
            for i, x in enumerate(v):
                if _isnull(x):
                    norm.append(f'\x00{side}{i}\x00')
                    empty += 1
                else:
                    norm.append(str(int(x.value)))
        else:
            for i, x in enumerate(s):
                if _isnull(x):
                    norm.append(f'\x00{side}{i}\x00')
                    empty += 1
                    continue
                t = str(x).strip()
                if t != str(x):
                    changed += 1
                if t == '':
                    norm.append(f'\x00{side}{i}\x00')
                    empty += 1
                else:
                    norm.append(t)
        parts.append(norm)
    if len(parts) == 1:
        return parts[0], changed, empty
    return [tuple(p) for p in zip(*parts)], changed, empty


def _join_manual(lkeys, rkeys, how):
    """双实现的第二路：逐笔倒排索引法，完全不用 pd.merge。

    返回 (配对列表[(左位置 or None, 右位置 or None)], 左表配上号的行数)。
    与 pd.merge(indicator=True) 的结果逐项比对，不一致即抛异常——这是本工具箱
    对所有匹配计数的既有纪律（见 split_match / roundtrip_detect）。"""
    from collections import defaultdict
    ridx = defaultdict(list)
    for pos, k in enumerate(rkeys):
        ridx[k].append(pos)
    lidx = defaultdict(list)
    for pos, k in enumerate(lkeys):
        lidx[k].append(pos)
    pairs = []
    matched_l = 0
    for lpos, k in enumerate(lkeys):
        hits = ridx.get(k)
        if hits:
            matched_l += 1
            for rp in hits:
                pairs.append((lpos, rp))
        elif how in ('left', 'outer'):
            pairs.append((lpos, None))
    if how in ('right', 'outer'):
        for rpos, k in enumerate(rkeys):
            if not lidx.get(k):
                pairs.append((None, rpos))
    return pairs, matched_l


def join_tables(left, right, on=None, left_on=None, right_on=None, how='left',
                name=None, declare=None, expect_cardinality=None,
                max_explosion=None, save_csv=None, register=True,
                cross_check=True, quiet=False):
    """两表关联建派生表，带六项强制纪律。返回 dict，不返回裸 DataFrame。

    参数
      on / (left_on, right_on)：键列，可以是单列名或列名列表（复合键）
      how：left / right / inner / outer（同 pd.merge）
      expect_cardinality：'1:1' / '1:N' / 'N:1' / 'N:M'。**建议必填**——填了就会被证实
        或证否，不填只报告不拦。审计里"我以为是一对一"是最贵的假设。
      max_explosion：结果行数 / 左表行数 的上限，超了抛异常（N:M 笛卡尔爆炸的护栏）
      declare：口径声明 dict，如 {'金额口径':'不含税','汇率':'当期平均','日期基准':'过账日'}
      save_csv：给了就把派生表落盘（同时生成数据源指纹，可进断点）
      register：默认 True，派生表自动 register_table → 进覆盖矩阵与 checkpoint 的 tables 清单
      cross_check：默认 True，关掉就等于放弃双实现保护（只有在性能确实撑不住时才关，且要写明）

    返回 dict(表, 基数, 声明基数, 基数是否证实, 行数, 左行数, 右行数, 爆炸倍数,
              左未匹配, 左未匹配占比%, 右未匹配, 右未匹配占比%, 匹配键数,
              左键空值行, 右键空值行, 键类型不一致, 规范化改动值数,
              双实现, 口径声明, 派生表名, 未匹配_左, 未匹配_右, 指纹, 输出列数)
    """
    if on is not None:
        lcols = [on] if isinstance(on, str) else list(on)
        rcols = lcols
    else:
        if left_on is None or right_on is None:
            raise ValueError('必须给 on，或同时给 left_on 与 right_on')
        lcols = [left_on] if isinstance(left_on, str) else list(left_on)
        rcols = [right_on] if isinstance(right_on, str) else list(right_on)
    if len(lcols) != len(rcols):
        raise ValueError(f'左右键列数不等：{lcols} vs {rcols}')
    for c, dfx, tag in [(c, left, '左') for c in lcols] + [(c, right, '右') for c in rcols]:
        if c not in dfx.columns:
            raise KeyError(f'{tag}表没有键列 {c!r}（现有列 {list(dfx.columns)[:12]}…）')
    if how not in ('left', 'right', 'inner', 'outer'):
        raise ValueError(f'how 只能是 left/right/inner/outer，收到 {how!r}')

    # ── ① 键完整性 + dtype 一致性 ──
    lnull = int(sum(left[c].isna().sum() for c in lcols))
    rnull = int(sum(right[c].isna().sum() for c in rcols))
    modes, dtype_clash, mode_notes = _key_modes(left, right, lcols, rcols)
    lkeys, lchg, lemp = _jkey(left, lcols, modes, 'L')
    rkeys, rchg, remp = _jkey(right, rcols, modes, 'R')

    # ── ② 基数实测 ──
    lunq = len(set(lkeys))
    runq = len(set(rkeys))
    ldup = len(lkeys) - lunq
    rdup = len(rkeys) - runq
    card = ('N:M' if ldup and rdup else 'N:1' if ldup else
            '1:N' if rdup else '1:1')
    card_ok = None
    if expect_cardinality:
        if expect_cardinality not in ('1:1', '1:N', 'N:1', 'N:M'):
            raise ValueError(f'expect_cardinality 只能是 1:1/1:N/N:1/N:M，收到 {expect_cardinality!r}')
        card_ok = (expect_cardinality == card)
        if not card_ok:
            raise ValueError(
                f'基数与声明不符：声明 {expect_cardinality}，实测 {card}'
                f'（左键重复 {ldup} 行 / 右键重复 {rdup} 行）。'
                f'要么声明错了，要么关联键选错了——两种都不能直接往下算比率。')

    # ── 主关联（第一实现）──
    # merge 吃的是**规范化后的临时键列**，不是原始列。两个理由：
    #   ① pandas 3.x 拒绝 int64 与 str 合并（实测 ValueError），而"一侧文本一侧数值"是常态；
    #   ② 让 pandas 与倒排索引法吃同一份键，双实现才是同口径比对——否则首尾空白这类差异
    #      会被报成"双实现不一致"，那是假警报，会教人忽略真警报。
    _K = '__rt_join_key__'
    if _K in left.columns or _K in right.columns:
        raise KeyError(f'数据里已有列名 {_K}，改名后再关联')
    l2 = left.assign(**{_K: [_jkv(k) for k in lkeys]})
    r2 = right.assign(**{_K: [_jkv(k) for k in rkeys]})
    merged = pd.merge(l2, r2, on=_K, how=how, suffixes=('', '_r'),
                      indicator=True).drop(columns=[_K])
    if lcols == rcols:
        # 同名键列要**合并（coalesce）**，不是丢掉右侧副本。outer/right 关联时，右表独有行
        # 的键值只存在于 '<c>_r'，直接 drop 会让"有付款、台账里查无此合同"这条**最值得追的
        # 行**键值变成 nan —— 查无可查。按 pd.merge(on=...) 的语义：左有取左、左空取右。
        for c in lcols:
            cr = f'{c}_r'
            if cr in merged.columns:
                merged[c] = merged[c].where(merged[c].notna(), merged[cr])
        merged = merged.drop(columns=[f'{c}_r' for c in lcols if f'{c}_r' in merged.columns])
    n_out = len(merged)
    exp_factor = round(n_out / len(left), 3) if len(left) else float('nan')
    if max_explosion is not None and len(left) and exp_factor > max_explosion:
        raise ValueError(
            f'行数爆炸：{len(left)} 行左表关联出 {n_out} 行（{exp_factor} 倍 > 上限 {max_explosion}）。'
            f'实测基数 {card}。N:M 关联必须先聚合到唯一键再 join，否则比率全部失真。')

    # ── ⑤ 双实现交叉验证（第二实现：逐笔倒排索引） ──
    cross = '未做（cross_check=False）'
    if cross_check:
        pairs, matched_l = _join_manual(lkeys, rkeys, how)
        m = merged['_merge']
        merge_both = int((m == 'both').sum())
        merge_lo = int((m == 'left_only').sum())
        merge_ro = int((m == 'right_only').sum())
        man_both = sum(1 for a, b in pairs if a is not None and b is not None)
        man_lo = sum(1 for a, b in pairs if a is not None and b is None)
        man_ro = sum(1 for a, b in pairs if a is None and b is not None)
        # 真独立比对：pandas 认定的 both 行，其**左键多重集**必须与倒排索引配出的左键多重集
        # 完全相同。（不能拿 matched_l 跟"由 lkeys/rkeys 重算的左表匹配数"比 —— 那是同义反复，
        #  两边同源，永远相等，等于没验。多重集比对才真正检验 pandas 配了哪些行。）
        from collections import Counter as _Ctr
        man_lmultiset = _Ctr(_jkv(lkeys[a]) for a, b in pairs
                             if a is not None and b is not None)
        mg_both = merged[merged['_merge'] == 'both']
        # 空键永不进 both（哨兵带 side，两侧不可能相等），所以这里重算不会引入哨兵差异
        pd_lmultiset = _Ctr(_jkv(k) for k in _jkey(mg_both, lcols, modes, 'L')[0]) \
            if len(mg_both) else _Ctr()
        if (len(pairs) != merge_both + merge_lo + merge_ro
                or man_both != merge_both or man_lo != merge_lo or man_ro != merge_ro
                or man_lmultiset != pd_lmultiset):
            raise AssertionError(
                f'双实现不一致：倒排索引 {len(pairs)} 行(both {man_both}/left_only {man_lo}/'
                f'right_only {man_ro}) vs pd.merge {merge_both + merge_lo + merge_ro} 行'
                f'(both {merge_both}/left_only {merge_lo}/right_only {merge_ro})；'
                f'左键多重集 {"一致" if man_lmultiset == pd_lmultiset else "不一致"}。'
                f'禁止取其一继续——先查键规范化与重复键。')
        cross = f'一致 ✓（{len(pairs)} 行，both {man_both} / left_only {man_lo} / right_only {man_ro}）'

    # ── ④ 未匹配率（洞要看得见） ──
    m = merged['_merge']
    l_un = int((m == 'left_only').sum())
    r_un = int((m == 'right_only').sum())
    matched_keys = len({k for k in lkeys if k in set(rkeys)})
    un_l = merged[merged['_merge'] == 'left_only'].drop(columns=['_merge']) if l_un else left.iloc[:0]
    un_r = merged[merged['_merge'] == 'right_only'].drop(columns=['_merge']) if r_un else right.iloc[:0]
    out = merged.drop(columns=['_merge'])

    fp = None
    if save_csv:
        out.to_csv(save_csv, index=False, encoding='utf-8-sig')
        fp = _data_fingerprint(save_csv, out)
    if register and name:
        register_table(name, out)
        _STATE['seen'][name]      # 建覆盖矩阵键（派生表同样"必须被完整观察"）

    res = {'表': out, '基数': card, '声明基数': expect_cardinality,
           '基数是否证实': {True: '证实 ✓', False: '证否（已抛异常）', None: '未声明'}[card_ok],
           '行数': n_out, '左行数': len(left), '右行数': len(right), '爆炸倍数': exp_factor,
           '左未匹配': l_un, '左未匹配占比%': round(100 * l_un / len(left), 2) if len(left) else None,
           '右未匹配': r_un, '右未匹配占比%': round(100 * r_un / len(right), 2) if len(right) else None,
           '匹配键数': matched_keys, '左键空值行': lnull, '右键空值行': rnull,
           '键类型不一致': dtype_clash or '无', '键规范化策略': mode_notes or '两侧同型，未做转换',
           '键模式': modes, '规范化改动值数': lchg + rchg,
           '左键空串行': lemp, '右键空串行': remp,
           '双实现': cross, '口径声明': declare or {}, '派生表名': name,
           '未匹配_左': un_l, '未匹配_右': un_r, '指纹': fp, '输出列数': out.shape[1]}

    if not quiet:
        print(f'══ join_tables：{name or "(未命名)"} ══')
        print(f'  关联键   : 左 {lcols} ↔ 右 {rcols}   how={how}')
        print(f'  ① 键完整性: 左键空值 {lnull} 行 / 右键空值 {rnull} 行'
              f'（规范化后空键 左 {lemp} / 右 {remp}，空键之间永不互配）'
              + ('   ⚠ 空值键无法参与关联，这些行本身就是缺口' if lnull or rnull else ''))
        print(f'  键类型   : {res["键类型不一致"]}'
              + ('   ⚠ 类型不一致是"静默 0 匹配"头号成因' if dtype_clash else ''))
        for _n in (mode_notes if isinstance(mode_notes, list) else [mode_notes]):
            if _n and _n != '两侧同型，未做转换':
                print(f'     口径处理: {_n}')
        print(f'  ② 基数   : 实测 {card}｜声明 {expect_cardinality or "(未声明)"} → {res["基数是否证实"]}'
              f'（左键重复 {ldup} 行 / 右键重复 {rdup} 行）')
        print(f'  ③ 行数   : 左 {len(left)} × 右 {len(right)} → {n_out} 行'
              f'（爆炸倍数 {exp_factor}，上限 {max_explosion or "未设"}），输出 {out.shape[1]} 列')
        print(f'  ④ 未匹配 : 左 {l_un} 行（{res["左未匹配占比%"]}%）/ 右 {r_un} 行'
              f'（{res["右未匹配占比%"]}%）｜匹配键 {matched_keys} 个'
              + ('   ⚠ 未匹配不是噪音，是洞：先看它是不是发现' if l_un or r_un else ''))
        print(f'  ⑤ 双实现 : {cross}')
        print(f'  ⑥ 口径   : {declare or "(未声明 —— 含税/汇率/单位/日期基准都没说清，比率不可比)"}')
        if save_csv:
            print(f'  落盘     : {save_csv}（{len(out)} 行）｜指纹 size={fp["size"]} rows={fp["rows"]}')
        if register and name:
            print(f'  注册     : {name} 已进 tables/覆盖矩阵（断点与核对纪律同样管它）')
    return res


def _mask_pii(v, keep_head=4, keep_tail=2):
    """敏感值掩码：身份证/手机号/银行卡/账号一律掩码后才准出现在输出里。

    与 token 纪律同源——底稿、HTML、回报都可能外发，明文个人信息不能落盘。
    需要原值时在内核里按行号回查，不要把它打印出来。"""
    s = str(v)
    if len(s) <= keep_head + keep_tail:
        return s[0] + '*' * (len(s) - 1) if len(s) > 1 else '*'
    return s[:keep_head] + '*' * (len(s) - keep_head - keep_tail) + s[-keep_tail:]


_ID_HINT = ('身份证', '证件号', '社会信用', '统一社会', '税号', '手机', '电话', '联系方式',
            '银行卡', '卡号', '账号', '账户', '邮箱', 'mail', 'phone', 'mobile', 'id_no',
            'idcard', 'tax', 'bank', '姓名', '法人', '负责人', '联系人', '地址', '住址')


def id_collision(tables, id_cols=None, min_overlap=1, top=30, mask=True, quiet=False):
    """跨表身份撞库：同一自然人/主体标识在多张表里同时出现 → 关联关系与利益输送疑点。

    tables = {表名: DataFrame}（与 discover_links 同一约定）。不指定 id_cols 时按列名
    关键词自动挑候选（身份证/电话/银行卡/账号/姓名/法人/地址…）。

    与 discover_links 的分工：那个找"哪两列可能能关联"（结构层），这个找"哪些具体的人/
    主体跨表重合"（实体层）。建筑央企招标采购审计的经典模型就是这个：
    分包商联系人表.现场负责人身份证号 = 员工信息表.身份证号 → 利益输送疑点表。

    **输出里的标识值一律掩码**（mask=True 默认）：底稿与 HTML 会外发，明文身份证/手机号
    不能落盘。要原值就在内核里按 (表,列,掩码值) 回查。

    返回 DataFrame(表A, 列A, 表B, 列B, 共同值数, A侧行数, B侧行数, 示例值_已掩码)
    另返回 dict(明细, 候选列)：明细是逐个共同值的展开表，供下钻。
    """
    if not isinstance(tables, dict) or len(tables) < 2:
        raise ValueError('id_collision 需要 {表名: DataFrame} 且至少两张表')
    cands = {}
    for tn, df in tables.items():
        if id_cols:
            cs = [c for c in (id_cols if isinstance(id_cols, (list, tuple)) else [id_cols])
                  if c in df.columns]
        else:
            cs = [c for c in df.columns
                  if any(k in str(c).lower() or k in str(c) for k in _ID_HINT)]
        cands[tn] = cs
    if not any(cands.values()):
        raise ValueError(f'没挑到候选标识列（id_cols=None 时按关键词猜）。各表列：'
                         + '; '.join(f'{k}={list(v.columns)[:8]}' for k, v in tables.items()))

    rows, detail = [], []
    names = list(tables)
    for ia in range(len(names)):
        for ib in range(ia + 1, len(names)):
            na, nb = names[ia], names[ib]
            for ca in cands[na]:
                for cb in cands[nb]:
                    sa = tables[na][ca].dropna().astype(str).str.strip()
                    sb = tables[nb][cb].dropna().astype(str).str.strip()
                    sa = sa[sa != '']
                    sb = sb[sb != '']
                    common = sorted(set(sa) & set(sb))
                    if len(common) < min_overlap:
                        continue
                    rows.append({'表A': na, '列A': ca, '表B': nb, '列B': cb,
                                 '共同值数': len(common), 'A侧行数': int(sa.isin(common).sum()),
                                 'B侧行数': int(sb.isin(common).sum()),
                                 '示例值_已掩码': '; '.join(
                                     _mask_pii(v) if mask else v for v in common[:3])})
                    for v in common[:top]:
                        detail.append({'表A': na, '列A': ca, '值_已掩码': _mask_pii(v) if mask else v,
                                       'A侧笔数': int((sa == v).sum()),
                                       '表B': nb, '列B': cb, 'B侧笔数': int((sb == v).sum())})
    out = pd.DataFrame(rows)
    if len(out):
        out = out.sort_values('共同值数', ascending=False).reset_index(drop=True)
    det = pd.DataFrame(detail)
    if not quiet:
        print(f'══ id_collision：{len(names)} 张表两两撞库 ══')
        print(f'  候选标识列: ' + '; '.join(f'{k}={v}' for k, v in cands.items() if v))
        print(f'  撞中 {len(out)} 组（共同值 ≥{min_overlap}）；掩码={mask}')
        if len(out):
            # disable_numparse：掩码后的标识值（如 1101**********12）与编号不得被
            # tabulate 重排成数字格式，否则掩码位数与前导零都会失真（同 check_numbers_nb 的理由）
            print(out.head(top).to_markdown(index=False, disable_numparse=True))
        else:
            print('  无跨表重合标识。⚠ 这不等于"无关联关系"——先确认候选列挑对了、'
                  '口径一致（如身份证有无空格/大小写、手机号有无区号前缀）。')
    return {'撞库结果': out, '明细': det, '候选列': cands}


def gap_detect(df, col, name=None, prefix_col=None, quiet=False):
    """编号断号检测：凭证号/发票号/合同号/支票号在 [min, max] 区间内缺了哪些号。

    纪律：**断号只有在"编号应当连续"的假设下才是发现**，所以本函数强制打印这个假设，
    并要求调用方在 markdown 里对它表态（很多系统按年度/按类型分段编号，天然有缺口）。
    多前缀/多类别混在一列时用 prefix_col 分组分别检测，否则跨段会报出大量假断号。

    返回 dict(列, 区间, 应有号数, 实有号数, 断号数, 断号率%, 断号区间压缩, 断号清单, 假设)
    """
    if col not in df.columns:
        raise KeyError(f'没有列 {col!r}')
    s = df[col].dropna()
    grp = df.loc[s.index, prefix_col].astype(str) if prefix_col and prefix_col in df.columns else None

    def _one(series):
        nums = pd.to_numeric(series.astype(str).str.extract(r'(\d+)', expand=False),
                             errors='coerce').dropna()
        if len(nums) < 2:
            return None
        lo, hi = int(nums.min()), int(nums.max())
        have = set(int(x) for x in nums)
        missing = sorted(set(range(lo, hi + 1)) - have)
        # 压缩成区间，避免几千个断号刷屏
        spans, st = [], None
        for i, v in enumerate(missing):
            if st is None:
                st = v
            if i == len(missing) - 1 or missing[i + 1] != v + 1:
                spans.append(f'{st}' if st == v else f'{st}-{missing[i]}')
                st = None
        return {'区间': f'{lo}~{hi}', '应有号数': hi - lo + 1, '实有号数': len(have),
                '断号数': len(missing),
                '断号率%': round(100 * len(missing) / (hi - lo + 1), 2) if hi >= lo else None,
                '断号区间压缩': spans[:40], '断号清单': missing[:200]}

    res = {'列': col, '假设': '编号在同一序列内应当连续（多前缀/多年度/多类型必须用 prefix_col 分组，'
                             '否则报出的是假断号）—— 这个假设必须在 markdown 里表态'}
    if grp is not None:
        parts = {}
        for g, sub in s.groupby(grp):
            r = _one(sub)
            if r:
                parts[str(g)] = r
        res['分组'] = parts
        res['断号数'] = sum(p['断号数'] for p in parts.values())
    else:
        r = _one(s)
        if r is None:
            raise ValueError(f'列 {col!r} 抽不出至少 2 个数字，无法做断号检测')
        res.update(r)
    if not quiet:
        print(f'══ gap_detect：{name or ""} {col} ══')
        print(f'  假设: {res["假设"]}')
        if '分组' in res:
            for g, p in res['分组'].items():
                print(f'  [{g}] {p["区间"]} 应有 {p["应有号数"]} 实有 {p["实有号数"]} '
                      f'断 {p["断号数"]}（{p["断号率%"]}%）: {", ".join(p["断号区间压缩"][:8])}')
        else:
            print(f'  {res["区间"]} 应有 {res["应有号数"]} 实有 {res["实有号数"]} '
                  f'断号 {res["断号数"]}（{res["断号率%"]}%）')
            print(f'  断号区间: {", ".join(res["断号区间压缩"][:12]) or "无"}')
    return res


def stratify(df, col, amount_col=None, q=4, bins=None, labels=None, quiet=False):
    """分层：按数值列切层，给出每层行数/行占比/金额合计/金额占比/累计金额占比。

    两个用途：① 抽样设计（CSA 1314 的分层与金额加权选样，高层全查、低层抽样）；
    ② 集中度（累计金额占比就是帕累托，"前 20% 的供应商占 80% 金额"这类结论由此来）。
    bins 给了就用固定边界（如审批阈值），否则按分位数 q 等分。
    **labels 建议随 bins 一起给**：固定边界常含极端哨兵（如 -1e12），不设层名会渲染成
    `(-1000000000000.001, 0.0]` 这种进不了底稿的标签；层名应当是业务语言
    （"未超付 / 超付≤50万 / 超付>50万"）。个数与层数不符直接抛，不静默错位。

    返回 DataFrame(层, 下限, 上限, 行数, 行占比%, 金额合计, 金额占比%, 累计金额占比%)
    """
    if col not in df.columns:
        raise KeyError(f'没有列 {col!r}')
    s = pd.to_numeric(df[col], errors='coerce')
    if s.notna().sum() == 0:
        raise ValueError(f'列 {col!r} 没有可用数值')
    if labels is not None:
        labels = list(labels)
    if bins is not None:
        edges = list(bins)
        n_int = len(edges) - 1
        # 必须在 pd.cut **之前**校验：pandas 自己也会因个数不符抛错，但那时抛出的是它的
        # 通用消息，看不出"层数 = len(bins) - 1"这条口径；层名错位比报错更危险，故先拦。
        if labels is not None and len(labels) != n_int:
            raise ValueError(f'labels 个数 {len(labels)} 与 bins 切出的层数 {n_int} 不符'
                             f'（层数 = len(bins) - 1）；错位比报错更危险，故直接拦')
        cat = pd.cut(s, bins=edges, include_lowest=True, labels=labels)
    else:
        # qcut 实际层数可能因重复分位点被 drop 而少于 q，那种错位交给 pandas 抛
        cat = pd.qcut(s, q=q, duplicates='drop', labels=labels)
    if amount_col:
        if amount_col not in df.columns:
            raise KeyError(f'没有金额列 {amount_col!r}')
        amt = pd.to_numeric(df[amount_col], errors='coerce').abs()
    else:
        amt = pd.Series(1.0, index=df.index)
    g = pd.DataFrame({'层': cat, 'amt': amt}).groupby('层', observed=False)
    out = g.agg(行数=('amt', 'size'), 金额合计=('amt', 'sum')).reset_index()
    out['层'] = out['层'].astype(str)
    tot_n, tot_a = int(out['行数'].sum()), float(out['金额合计'].sum())
    # 先算未舍入占比 → cumsum → 最后一起 round。反过来（先 round 再 cumsum）实测末行
    # 会是 100.01，底稿里"累计不等于 100%"必然被人问，所以顺序不能反。
    pct_n = (100 * out['行数'] / tot_n) if tot_n else out['行数'] * 0.0
    pct_a = (100 * out['金额合计'] / tot_a) if tot_a else out['金额合计'] * 0.0
    out['累计金额占比%'] = pct_a.cumsum().round(2)
    out['行占比%'] = pct_n.round(2)
    out['金额占比%'] = pct_a.round(2)
    out['金额合计'] = out['金额合计'].round(2)
    if not quiet:
        print(f'══ stratify：按 {col} 分 {len(out)} 层'
              f'{"（金额列 " + amount_col + "）" if amount_col else "（未给金额列，按行数计）"} ══')
        print(f'  口径: 金额取绝对值合计（负值行不改层归属）；总计 行数 {tot_n} / 金额 {tot_a:,.2f}')
        print(out.to_markdown(index=False, floatfmt=',.2f'))   # 铁律 5：禁科学计数法
    return out


def aging(df, date_col, amount_col=None, ref_date=None,
          buckets=(30, 60, 90, 180, 365), quiet=False):
    """账龄：按参考日到业务日的天数分档，给出每档笔数/金额/占比 + 加权平均账龄。

    **ref_date 必须显式**：默认取数据内最大日期（不是"今天"），并在输出里写明用了哪个
    参考日——审计期间结束后跑分析，用 today 会把所有账龄整体拉长，结论直接错。
    日期解析失败（pandas 3.x 对混合时区文本列即使用 errors='coerce' 也会抛
    ValueError）时按既有纪律 try/except 返回全 NaT 并如实报告，不静默换口径。

    返回 DataFrame(账龄段, 笔数, 笔数占比%, 金额合计, 金额占比%) + dict 里的加权平均账龄
    """
    for c in (date_col, amount_col):
        if c and c not in df.columns:
            raise KeyError(f'没有列 {c!r}')
    try:
        d = pd.to_datetime(df[date_col], errors='coerce')
    except (ValueError, TypeError) as e:
        print(f'  ⚠ 日期解析失败（{type(e).__name__}: {str(e)[:80]}）→ 全 NaT，'
              f'不得据此下账龄结论；先查混合时区/多格式/文本日期')
        d = pd.Series([pd.NaT] * len(df), index=df.index)
    if ref_date is None:
        ref = d.max()
        ref_src = f'数据内最大日期（{ref}）—— 不是 today'
    else:
        ref = pd.to_datetime(ref_date)
        ref_src = f'调用方指定 {ref.date()}'
    days = (ref - d).dt.days
    amt = pd.to_numeric(df[amount_col], errors='coerce').abs() if amount_col \
        else pd.Series(1.0, index=df.index)
    lab = [f'≤{buckets[0]}天'] + [f'{buckets[i - 1]}-{buckets[i]}天' for i in range(1, len(buckets))] \
        + [f'>{buckets[-1]}天']
    cat = pd.cut(days, bins=[-1] + list(buckets) + [float('inf')], labels=lab)
    g = pd.DataFrame({'段': cat, 'amt': amt, 'd': days}).groupby('段', observed=False)
    out = g.agg(笔数=('amt', 'size'), 金额合计=('amt', 'sum')).reset_index()
    out['段'] = out['段'].astype(str)
    tn, ta = int(out['笔数'].sum()), float(out['金额合计'].sum())
    out['笔数占比%'] = (100 * out['笔数'] / tn).round(2) if tn else 0.0
    out['金额占比%'] = (100 * out['金额合计'] / ta).round(2) if ta else 0.0
    out['金额合计'] = out['金额合计'].round(2)
    out = out.rename(columns={'段': '账龄段'})
    wavg = float((days.dropna() * amt.loc[days.dropna().index]).sum() / amt.loc[days.dropna().index].sum()) \
        if days.notna().any() and amt.loc[days.dropna().index].sum() else None
    if not quiet:
        print(f'══ aging：{date_col}' + (f' / 金额 {amount_col}' if amount_col else '') + ' ══')
        print(f'  参考日: {ref_src}｜日期缺失 {int(d.isna().sum())} 行（不进任何档，如实报出）')
        print(out.to_markdown(index=False, floatfmt=',.2f'))   # 铁律 5：禁科学计数法
        if wavg is not None:
            print(f'  金额加权平均账龄: {wavg:,.1f} 天')
    return {'表': out, '参考日': str(ref), '参考日来源': ref_src,
            '加权平均账龄': wavg, '日期缺失行': int(d.isna().sum())}


# ═══════════════════════════ JE 凭证测试族（v2.1.4）═══════════════════════════
# 外部原文：25 个测试分四大家族（时序 / 金额 / 科目 / 过账人与审批）+ 复合评分模型。
# 本地另加 U7 审核人缺失（中文序时账"审核人"为空是常见控制缺陷，外部清单无此项）与
# C5 冻结主体变体。评分模型刻意做得简单：能向审计委员会解释、能被外审重算。
# **输出只是疑点/线索，定性一律归人（G4）**——与疑点账本口径一致。

# ================= JE 凭证测试族（v2.1.4） =================
# 定位（与 scan_anomalies 一致，不可越界）：本族输出的是**疑点线索与检查优先级**，
# 不是审计结论、不是定性。ISA 240 要求的是"测试分录的适当性"，适当性只能由人查
# 原始凭证后判定。任何命中只回答"该看哪一张凭证"，不回答"这张凭证有问题"。
#
# 三条本族特有的纪律（都是外部原文点名的常见错误）：
#   ① **手工与自动必须分离**。自动分录量极大，混跑会让自动量把人工异常淹掉、
#      也会让"罕见"失去意义。未声明 manual_types 时本族照跑，但把这条当口径缺陷打印。
#   ② **缺字段就如实报缺，不许猜**。T4 非工作时间需时分秒（历史项目三套日期全是 00:00:00）
#      → 报 ✗；U3 需权限表、U4 需 HR 离职表、T7 需指标定义、A2/A6 需审批线
#      → 没给就报 ✗。宁可少跑五个测试，不可用代理变量冒充覆盖。
#   ③ **阈值必须有来源**。审批线、重要性水平、关账日历都不能由分析者臆造。
#      没给 → 金额乘数一律 1.0 并打印"大额定性缺失"。少数用到数据自身分位数的地方
#      （如 C6 的金额过滤）一律显式标注"数据自身中位数，非重要性水平"。

_JE_OK, _JE_NONE, _JE_DEG, _JE_NA = '✓命中', '○已跑未命中', '⊘降级', '✗不可做'
_JE_RAN = (_JE_OK, _JE_NONE, _JE_DEG)      # 计入"可得满分"的状态；✗ 不计

# 列角色 → (候选模式列表, 选取策略)。每个模式统一为 (包含词元组, 排除词元组)，
# 按优先级从特殊到一般；先命中的角色会把该列移出候选池，防止「科目描述」被摘要
# 角色抢走、「借方数量」被借方金额抢走。策略 'nonnull' 用于同名多候选的角色
# （对手方在采购台账里是供应商、在收入台账里是客户，按列序猜必然猜错）——
# 改为取非空值最多的那列，并把落选候选一并打印出来供人核对。
_JE_ROLE_PATS = [
    ('post_date',  [(('过帐日期', '过账日期', '记账日期', 'posting_date', 'post_date', 'budat'), ()),
                    (('过账', '过帐'), ('期间',))], 'first'),
    ('doc_date',   [(('凭证日期', '单据日期', '业务日期', 'document_date', 'doc_date', 'bldat'), ())], 'first'),
    ('appr_date',  [(('审核日期', '审批日期', '复核日期', 'approval_date', 'approved_on'), ())], 'first'),
    ('entry_date', [(('录入日期', '制单日期', '输入日期', 'entry_date', 'created_on', 'cpudt'), ())], 'first'),
    ('entry_ts',   [(('录入时间', '制单时间', '创建时间', '时间戳', 'timestamp', 'ctime'), ())], 'first'),
    ('rev_doc',    [(('冲销凭证', '冲销号', '冲账', 'reversal', 'reversed', 'stblg'), ())], 'first'),
    ('doc_no',     [(('凭证编号', '凭证号', '单据编号', 'document_number', 'doc_no', 'belnr',
                      'journal_id', 'journal id', 'journal entry id'), ())], 'first'),
    ('doc_type',   [(('凭证类型', '单据类型', '凭证种类', 'document_type', 'doc_type', 'blart',
                      'journal_type', 'source_type', '来源类型'), ())], 'first'),
    ('poster',     [(('制单人', '录入人', '填制人', '制单员', '制作者', 'entered_by', 'created_by',
                      'poster', 'prepared_by'), ())], 'first'),
    ('approver',   [(('审核人', '审批人', '复核人', 'approved_by', 'approver', 'reviewer'), ())], 'first'),
    ('booker',     [(('记账人', '过账人', 'posted_by', 'booked_by'), ())], 'first'),
    ('acct',       [(('科目编号', '科目代码', '科目号', '总账科目', '总帐科目', '会计科目',
                      'gl_account', 'account_number', 'acct_no', 'hkont'), ('描述', '名称', '文本'))], 'first'),
    ('acct_desc',  [(('科目描述', '科目名称', '科目全称', '总账科目长文本', 'account_description',
                      'account_name', 'txt50'), ())], 'first'),
    ('debit',      [(('借方本币', '借方金额', '借方发生额', 'debit_amount', 'debit_local', 'hsl'), ()),
                    (('借方', 'debit'), ('数量', '单位', '原币'))], 'first'),
    ('credit',     [(('货方本币', '贷方本币', '贷方金额', '贷方发生额', '货方金额',
                      'credit_amount', 'credit_local'), ()),
                    (('贷方', '货方', 'credit'), ('数量', '单位', '原币'))], 'first'),
    ('amount',     [(('总计', '净额', '本位币金额', '发生额', '金额', 'amount', 'dmbtr'),
                     ('数量', '单价', '原币', '税额', '未税', '含税'))], 'first'),
    ('desc',       [(('摘要', '行项目文本', '凭证抬头文本', 'description', 'sgtxt', 'narration',
                      'line_description'), ()),
                    (('备注', '说明', '文本'), ('科目', '业态', '项目', '分期', '房源', '店铺',
                                                '部门', '单位', '档案', '名称'))], 'first'),
    ('fy',         [(('会计年度', 'fiscal_year', 'gjahr'), ()), (('年度', 'year'), ('报表',))], 'first'),
    ('period',     [(('过帐期间', '过账期间', '会计期间', 'posting_period', 'monat'), ()),
                    (('期间', 'period'), ('报告',))], 'first'),
    ('company',    [(('公司代码', '公司编码', '账套', 'company_code', 'bukrs'), ())], 'first'),
    ('party',      [(('贸易伙伴名称', '供应商名称', '客户名称', '往来单位名称', '对手方名称',
                      'trading_partner', 'vendor_name', 'customer_name', 'partner_name'), ()),
                    (('贸易伙伴', '供应商', '客户', '往来单位', '对手方', 'partner', 'vendor',
                      'customer'), ('编号', '代码', '号', 'code'))], 'nonnull'),
    ('rp_attr',    [(('关联方属性名称', '关联方属性', '关联方', 'related_party', 'ic_flag'), ())], 'nonnull'),
    # 关联要用编码不是名称：三档优先级 = 编码列 → 裸"合同"（排除名称）→ 名称列兜底。
    # 历史项目真数据同时有「合同」与「合同名称」，旧顺序会选中名称列，join 时对不上。
    ('contract',   [(('合同号', '合同编号', '合同代码', 'contract_no', 'contract_code'), ()),
                    (('合同', 'contract'), ('名称', '描述', '文本')),
                    (('合同名称', 'contract_name'), ())], 'first'),
    ('currency',   [(('货币', '币种', '币别', 'currency', 'waers'), ())], 'first'),
    ('status',     [(('凭证状态', '单据状态', 'status'), ())], 'first'),
    ('costcenter', [(('成本中心', 'profit_center', '利润中心', 'cost_center'), ()),
                    (('部门名称', '部门'), ())], 'first'),
    ('ref',        [(('参照', '分配', 'reference', 'assignment', 'xref', 'zuonr'), ())], 'first'),
]

_JE_ROLE_CN = {
    'post_date': '过帐日期', 'doc_date': '凭证日期', 'appr_date': '审核日期',
    'entry_date': '录入日期', 'entry_ts': '录入时间戳', 'rev_doc': '冲销凭证号',
    'doc_no': '凭证编号', 'doc_type': '凭证类型', 'poster': '制单人',
    'approver': '审核人', 'booker': '记账人', 'acct': '科目编号',
    'acct_desc': '科目描述', 'debit': '借方金额', 'credit': '贷方金额',
    'amount': '金额', 'desc': '摘要', 'fy': '会计年度', 'period': '过帐期间',
    'company': '公司代码', 'party': '对手方', 'rp_attr': '关联方属性',
    'contract': '合同号', 'currency': '货币', 'status': '凭证状态',
    'costcenter': '成本中心/部门', 'ref': '参照/分配',
}

# id → (家族, 名称, 权重, 必需角色, 可选角色, 可选参数键)
_JE_SPEC = {
    'T1': ('时序', '跨期过账：凭证日期与过帐日期不在同一会计期间', 5,
           ('doc_date', 'post_date'), (), ()),
    'T2': ('时序', '期末聚集：月末最后 N 天 / 月初前 M 天', 1, ('post_date',), (), ()),
    'T3': ('时序', '周末过账（节假日需另给 holidays）', 1, ('post_date',), (), ('holidays',)),
    'T4': ('时序', '非工作时间过账（需时分秒）', 1, ('entry_ts',), (), ()),
    'T5': ('时序', '凭证日期与过帐日期滞后超阈值（含倒填）', 2, ('doc_date', 'post_date'), (), ()),
    'T6': ('时序', '冲销时点异常：跨期冲销 / 冲销的冲销', 3, ('rev_doc', 'doc_no'), ('doc_date',), ()),
    'T7': ('时序', '关账前操纵指定指标（需 metrics 定义）', 4, ('post_date', 'acct'), (), ('metrics',)),
    'A1': ('金额', '整数金额（round_base 的整数倍）', 1, ('amount',), (), ()),
    'A2': ('金额', '卡在审批阈值下方（需 thresholds 授权审批线）', 2, ('amount',), (), ('thresholds',)),
    'A3': ('金额', 'Benford 首位偏离（按过账人/科目分层，MAD 判据）', 1, ('amount',), ('poster', 'acct'), ()),
    'A4': ('金额', '同人同科目同金额反复出现', 1, ('amount', 'poster', 'acct'), (), ()),
    'A5': ('金额', '损益类科目方向反常（借方记收入 / 贷方记费用）', 3,
           ('acct', 'amount'), ('rev_doc',), ()),
    'A6': ('金额', '拆单规避审批（短窗口同科目合计超线、单笔不超）', 2,
           ('amount', 'poster', 'acct', 'doc_date'), (), ('thresholds',)),
    'C1': ('科目', '少用科目（出现次数低于阈值）', 3, ('acct',), (), ()),
    'C2': ('科目', '待处理/暂估/往来挂账类科目活动', 2, ('acct_desc',), (), ('suspense_kw',)),
    'C3': ('科目', '关联方标注缺失（有对手方但关联方属性为空）', 4, ('party',), ('rp_attr',), ()),
    'C4': ('科目', '准备金/估计类科目被手工调整', 4, ('acct_desc',), (), ('reserve_kw',)),
    'C5': ('科目', '已冻结/停用主体仍在做账', 5, ('party',), (), ('frozen_kw',)),
    'C6': ('科目', '罕见科目组合（全表仅出现一次的借贷科目组合）', 3, ('acct', 'doc_no'), (), ()),
    'U1': ('过账人与审批', '非预期过账人（需 expected_posters 白名单）', 4, ('poster',), (), ('expected_posters',)),
    'U2': ('过账人与审批', '自审自批：制单人 = 审核人', 5, ('poster', 'approver'), (), ()),
    'U3': ('过账人与审批', '职责分离冲突（需 sod_conflicts 权限表）', 3, ('poster',), (), ('sod_conflicts',)),
    'U4': ('过账人与审批', '离职人员/共用账号过账（需 terminated 或 shared_ids）', 5,
           ('poster',), (), ('terminated', 'shared_ids')),
    'U5': ('过账人与审批', '过账人业务量异常（相对自身月度历史）', 1,
           ('poster', 'amount', 'post_date'), (), ()),
    'U6': ('过账人与审批', '摘要质量差：空 / 泛化词 / 跨科目重复', 2, ('desc',), (), ('vague_kw',)),
    'U7': ('过账人与审批', '审核人缺失（无人复核；本工具箱新增，非外部清单项）', 5, ('approver',), (), ()),
}

_JE_DEF_PARAMS = {
    'acct_scheme': '2007准则',      # 或 '2001制度'：决定 5xxx 是成本类还是损益类
    'period_end_days': 3, 'period_start_days': 5, 'lag_days': 30, 'round_base': 10000,
    'rare_acct_n': 3, 'dup_min': 3, 'u5_z': 3.0, 'u5_min_months': 4, 'split_window_days': 1,
    'benford_min_n': 300, 'benford_mad': 0.015, 'lowfreq_poster_n': 3,
    'vague_kw': ('调整', '更正', '冲销', '暂估', '计提', '见附', '详见附件', '调账', '纠正',
                 'adjustment', 'correction', 'reclass', 'to balance'),
    'suspense_kw': ('待处理', '暂估', '待摊', '预提', '其他应收', '其他应付', '往来', '清算',
                    '挂账', '暂收', '暂付', 'suspense', 'clearing', 'unapplied'),
    'reserve_kw': ('减值', '准备', '拨备', '坏账', '预计负债', '递延', '跌价', 'allowance',
                   'reserve', 'provision', 'impairment'),
    'frozen_kw': ('冻结', '停用', '作废', '注销', '已关闭', '失效', 'frozen', 'blocked', 'inactive'),
}


def _je_pick(df, pats, strategy, pool):
    """在 pool 里按模式优先级选列。strategy='nonnull' 时同级候选取非空最多者。"""
    for inc, excl in pats:
        cands = [c for c in pool
                 if any(p.lower() in str(c).lower() for p in inc)
                 and not any(e.lower() in str(c).lower() for e in excl)]
        if not cands:
            continue
        if strategy == 'nonnull' and len(cands) > 1:
            # 旧写法两处错：① NaN 经 astype(str) 变 'nan'，永远 != ''，空值被算成非空；
            # ② Python 的 and 只返回第二个值。结果所有候选列都算成满非空，策略退化成取第一列。
            nn = {c: int((~_je_blank(df[c])).sum()) for c in cands}
            best = max(nn, key=lambda c: nn[c])
            return best, [(c, nn[c]) for c in cands if c != best]
        return cands[0], [(c, None) for c in cands[1:]]
    return None, []


def je_map_cols(df, cols=None, quiet=False):
    """把序时账实际列名映射到 JE 测试所需的 27 个角色，并打印映射供人核对。

    这是「借鉴外部思路但要能处理我的数据」的落点：CCH/IDEA/ACL 都要求 GL 字段名对上
    它的模板，对不上整表跑不了。本函数改为**角色映射 + 显式打印 + 可逐角色覆盖**：
    自动匹配中文/SAP 英文/常见变体三套命名，映射错用 cols={'poster': '录单人'} 覆盖，
    不要去改数据。

    必需角色（缺则本族整体无法工作，直接抛）：doc_no、post_date 或 doc_date、
    amount 或 (debit 且 credit)。其余角色缺失只影响用到它的测试——按 CCH 的做法
    「灰掉并报缺哪列」，不静默跳过、也不整体抛错。
    """
    pool = list(df.columns)
    M, alt = {}, {}
    for role, pats, strat in _JE_ROLE_PATS:
        if cols and role in cols:
            want = cols[role]
            if want is not None and want not in df.columns:
                raise ValueError(f'cols[{role!r}]={want!r} 不在表列中；实有列示例 {pool[:14]}')
            M[role], alt[role] = want, []
        else:
            M[role], alt[role] = _je_pick(df, pats, strat, pool)
        if M[role] is not None and role != 'amount':
            pool = [c for c in pool if c != M[role]]
    M['_amount_synthetic'] = (M['amount'] is None and M['debit'] is not None
                              and M['credit'] is not None)
    M['_unmapped'] = [r for r, _, _ in _JE_ROLE_PATS if not M.get(r)]
    # **必需角色校验必须在 quiet 下也生效**：凭证主键是评分与强制清单的分组依据，
    # 缺 doc_no 的表若静默跑下去，结论等于建在沙上（补丁⑩）。
    hard = []
    if not M['doc_no']:
        hard.append('doc_no(凭证编号)')
    if not M['post_date'] and not M['doc_date']:
        hard.append('post_date 或 doc_date（两套日期全缺）')
    if not M['amount'] and not M['_amount_synthetic']:
        hard.append('amount（或 debit+credit 合成）')
    if hard:
        raise ValueError(f'必需角色缺失，JE 族无法工作：{"；".join(hard)}')
    if not quiet:
        print('══ je_map_cols：列角色映射（映射错请用 cols= 覆盖，不要改数据）══')
        rows = []
        for role, _, _ in _JE_ROLE_PATS:
            used = ', '.join(k for k, v in _JE_SPEC.items()
                             if role in v[3] or role in v[4]) or '—'
            note = ''
            if alt.get(role):
                note = '落选同名候选: ' + ', '.join(
                    f'{c}(非空{n})' if n is not None else c for c, n in alt[role][:3])
            rows.append({'角色': role, '中文': _JE_ROLE_CN[role],
                         '命中列': M[role] or '—（缺）', '用到它的测试': used, '备注': note})
        print(pd.DataFrame(rows).to_markdown(index=False, disable_numparse=True))
        miss = [f'{r}({_JE_ROLE_CN[r]})' for r, _, _ in _JE_ROLE_PATS if not M[r]]
        print(f'  未命中 {len(miss)}/{len(_JE_ROLE_PATS)} 个角色: {"; ".join(miss) if miss else "无"}')
        if M['_amount_synthetic']:
            print(f'  金额口径: 无「金额/总计」列 → 用 {M["debit"]} − {M["credit"]} 合成带符号金额')
    return M


def _je_norm_id(s):
    """标识列规范化：整数值去掉 .0 尾巴（float 读入的凭证号/年度常见），其余 strip，空→''。"""
    txt = s.astype('string').fillna('').str.strip()
    num = pd.to_numeric(s, errors='coerce')
    int_like = num.notna() & (num % 1 == 0)
    ints = num.fillna(0).astype('int64').astype(str)
    return txt.where(~int_like.fillna(False), ints)


def _je_ctx(df, M, params=None, manual_types=None):
    """构造 JE 测试共用派生量：金额、四套日期、凭证主键、手工掩码、科目大类。"""
    P = dict(_JE_DEF_PARAMS)
    if params:
        P.update(params)
    ctx = {'df': df, 'M': M, 'P': P, 'n_rows': len(df)}
    if M['amount'] is not None:
        amt = pd.to_numeric(df[M['amount']], errors='coerce')
    else:
        amt = pd.to_numeric(df[M['debit']], errors='coerce').fillna(0) \
            - pd.to_numeric(df[M['credit']], errors='coerce').fillna(0)
    ctx['amt'] = amt.fillna(0)                      # 借正贷负
    ctx['absamt'] = ctx['amt'].abs()
    # ── 合计行/小计行识别（历史项目真数据实测必需，见模块 changelog v2.1.4 补丁④）──
    # 判据：所有标识字段（公司代码/会计年度/凭证编号/科目编号）全空，但金额非零。
    idc = [M[r] for r in ('company', 'fy', 'doc_no', 'acct') if M.get(r)]
    if idc:
        allblank = pd.Series(True, index=df.index)
        for c in idc:
            allblank = allblank & _je_blank(df[c])
        if M.get('debit') and M.get('credit'):
            gross = (pd.to_numeric(df[M['debit']], errors='coerce').fillna(0).abs()
                     + pd.to_numeric(df[M['credit']], errors='coerce').fillna(0).abs())
        else:
            gross = ctx['absamt']
        ctx['total_rows'] = allblank & (gross > 0)
    else:
        ctx['total_rows'] = pd.Series(False, index=df.index)
    ctx['valid'] = ~ctx['total_rows']
    for role in ('post_date', 'doc_date', 'appr_date', 'entry_date'):
        ctx[role] = pd.to_datetime(df[M[role]], errors='coerce') if M[role] else None
    ctx['d'] = ctx['post_date'] if ctx['post_date'] is not None else ctx['doc_date']
    kp = [_je_norm_id(df[M[r]]) for r in ('company', 'fy') if M[r]]
    kp.append(_je_norm_id(df[M['doc_no']]))
    ctx['key'] = kp[0] if len(kp) == 1 else pd.Series(['|'.join(t) for t in zip(*kp)], index=df.index)
    if M['doc_type'] and manual_types:
        mt = {manual_types} if isinstance(manual_types, str) else set(manual_types)
        ctx['manual'] = df[M['doc_type']].astype(str).str.strip().isin(mt)
        ctx['manual_src'] = f'凭证类型 ∈ {sorted(mt)}（调用方声明）'
    else:
        ctx['manual'] = pd.Series(True, index=df.index)
        if M['doc_type']:
            vc = df[M['doc_type']].astype(str).str.strip().value_counts()
            ctx['manual_src'] = ('**未声明 manual_types → 全量当手工总体跑（口径缺陷）**；凭证类型分布 '
                                 + ', '.join(f'{k}={v}' for k, v in vc.head(6).items()))
        else:
            ctx['manual_src'] = '**表内无凭证类型列，无法分离手工与自动 → 全量当手工总体跑（口径缺陷）**'
    n_tot = int(ctx['total_rows'].sum())
    if n_tot:                                   # 所有测试都 AND ctx['manual'] → 一处剔除、全族生效
        ctx['manual'] = ctx['manual'] & ctx['valid']
        _msg = f'；**已剔除合计/小计行 {n_tot} 行**（标识字段全空但金额非零'
        if M.get('debit'):
            _d = pd.to_numeric(df[M['debit']], errors='coerce').fillna(0)
            _msg += f'，借方合计 {float(_d[ctx["total_rows"]].sum()):,.2f}'
        ctx['manual_src'] += _msg + '）'
    # 对手方名称列（复数）：真数据里冻结/停用标记可能落在 贸易伙伴名称 / 供应商名称 /
    # 客户名称 任一处，party 角色按非空最多只选一个 → C3/C5 必须扫全部候选列，否则漏检。
    ppat = dict((r, p) for r, p, _ in _JE_ROLE_PATS)['party']
    pcols = []
    for inc, excl in ppat:
        for c in df.columns:
            cs = str(c).lower()
            if (any(p.lower() in cs for p in inc)
                    and not any(e.lower() in cs for e in excl) and c not in pcols):
                pcols.append(c)
    if M.get('party') and M['party'] not in pcols:
        pcols.insert(0, M['party'])
    ctx['party_cols'] = pcols
    if M['acct']:
        code = _je_norm_id(df[M['acct']])      # 去掉 float 读入的 .0 尾巴
        ctx['acct'] = code
        h, p2 = code.str[:1], code.str[:2]
        sch = str(P.get('acct_scheme', '2007准则'))
        if sch not in ('2007准则', '2001制度'):
            raise ValueError(f'params["acct_scheme"] 只支持 "2007准则" / "2001制度"，收到 {sch!r}')
        ctx['acct_scheme'] = sch
        # 两套会计科目表的 5xxx/6xxx 含义正好相反，方向测试必须跟着切换：
        #   2007《企业会计准则》：5xxx 成本类（生产成本/制造费用/劳务成本/研发支出），6xxx 损益类
        #   2001《企业会计制度》：5xxx 损益类（5001 主营业务收入…5801 以前年度损益调整），6xxx 成本类
        cls_map = ({'1': '资产', '2': '负债', '3': '共同', '4': '权益', '5': '成本', '6': '损益'}
                   if sch == '2007准则' else
                   {'1': '资产', '2': '负债', '3': '共同', '4': '权益', '5': '损益', '6': '成本'})
        ctx['acct_cls'] = h.map(cls_map).fillna('其他/非标准')
        if sch == '2001制度':
            ctx['is_rev'] = p2.isin(['50', '51', '52'])
            ctx['is_exp'] = p2.isin(['54', '55', '56', '57'])
        else:
            ctx['is_rev'] = p2.isin(['60', '61', '63'])
            ctx['is_exp'] = p2.isin(['62', '64', '66', '67', '68'])
        ctx['acct_scheme_warn'] = ''
        if sch == '2007准则' and M.get('acct_desc'):
            d5 = df.loc[h.eq('5'), M['acct_desc']].astype(str)
            sus = d5[d5.str.contains('收入|费用|损益|营业外', na=False)]
            if len(sus):
                ctx['acct_scheme_warn'] = (
                    f'**5xxx 科目描述里有 {len(sus):,} 行含"收入/费用/损益/营业外"字样**'
                    f'（如 {", ".join(sorted(sus.unique())[:4])}）→ 该账套可能沿用 2001'
                    f'《企业会计制度》（5xxx=损益类），此时 A5 方向测试口径不成立，'
                    f'须传 params["acct_scheme"]="2001制度" 重跑')
    else:
        ctx['acct'] = ctx['acct_cls'] = None
        ctx['acct_scheme'] = str(P.get('acct_scheme', '2007准则'))
        ctx['acct_scheme_warn'] = ''
        ctx['is_rev'] = ctx['is_exp'] = pd.Series(False, index=df.index)
    ctx['n_entries'] = int(ctx['key'].nunique())
    return ctx


def _je_blank(s):
    """判空：NaN / None / 空串 / 纯空白 / 'nan' 字面量 都算空。"""
    t = s.astype('string').fillna('').str.strip()
    return t.eq('') | t.str.lower().isin(['nan', 'none', 'null', 'nat', '-'])


def _je_res(ctx, tid, stat, mask=None, note='', fp='', amt_mask=None, sample=''):
    """统一构造测试结果行。命中行数/金额一律实算，不接受调用方传数字。"""
    fam, name, w = _JE_SPEC[tid][0], _JE_SPEC[tid][1], _JE_SPEC[tid][2]
    m = mask if mask is not None else pd.Series(False, index=ctx['df'].index)
    am = amt_mask if amt_mask is not None else m
    n = int(m.sum())
    tm = int(ctx['manual'].sum())
    return {'测试': tid, '家族': fam, '名称': name, '状态': stat, '权重': w,
            '命中行': n, '命中金额': float(ctx['absamt'][am].sum()),
            '占手工行%': round(100.0 * n / tm, 2) if tm else 0.0,
            '口径/说明': note, '假阳性提示': fp or '—',
            '样例凭证': sample or _je_sample(ctx, m), '_mask': m}


def _je_na(ctx, tid, reason):
    r = _je_res(ctx, tid, _JE_NA, note=f'不可做原因：{reason}')
    r['缺'] = reason
    return r


def _je_fmt(df, money=(), ints=(), width=160):
    """把数值列**先格式化成字符串**、长文本按 width 截断，再交给 to_markdown。

    两个坑（tabulate 0.10.0 实测，8 组合穷举）：
      · disable_numparse=True 会让 floatfmt **完全失效**（禁用数字解析后直接 str() 每个值），
        金额打印成 7578620.919999999、占比打印成 0.2、基础分打印成 667.0；
      · maxcolwidths 一旦遇到千分位字符串就抛
        `ValueError: could not convert string to float: '20,119,953,983.78'`，
        与 disable_numparse 取值无关 → **本族一律不用 maxcolwidths**，长文本在此截断。
      · 另一条路 dn=False + floatfmt=',.2f' 能格式化金额，却会把凭证编号 600000004
        变成 '600,000,004.00'（编号被当数字），不可接受。
    所以定案：预格式化 + disable_numparse=True + 不用 maxcolwidths。
    """
    out = df.copy()
    for c in money:
        if c in out:
            out[c] = out[c].map(lambda v: f'{float(v):,.2f}' if pd.notna(v) else '')
    for c in ints:
        if c in out:
            out[c] = out[c].map(lambda v: f'{int(v):,}' if pd.notna(v) else '')
    for c in out.columns:                       # 长文本截断，替代 maxcolwidths
        if str(out[c].dtype) in ('object', 'string', 'str'):
            out[c] = out[c].map(lambda v: (str(v)[:width] + '…')
                                if isinstance(v, str) and len(v) > width else v)
    return out


def _je_sample(ctx, mask, k=3):
    if mask is None or not bool(mask.any()):
        return ''
    u = ctx['key'][mask].dropna().unique()
    return ', '.join(str(x) for x in u[:k]) + ('…' if len(u) > k else '')


def _je_txt(ctx, role):
    return ctx['df'][ctx['M'][role]].astype('string').fillna('').str.strip()


def _je_has(ctx, tid):
    """必需角色齐不齐；不齐返回缺哪些（供 ✗ 报因）。"""
    need = _JE_SPEC[tid][3]
    return [r for r in need if not ctx['M'].get(r)]


def _je_benford_mad(s):
    """首位数字 MAD（Nigrini 判据）。返回 (mad, n)；n 不足或全为零返回 (None, n)。"""
    v = pd.to_numeric(s, errors='coerce').abs()
    v = v[v > 0]
    n = int(len(v))
    if n == 0:
        return None, 0
    fd = pd.to_numeric(v.astype(str).str.replace(r'[^0-9]', '', regex=True).str[:1], errors='coerce')
    fd = fd[(fd >= 1) & (fd <= 9)]
    if len(fd) < 30:
        return None, n
    obs = fd.value_counts(normalize=True).reindex(range(1, 10), fill_value=0.0)
    exp = pd.Series({d: np.log10(1 + 1.0 / d) for d in range(1, 10)})
    return float((obs - exp).abs().mean()), n


def _je_t_T1(ctx):
    dd, pdt = ctx['doc_date'], ctx['post_date']
    both = dd.notna() & pdt.notna()
    ymd = dd.dt.year.astype('Int64') * 100 + dd.dt.month.astype('Int64')
    ymp = pdt.dt.year.astype('Int64') * 100 + pdt.dt.month.astype('Int64')
    diff = (ymd != ymp).fillna(False)
    m = both & diff & ctx['manual']
    lag = (pdt - dd).dt.days
    _med = f'{lag[m].median():,.0f} 天' if m.any() else '—（无命中）'
    note = (f'凭证日期所属(年,月) ≠ 过帐日期所属(年,月)；命中 {int(m.sum())} 行；'
            f'滞后中位 {_med}')
    if ctx['M']['period']:
        per = pd.to_numeric(ctx['df'][ctx['M']['period']], errors='coerce')
        mis = int((per != pdt.dt.month).fillna(False).sum())
        note += f'；旁证：过帐期间字段 ≠ 过帐日期月份 {mis} 行'
    note += '。真·关账后过账需关账日历，本版未支持（见文档缺口）'
    return _je_res(ctx, 'T1', _JE_OK if m.any() else _JE_NONE, m, note=note,
                   fp='授权的期末调整（应数量少且有清单）；子ledger接口的批量过账')


def _je_t_T2(ctx):
    d = ctx['post_date']
    dim = d.dt.days_in_month
    end = (d.dt.day > (dim - ctx['P']['period_end_days'])).fillna(False)
    st = (d.dt.day <= ctx['P']['period_start_days']).fillna(False)
    m = (end | st) & d.notna() & ctx['manual']
    day_cnt = d[ctx['manual']].dt.date.value_counts()
    # 倍数窗口必须与上面的命中掩码用**同一套判据**：掩码按 dim（当月天数）算
    # "月末最后 period_end_days 天"，旧写法这里却硬编码 x.day > 25，
    # 31 天月里那是 6 天 → 打印的倍数与命中行数描述的不是同一个窗口，读者核不平。
    ratio_txt = '—（手工总体内无过账日，无法算倍数）'
    if len(day_cnt):
        _idx = pd.DatetimeIndex(pd.to_datetime(pd.Series(list(day_cnt.index))))
        _in = ((_idx.day > (_idx.days_in_month - ctx['P']['period_end_days']))
               | (_idx.day <= ctx['P']['period_start_days']))
        win = day_cnt[np.asarray(_in)]
        if not len(win):
            ratio_txt = (f'0.00 倍（窗口内无任何过账日；全期共 {len(day_cnt)} 个过账日）'
                         '——**不记 nan**，0 与"算不出来"是两件事')
        elif day_cnt.mean():
            ratio_txt = f'{float(win.mean() / day_cnt.mean()):,.2f} 倍'
        else:
            ratio_txt = '—（全期日均为 0，倍数无定义）'
    note = (f'月末最后 {ctx["P"]["period_end_days"]} 天或月初前 {ctx["P"]["period_start_days"]} 天；'
            f'窗口日均/全期日均 = {ratio_txt}')
    return _je_res(ctx, 'T2', _JE_OK if m.any() else _JE_NONE, m, note=note,
                   fp='关账流程本身就集中在期末；与前期比较才能判断')


def _je_t_T3(ctx):
    d = ctx['post_date']
    wk = (d.dt.dayofweek >= 5).fillna(False)
    hol = pd.Series(False, index=ctx['df'].index)
    h = ctx['P'].get('holidays')
    if h is not None:
        hs = set(pd.to_datetime(pd.Series(list(h)), errors='coerce').dt.date.dropna())
        hol = d.dt.date.isin(hs).fillna(False)
        m = (wk | hol) & d.notna() & ctx['manual']
        note = f'周末 {int((wk & ctx["manual"]).sum())} 行 + 节假日 {int((hol & ctx["manual"]).sum())} 行'
        stat = _JE_OK if m.any() else _JE_NONE
    else:
        m = wk & d.notna() & ctx['manual']
        note = f'仅测周末（未提供 holidays）；周末 {int(m.sum())} 行'
        stat = _JE_DEG if m.any() else _JE_DEG
    return _je_res(ctx, 'T3', stat, m, note=note,
                   fp='跨时区团队；定时批处理用系统账号跑（应看制单人是否为系统用户）')


def _je_t_T4(ctx):
    miss = _je_has(ctx, 'T4')
    if miss:
        return _je_na(ctx, 'T4', f'缺列角色 {miss}（需要含时分秒的录入时间戳列）')
    ts = pd.to_datetime(ctx['df'][ctx['M']['entry_ts']], errors='coerce')
    if ts.isna().all():
        return _je_na(ctx, 'T4', f'列「{ctx["M"]["entry_ts"]}」无法解析为时间')
    sec = (ts.dt.hour * 3600 + ts.dt.minute * 60 + ts.dt.second).fillna(0)
    if int((sec != 0).sum()) == 0:
        return _je_na(ctx, 'T4', f'列「{ctx["M"]["entry_ts"]}」全部为 00:00:00，无时分秒信息'
                                 '（SAP 序时账常见：只导日期不导时刻）')
    night = ((sec < 7 * 3600) | (sec > 20 * 3600)).fillna(False)
    m = night & ctx['manual']
    return _je_res(ctx, 'T4', _JE_OK if m.any() else _JE_NONE, m,
                   note=f'20:00—07:00 之间录入；有时刻的行 {int((sec != 0).sum())}',
                   fp='跨时区；关账周加班')


def _je_t_T5(ctx):
    dd, pdt = ctx['doc_date'], ctx['post_date']
    lag = (pdt - dd).dt.days
    th = ctx['P']['lag_days']
    m = (lag.abs() > th).fillna(False) & ctx['manual']
    back = int(((lag < 0) & ctx['manual']).sum())
    _med = f'{lag[m].median():,.0f} 天' if m.any() else '—（无命中）'
    note = (f'|过帐日期 − 凭证日期| > {th} 天；其中倒填（过帐早于凭证日）{back} 行；'
            f'滞后中位 {_med}')
    return _je_res(ctx, 'T5', _JE_OK if m.any() else _JE_NONE, m, note=note,
                   fp='迟到的发票合法补记（应查是否有计提）')


def _je_t_T6(ctx):
    miss = _je_has(ctx, 'T6')
    if miss:
        return _je_na(ctx, 'T6', f'缺列角色 {miss}')
    rev = _je_norm_id(ctx['df'][ctx['M']['rev_doc']])
    has_rev = ~_je_blank(ctx['df'][ctx['M']['rev_doc']])
    docn = _je_norm_id(ctx['df'][ctx['M']['doc_no']])
    # 凭证号 → (日期, 自身是否也是冲销) ；同号多行取首个日期
    first = pd.DataFrame({'doc': docn, 'd': ctx['post_date'] if ctx['post_date'] is not None
                          else ctx['doc_date'], 'isrev': has_rev}).drop_duplicates('doc', keep='first')
    lut_d = dict(zip(first['doc'], first['d']))
    lut_r = dict(zip(first['doc'], first['isrev']))
    tgt_d = rev.map(lut_d)
    tgt_r = rev.map(lut_r).fillna(False).astype(bool)
    matched = rev.isin(lut_d) & has_rev
    my_d = ctx['post_date'] if ctx['post_date'] is not None else ctx['doc_date']
    cross = matched & (pd.to_datetime(tgt_d).dt.year.astype('Int64') * 12
                       + pd.to_datetime(tgt_d).dt.month.astype('Int64')
                       != my_d.dt.year.astype('Int64') * 12 + my_d.dt.month.astype('Int64')).fillna(False)
    chain = matched & tgt_r            # 冲销的冲销
    m = (cross | chain) & ctx['manual']
    nr = int(has_rev.sum())
    note = (f'全表带冲销号的行 {nr}；能在本表找到被冲销凭证的 {int(matched.sum())} 行'
            f'（关联率 {100.0 * int(matched.sum()) / nr if nr else 0:,.2f}%）；'
            f'跨期冲销 {int((cross & ctx["manual"]).sum())} 行、冲销的冲销 {int((chain & ctx["manual"]).sum())} 行')
    if nr and int(matched.sum()) < nr:
        note += f'；**{nr - int(matched.sum())} 行的被冲销凭证不在本表内**（跨期/跨账套，需调取）'
    return _je_res(ctx, 'T6', _JE_OK if m.any() else _JE_NONE, m, note=note,
                   fp='标准的自动 reversing accrual（按凭证类型排除后再看）')


def _je_t_T7(ctx):
    met = ctx['P'].get('metrics')
    if not met:
        return _je_na(ctx, 'T7', '需 params["metrics"]：[{"科目": [...], "方向": "借"/"贷", '
                                 '"指标名": "...", "阈值": 数值, "阈值来源": "..."}]。'
                                 '指标定义与阈值必须来自审计方案，不得由分析者臆造')
    miss = _je_has(ctx, 'T7')
    if miss:
        return _je_na(ctx, 'T7', f'缺列角色 {miss}')
    m = pd.Series(False, index=ctx['df'].index)
    hits = []
    for spec in met:
        sel = ctx['acct'].isin([str(x) for x in spec['科目']])
        if spec.get('方向') == '借':
            sel &= ctx['amt'] > 0
        elif spec.get('方向') == '贷':
            sel &= ctx['amt'] < 0
        sel &= ctx['manual']
        tot = float(ctx['absamt'][sel].sum())
        if tot >= float(spec['阈值']):
            hits.append(f'{spec.get("指标名", "?")}={tot:,.2f} ≥ 阈值{spec["阈值"]:,.2f}'
                        f'（来源：{spec.get("阈值来源", "未声明")}）')
            m |= sel
    note = '；'.join(hits) if hits else f'检查 {len(met)} 个指标，均未越过阈值'
    return _je_res(ctx, 'T7', _JE_OK if m.any() else _JE_NONE, m, note=note,
                   fp='真实的期末调整；本测试只标记待检查，不下结论')


def _je_t_A1(ctx):
    b = ctx['P']['round_base']
    a = ctx['absamt']
    m = (a > 0) & ((a % b) == 0) & ctx['manual']
    share = 100.0 * int(m.sum()) / int(ctx['manual'].sum()) if ctx['manual'].sum() else 0.0
    extra = ''
    if ctx['M']['poster']:
        p = _je_txt(ctx, 'poster')
        t = pd.DataFrame({'p': p, 'm': m, 'man': ctx['manual']})
        t = t[t['man']].groupby('p')['m'].agg(['sum', 'size'])
        t['占比%'] = 100 * t['sum'] / t['size']
        top = t[t['size'] >= 50].nlargest(3, '占比%')
        if len(top):
            extra = '；整数占比最高的过账人: ' + ', '.join(
                f'{i}={r["占比%"]:,.1f}%({int(r["size"])}行)' for i, r in top.iterrows())
    return _je_res(ctx, 'A1', _JE_OK if m.any() else _JE_NONE, m,
                   note=f'|金额| 是 {b:,} 的整数倍；占手工总体 {share:,.2f}%{extra}',
                   fp='合法的整数计提与分摊（外部原文明确点名此为假阳性主因）')


def _je_t_A2(ctx):
    th = ctx['P'].get('thresholds')
    if not th:
        return _je_na(ctx, 'A2', '需 params["thresholds"]：授权审批线列表，如 '
                                 '[{"金额": 50000, "含义": "二级审批线", "来源": "《授权审批管理办法》第X条"}]。'
                                 '审批线必须有制度来源，不得由分析者设定')
    band = ctx['P'].get('threshold_band', 0.05)
    a = ctx['absamt']
    m = pd.Series(False, index=ctx['df'].index)
    det = []
    for t in th:
        v = float(t['金额'])
        sel = (a < v) & (a >= v * (1 - band)) & ctx['manual']
        det.append(f'{v:,.0f}({t.get("含义", "?")}):{int(sel.sum())}行')
        m |= sel
    return _je_res(ctx, 'A2', _JE_OK if m.any() else _JE_NONE, m,
                   note=f'落在审批线下方 {band * 100:,.0f}% 区间内；' + '; '.join(det)
                        + '；阈值来源: ' + '; '.join(str(t.get('来源', '**未声明**')) for t in th),
                   fp='天然接近整数的业务金额')


def _je_t_A3(ctx):
    if not ctx['M'].get('poster') and not ctx['M'].get('acct'):
        return _je_na(ctx, 'A3', '缺分层维度（poster 或 acct 至少一个）')
    min_n, mad_th = ctx['P']['benford_min_n'], ctx['P']['benford_mad']
    m = pd.Series(False, index=ctx['df'].index)
    rows = []
    for role in ('poster', 'acct'):
        if not ctx['M'].get(role):
            continue
        k = _je_txt(ctx, role) if role == 'poster' else ctx['acct']
        sub = pd.DataFrame({'k': k, 'a': ctx['absamt'], 'man': ctx['manual']})
        sub = sub[sub['man'] & (sub['a'] > 0)]
        for kv, g in sub.groupby('k'):
            mad, n = _je_benford_mad(g['a'])
            if mad is None or n < min_n:
                continue
            rows.append({'分层维度': role, '取值': kv, '行数': n, 'MAD': round(mad, 4)})
            if mad > mad_th:
                m |= (k == kv) & ctx['manual']
    t = pd.DataFrame(rows)
    if t.empty:
        return _je_na(ctx, 'A3', f'没有任何分层达到 n≥{min_n} 的 Benford 适用门槛（不得强行下结论）')
    bad = t[t['MAD'] > mad_th]
    note = (f'可判定分层 {len(t)} 个（n≥{min_n}）；MAD>{mad_th} 的 {len(bad)} 个'
            f'；最差 {t["MAD"].max():,.4f}')
    return _je_res(ctx, 'A3', _JE_OK if m.any() else _JE_NONE, m, note=note,
                   fp='固定金额业务（租金、折旧）；分层过小；外部原文记载某行跑完把 Benford '
                      '权重降为 0，因为 900 个命中无一被证实')


def _je_t_A4(ctx):
    miss = _je_has(ctx, 'A4')
    if miss:
        return _je_na(ctx, 'A4', f'缺列角色 {miss}')
    k = pd.DataFrame({'p': _je_txt(ctx, 'poster'), 'a': ctx['acct'],
                      'v': ctx['absamt'].round(2), 'man': ctx['manual']})
    k = k[k['man'] & (k['v'] > 0)]
    c = k.groupby(['p', 'a', 'v']).size()
    bad = c[c >= ctx['P']['dup_min']]
    if bad.empty:
        return _je_res(ctx, 'A4', _JE_NONE, note=f'无同人同科目同金额重复 ≥{ctx["P"]["dup_min"]} 次',
                       fp='—')
    keys = set(zip(*[bad.index.get_level_values(i) for i in range(3)]))
    m = pd.Series([t in keys for t in zip(k['p'], k['a'], k['v'])], index=k.index)
    m = m.reindex(ctx['df'].index, fill_value=False) & ctx['manual']
    top = bad.nlargest(3)
    note = (f'≥{ctx["P"]["dup_min"]} 次的组合 {len(bad)} 组、命中 {int(m.sum())} 行；最多: '
            + '; '.join(f'{i[0]}/{i[1]}/{i[2]:,.2f}×{v}' for i, v in top.items()))
    return _je_res(ctx, 'A4', _JE_OK, m, note=note,
                   fp='合法的每月固定费用手工入账（应改走 recurring 凭证类型）')


def _je_t_A5(ctx):
    miss = _je_has(ctx, 'A5')
    if miss:
        return _je_na(ctx, 'A5', f'缺列角色 {miss}')
    notrev = (~_je_blank(ctx['df'][ctx['M']['rev_doc']])) if ctx['M'].get('rev_doc') \
        else pd.Series(False, index=ctx['df'].index)
    rev_side = ctx['is_rev'] & (ctx['amt'] > 0)      # 借记收入
    exp_side = ctx['is_exp'] & (ctx['amt'] < 0)      # 贷记费用
    m = (rev_side | exp_side) & (~notrev) & ctx['manual']
    note = (f'借记收入 {int((rev_side & ~notrev & ctx["manual"]).sum())} 行、'
            f'贷记费用 {int((exp_side & ~notrev & ctx["manual"]).sum())} 行（已排除冲销凭证）；'
            f'科目表口径={ctx.get("acct_scheme", "2007准则")}：2007准则下 6xxx 为损益'
            '（收入=60/61/63、费用=62/64/66/67/68），5xxx 为成本类（生产成本/制造费用），'
            '其贷方结转属正常业务，**不计入方向异常**——旧版把 5xxx 全算费用会造成大面积假阳性；'
            '若账套沿用 2001《企业会计制度》（5xxx=损益），须传 acct_scheme="2001制度" 重跑。'
            '该映射须与被审单位科目表核对')
    if ctx.get('acct_scheme_warn'):
        note += '；' + ctx['acct_scheme_warn']
    return _je_res(ctx, 'A5', _JE_OK if m.any() else _JE_NONE, m, note=note,
                   fp='合法的期末结转损益（结转凭证类型应排除）；重分类')


def _je_t_A6(ctx):
    th = ctx['P'].get('thresholds')
    if not th:
        return _je_na(ctx, 'A6', '需 params["thresholds"]（同 A2）：拆单测试必须知道要规避的是哪条线')
    miss = _je_has(ctx, 'A6')
    if miss:
        return _je_na(ctx, 'A6', f'缺列角色 {miss}')
    w = ctx['P']['split_window_days']
    d = ctx['doc_date']
    bucket = d.dt.date if w <= 1 else d.dt.floor(f'{int(w)}D')
    k = pd.DataFrame({'p': _je_txt(ctx, 'poster'), 'a': ctx['acct'], 'b': bucket,
                      'v': ctx['absamt'], 'man': ctx['manual']})
    k = k[k['man'] & k['b'].notna()]
    g = k.groupby(['p', 'a', 'b'])['v'].agg(['sum', 'max', 'size'])
    m = pd.Series(False, index=ctx['df'].index)
    det = []
    for t in th:
        v = float(t['金额'])
        bad = g[(g['sum'] >= v) & (g['max'] < v) & (g['size'] >= 2)]
        det.append(f'{v:,.0f}:{len(bad)}组')
        if len(bad):
            keys = set(bad.index)
            mm = pd.Series([x in keys for x in zip(k['p'], k['a'], k['b'])], index=k.index)
            m |= mm.reindex(ctx['df'].index, fill_value=False)
    note = (f'窗口 {w} 天（>1 天用固定窗口近似滚动窗口，会漏跨桶组合）；'
            f'同人同科目同窗口合计超线而单笔不超: ' + '; '.join(det))
    return _je_res(ctx, 'A6', _JE_OK if m.any() else _JE_NONE, m, note=note,
                   fp='子ledger接口按单据拆分的设计性批量过账')


def _je_t_C1(ctx):
    miss = _je_has(ctx, 'C1')
    if miss:
        return _je_na(ctx, 'C1', f'缺列角色 {miss}')
    base = ctx.get('base_acct_cnt')
    src = '基线表' if base is not None else '本表自身（自基线，见说明）'
    cnt = base if base is not None else ctx['acct'].value_counts()
    rare = set(cnt[cnt <= ctx['P']['rare_acct_n']].index)
    m = ctx['acct'].isin(rare) & ctx['manual']
    note = (f'出现次数 ≤{ctx["P"]["rare_acct_n"]} 的科目 {len(rare)} 个、命中 {int(m.sum())} 行；'
            f'频次来源={src}')
    if base is None:
        note += ('。**自基线局限**：全年一直异常的做法不会被判为罕见；'
                 '外部原文要求基线取"本期自动分录 + 前 12 个月手工分录"且年度刷新，'
                 '并排除已被更正/冲销的分录——传 baseline_df 才是正解')
    return _je_res(ctx, 'C1', _JE_OK if m.any() else _JE_NONE, m, note=note,
                   fp='新产品/新主体新开科目（首个期间应全查，之后才进基线）')


def _je_t_C2(ctx):
    miss = _je_has(ctx, 'C2')
    if miss:
        return _je_na(ctx, 'C2', f'缺列角色 {miss}（需要科目名称文本列）')
    desc = _je_txt(ctx, 'acct_desc')
    kw = ctx['P']['suspense_kw']
    m = desc.str.contains('|'.join(map(re.escape, kw)), regex=True, na=False) & ctx['manual']
    hitkw = {k: int(desc.str.contains(re.escape(k), regex=True, na=False).sum()) for k in kw}
    top = sorted(((v, k) for k, v in hitkw.items() if v), reverse=True)[:5]
    return _je_res(ctx, 'C2', _JE_OK if m.any() else _JE_NONE, m,
                   note='科目名称含挂账类关键词: ' + (', '.join(f'{k}={v}' for v, k in top) or '无'),
                   fp='几天内就冲回的正常清算；加账龄过滤才能分开（本测试不带账龄）')


def _je_t_C3(ctx):
    miss = _je_has(ctx, 'C3')
    if miss:
        return _je_na(ctx, 'C3', f'缺列角色 {miss}')
    pcols = ctx.get('party_cols') or [ctx['M']['party']]
    hasp = pd.Series(False, index=ctx['df'].index)
    for c in pcols:                       # 任一对手方名称列非空即算"有对手方"
        hasp = hasp | (~_je_blank(ctx['df'][c]))
    if not ctx['M'].get('rp_attr'):
        return _je_res(ctx, 'C3', _JE_DEG, note=(
            f'**降级**：表内无关联方属性列，无法判断标注是否缺失；'
            f'有对手方的行 {int((hasp & ctx["manual"]).sum())}，其中关联方交易只能靠人工比对关联方清单。'
            '关联方清单可由调用方传入后重跑（见文档缺口）'),
            fp='—')
    rp = _je_blank(ctx['df'][ctx['M']['rp_attr']])
    m = hasp & rp & ctx['manual']
    note = (f'有对手方但关联方属性为空 {int(m.sum())} 行（占有对手方行 '
            f'{100.0 * int(m.sum()) / int((hasp & ctx["manual"]).sum()) if (hasp & ctx["manual"]).sum() else 0:,.2f}%）')
    return _je_res(ctx, 'C3', _JE_OK if m.any() else _JE_NONE, m, note=note,
                   fp='对手方本身就是集团外第三方时，关联方属性为空是正确的'
                      '（须先确认该字段的填写规则再定性）')


def _je_t_C4(ctx):
    miss = _je_has(ctx, 'C4')
    if miss:
        return _je_na(ctx, 'C4', f'缺列角色 {miss}（需要科目名称文本列）')
    desc = _je_txt(ctx, 'acct_desc')
    kw = ctx['P']['reserve_kw']
    m = desc.str.contains('|'.join(map(re.escape, kw)), regex=True, na=False) & ctx['manual']
    hitkw = sorted(((int(desc.str.contains(re.escape(k), regex=True, na=False).sum()), k)
                    for k in kw), reverse=True)
    top = [(v, k) for v, k in hitkw if v][:5]
    return _je_res(ctx, 'C4', _JE_OK if m.any() else _JE_NONE, m,
                   note=('准备金/估计类科目被手工调整（外部原文：本家族里诊断价值最高的命中）: '
                         + (', '.join(f'{k}={v}' for v, k in top) or '无')),
                   fp='来自估计流程的已批准 true-up（应能追到估计文件）')


def _je_t_C5(ctx):
    miss = _je_has(ctx, 'C5')
    if miss:
        return _je_na(ctx, 'C5', f'缺列角色 {miss}')
    pcols = ctx.get('party_cols') or ([ctx['M']['party']] if ctx['M'].get('party') else [])
    if not pcols:
        return _je_na(ctx, 'C5', '表内没有任何对手方名称列（贸易伙伴/供应商/客户名称）')
    kw = ctx['P']['frozen_kw']
    pat = '|'.join(map(re.escape, kw))
    m = pd.Series(False, index=ctx['df'].index)
    where, uniq = {}, set()
    for c in pcols:                       # 逐列扫：历史项目真数据的"（冻结）"落在贸易伙伴名称，
        t = ctx['df'][c].astype('string').fillna('').str.strip()
        h = t.str.contains(pat, regex=True, na=False) & ctx['manual']
        if int(h.sum()):                  # 只看 party 单列会整个漏掉
            where[c] = int(h.sum())
            uniq.update(t[h].unique()[:6])
            m = m | h
    uniq = sorted(uniq)[:6]
    note = (f'对手方名称含冻结/停用类字样的行 {int(m.sum())}'
            + ('（命中列: ' + ', '.join(f'{k}={v}行' for k, v in where.items()) + '）' if where else '')
            + f'；已扫 {len(pcols)} 个对手方名称列 {pcols}；涉及主体: '
            + ('; '.join(uniq) if uniq else '无'))
    extra = ''
    if ctx['M'].get('acct_desc'):
        ad = _je_txt(ctx, 'acct_desc')
        m2 = ad.str.contains('|'.join(map(re.escape, kw)), regex=True, na=False) & ctx['manual']
        if int(m2.sum()):
            m = m | m2
            extra = f'；另有科目名称含该字样 {int(m2.sum())} 行（已并入命中）'
    return _je_res(ctx, 'C5', _JE_OK if m.any() else _JE_NONE, m, note=note + extra,
                   fp='主数据里的"冻结"可能只是不再新增交易，历史余额清理仍应走账'
                      '（须查主数据变更记录与授权）')


def _je_t_C6(ctx):
    miss = _je_has(ctx, 'C6')
    if miss:
        return _je_na(ctx, 'C6', f'缺列角色 {miss}')
    if ctx.get('base_pair_cnt') is not None:
        base = ctx['base_pair_cnt']
        src = '基线表'
    else:
        base = None
        src = '本表自身（自基线）'
    sig = ctx['df'].assign(_k=ctx['key'], _a=ctx['acct']).groupby('_k')['_a'] \
        .apply(lambda s: '|'.join(sorted(set(s.astype(str)))))
    cnt = base if base is not None else sig.value_counts()
    ent_abs = ctx['df'].assign(_k=ctx['key'], _v=ctx['absamt']).groupby('_k')['_v'].sum()
    man_key = ctx['df'].assign(_k=ctx['key'], _m=ctx['manual']).groupby('_k')['_m'].max()
    med = float(ent_abs[man_key[man_key].index].median())
    rare_sig = set(cnt[cnt <= 1].index) if base is None else None
    if base is not None:
        rare_sig = set(sig[~sig.isin(set(cnt.index))].unique())
    sel_key = set(sig[sig.isin(rare_sig)].index) & set(man_key[man_key].index) \
        & set(ent_abs[ent_abs >= med].index)
    m = ctx['key'].isin(sel_key)
    note = (f'凭证内科目组合签名共 {int(sig.nunique())} 种，仅出现一次的 {len(rare_sig)} 种；'
            f'其中手工且凭证金额 ≥ 手工凭证中位数 {med:,.2f}（**数据自身中位数，非重要性水平**）'
            f'的 {len(sel_key)} 张凭证、{int(m.sum())} 行；频次来源={src}')
    return _je_res(ctx, 'C6', _JE_OK if m.any() else _JE_NONE, m, note=note,
                   fp='真实的新业务类型；基线需年度刷新，否则新年度的正常业务会被判异常')


def _je_t_U1(ctx):
    miss = _je_has(ctx, 'U1')
    if miss:
        return _je_na(ctx, 'U1', f'缺列角色 {miss}')
    p = _je_txt(ctx, 'poster')
    exp = ctx['P'].get('expected_posters')
    if exp:
        m = (~p.isin(set(exp))) & (p != '') & ctx['manual']
        note = f'白名单 {len(set(exp))} 人（来源须为权限表/岗位表）；名单外过账 {int(m.sum())} 行'
        return _je_res(ctx, 'U1', _JE_OK if m.any() else _JE_NONE, m, note=note,
                       fp='迁移期由系统管理员过账（这本身就值得作为发现）')
    c = p[ctx['manual'] & (p != '')].value_counts()
    low = set(c[c <= ctx['P']['lowfreq_poster_n']].index)
    m = p.isin(low) & ctx['manual']
    note = (f'**降级**：未提供 expected_posters 白名单 → 改用"低频过账人"代理'
            f'（≤{ctx["P"]["lowfreq_poster_n"]} 笔）：{len(low)} 人、{int(m.sum())} 行。'
            '代理指标不等于"非预期过账人"：低频者可能只是兼职记账，'
            '而真正的高管过账往往笔数不少，本代理**抓不到**')
    return _je_res(ctx, 'U1', _JE_DEG, m, note=note, fp='同左：这是代理指标，假阳性率未知')


def _je_t_U2(ctx):
    miss = _je_has(ctx, 'U2')
    if miss:
        return _je_na(ctx, 'U2', f'缺列角色 {miss}（自审自批测试必须同时有制单人与审核人列）')
    p, a = _je_txt(ctx, 'poster'), _je_txt(ctx, 'approver')
    m = (p == a) & (p != '') & ctx['manual']
    top = p[m].value_counts().head(5)
    note = (f'制单人 = 审核人 {int(m.sum())} 行；涉及 {int(p[m].nunique())} 人'
            + ('；top: ' + ', '.join(f'{k}={v}' for k, v in top.items()) if len(top) else ''))
    return _je_res(ctx, 'U2', _JE_OK if m.any() else _JE_NONE, m, note=note,
                   fp='**外部原文：本测试没有假阳性——每次命中至少是一个控制缺陷**')


def _je_t_U3(ctx):
    sc = ctx['P'].get('sod_conflicts')
    if not sc:
        return _je_na(ctx, 'U3', '需 params["sod_conflicts"]：{过账人: [冲突权限, ...]}，'
                                 '来源必须是权限表/角色表导出，不得由分析者推断')
    miss = _je_has(ctx, 'U3')
    if miss:
        return _je_na(ctx, 'U3', f'缺列角色 {miss}')
    p = _je_txt(ctx, 'poster')
    bad = {k for k in sc}
    m = p.isin(bad) & ctx['manual']
    det = ', '.join(f'{k}({"|".join(sc[k])})' for k in list(sc)[:6])
    return _je_res(ctx, 'U3', _JE_OK if m.any() else _JE_NONE, m,
                   note=f'持有冲突权限的过账人 {len(bad)} 人、命中 {int(m.sum())} 行；{det}',
                   fp='小财务团队里冲突已知且有补偿性控制（这本身就是要写进报告的发现）')


def _je_t_U4(ctx):
    term, shared = ctx['P'].get('terminated'), ctx['P'].get('shared_ids')
    if not term and not shared:
        return _je_na(ctx, 'U4', '需 params["terminated"]（离职人员姓名/工号列表，来源=HR 离职表）'
                                 '或 params["shared_ids"]（共用账号列表）。无 HR 数据时本测试不可做，'
                                 '不得用过账人姓名猜测离职状态')
    miss = _je_has(ctx, 'U4')
    if miss:
        return _je_na(ctx, 'U4', f'缺列角色 {miss}')
    p = _je_txt(ctx, 'poster')
    m = pd.Series(False, index=ctx['df'].index)
    det = []
    if term:
        tset = set(term) if not hasattr(term, 'columns') else set(term.iloc[:, 0].astype(str))
        mm = p.isin(tset) & ctx['manual']
        det.append(f'离职后过账 {int(mm.sum())} 行（名单 {len(tset)} 人）')
        m |= mm
    if shared:
        sset = set(shared)
        mm = p.isin(sset) & ctx['manual']
        det.append(f'共用账号过账 {int(mm.sum())} 行（{len(sset)} 个账号）')
        m |= mm
    return _je_res(ctx, 'U4', _JE_OK if m.any() else _JE_NONE, m, note='；'.join(det),
                   fp='HR 离职日期录入滞后（外部原文点名的唯一假阳性来源）')


def _je_t_U5(ctx):
    miss = _je_has(ctx, 'U5')
    if miss:
        return _je_na(ctx, 'U5', f'缺列角色 {miss}')
    d = ctx['post_date']
    ym = d.dt.year.astype('Int64') * 100 + d.dt.month.astype('Int64')
    k = pd.DataFrame({'p': _je_txt(ctx, 'poster'), 'ym': ym, 'v': ctx['absamt'],
                      'man': ctx['manual']})
    k = k[k['man'] & k['ym'].notna() & (k['p'] != '')]
    g = k.groupby(['p', 'ym']).agg(n=('v', 'size'), s=('v', 'sum')).reset_index()
    st = g.groupby('p').agg(mu=('n', 'mean'), sd=('n', 'std'), mm=('n', 'size'))
    ok = st[st['mm'] >= ctx['P']['u5_min_months']]
    if ok.empty:
        return _je_na(ctx, 'U5', f'没有任何过账人有 ≥{ctx["P"]["u5_min_months"]} 个月的历史，'
                                 '无法与自身基线比较（不得改用同侪比较冒充）')
    g = g.join(ok[['mu', 'sd']], on='p')
    g['z'] = np.where(g['sd'].fillna(0) > 0, (g['n'] - g['mu']) / g['sd'], 0.0)
    bad = set(zip(g.loc[g['z'] > ctx['P']['u5_z'], 'p'], g.loc[g['z'] > ctx['P']['u5_z'], 'ym']))
    m = pd.Series([x in bad for x in zip(k['p'], k['ym'])], index=k.index)
    m = m.reindex(ctx['df'].index, fill_value=False) & ctx['manual']
    note = (f'过账人月度笔数相对自身历史 z>{ctx["P"]["u5_z"]}：{len(bad)} 个人-月、'
            f'{int(m.sum())} 行；可比较的过账人 {len(ok)}/{len(st)} 人'
            f'（其余月份数 <{ctx["P"]["u5_min_months"]}）')
    return _je_res(ctx, 'U5', _JE_OK if m.any() else _JE_NONE, m, note=note,
                   fp='岗位变动、专项工作、代班（外部原文点名）')


def _je_t_U6(ctx):
    miss = _je_has(ctx, 'U6')
    if miss:
        return _je_na(ctx, 'U6', f'缺列角色 {miss}（需要摘要/文本列）')
    t = _je_txt(ctx, 'desc')
    blank = _je_blank(ctx['df'][ctx['M']['desc']])
    kw = ctx['P']['vague_kw']
    vague = t.str.lower().str.contains('|'.join(map(re.escape, [k.lower() for k in kw])),
                                       regex=True, na=False)
    m = (blank | vague) & ctx['manual']
    nb = int((blank & ctx['manual']).sum())
    nv = int((vague & ~blank & ctx['manual']).sum())
    hitkw = sorted(((int(t.str.lower().str.contains(re.escape(k.lower()), regex=True, na=False).sum()), k)
                    for k in kw), reverse=True)
    top = ', '.join(f'{k}={v}' for v, k in hitkw if v) or '无'
    note = (f'摘要为空 {nb} 行、含泛化词 {nv} 行；泛化词命中: {top}'
            f'；全表不同摘要 {int(t[t != ""].nunique())} 种')
    return _je_res(ctx, 'U6', _JE_OK if m.any() else _JE_NONE, m, note=note,
                   fp='文化性简写习惯；外部原文强调本测试只排序不下结论')


def _je_t_U7(ctx):
    miss = _je_has(ctx, 'U7')
    if miss:
        return _je_na(ctx, 'U7', f'缺列角色 {miss}（无审核人列则无法判断是否有人复核）')
    a = _je_blank(ctx['df'][ctx['M']['approver']])
    m = a & ctx['manual']
    tm = int(ctx['manual'].sum())
    note = (f'审核人为空 {int(m.sum())} 行，占手工总体 '
            f'{100.0 * int(m.sum()) / tm if tm else 0:,.2f}%')
    if ctx['M'].get('booker'):
        b = _je_txt(ctx, 'booker')
        p = _je_txt(ctx, 'poster')
        same = int(((b == p) & (b != '') & m).sum())
        note += f'；其中记账人=制单人 {same} 行（做账、记账同一人且无审核）'
    return _je_res(ctx, 'U7', _JE_OK if m.any() else _JE_NONE, m, note=note,
                   fp='系统自动过账本就不需人工审核（**必须先声明 manual_types 分离手工与自动，'
                      '否则本测试会把自动分录全算成缺陷**）；同 U2，人工分录命中即为控制缺陷')


_JE_IMPL = {'T1': _je_t_T1, 'T2': _je_t_T2, 'T3': _je_t_T3, 'T4': _je_t_T4, 'T5': _je_t_T5,
            'T6': _je_t_T6, 'T7': _je_t_T7, 'A1': _je_t_A1, 'A2': _je_t_A2, 'A3': _je_t_A3,
            'A4': _je_t_A4, 'A5': _je_t_A5, 'A6': _je_t_A6, 'C1': _je_t_C1, 'C2': _je_t_C2,
            'C3': _je_t_C3, 'C4': _je_t_C4, 'C5': _je_t_C5, 'C6': _je_t_C6, 'U1': _je_t_U1,
            'U2': _je_t_U2, 'U3': _je_t_U3, 'U4': _je_t_U4, 'U5': _je_t_U5, 'U6': _je_t_U6,
            'U7': _je_t_U7}


def je_tests(df, cols=None, tests=None, manual_types=None, params=None,
             baseline_df=None, top_hits=200, quiet=False):
    """跑 JE 凭证测试族：26 项，四家族 = 时序 7 / 金额 6 / 科目 6 / 过账人与审批 7。

    **清单以 `_JE_SPEC` 为准**：外部原文的 25 项清单在落地时按序时账可得字段做了
    合并与改写（例如"关账后过账"缺关账日历，T1 只能用"凭证日期与过帐日期跨期间"
    近似并如实标注），另加本地两项——U7 审核人缺失、C5 冻结主体。

    与 scan_anomalies 的分工：scan_anomalies 是"任意单表的通用初筛"，本族是
    **专门吃序时账/凭证明细**的家族，测试项直接对应 PCAOB AS 2401 与 ISA 240.32(a)
    列举的特征，且输出按四家族组织、可直接进 SA 240 底稿。

    参数
      cols           列角色覆盖，如 {'poster': '录单人'}；先用默认映射看打印结果再决定
      tests          只跑指定测试，如 ['U2','U7','C5']；默认全跑
      manual_types   手工凭证类型清单（如 ['SA']）。**强烈建议提供**——不提供则全量
                     当手工总体跑，自动分录会把 U7/T2 等测试的结果彻底带偏，函数会打印口径缺陷
      params         阈值与关键词覆盖；thresholds/metrics/terminated/sod_conflicts/
                     expected_posters/holidays 未提供时对应测试如实报 ✗ 不可做
      baseline_df    基线期序时账（上一年度），供 C1/C6 用；不提供则用自基线并声明局限
      top_hits       命中明细表最多返回多少行（按金额降序）

    返回 dict：'表'(汇总) / '明细'(命中行) / 'line_hits'(每行命中哪些测试的布尔矩阵，
    供 je_score 复用，不必重跑) / '列映射' / '口径' / '不可做清单'。
    """
    M = je_map_cols(df, cols, quiet=quiet)
    ctx = _je_ctx(df, M, params, manual_types)
    if baseline_df is not None:
        bM = je_map_cols(baseline_df, cols, quiet=True)
        bctx = _je_ctx(baseline_df, bM, params, manual_types)
        ctx['base_acct_cnt'] = bctx['acct'].value_counts() if bctx['acct'] is not None else None
        bsig = bctx['df'].assign(_k=bctx['key'], _a=bctx['acct']).groupby('_k')['_a'] \
            .apply(lambda s: '|'.join(sorted(set(s.astype(str)))))
        ctx['base_pair_cnt'] = bsig.value_counts()
    ids = list(_JE_SPEC) if tests is None else [t for t in tests if t in _JE_SPEC]
    unknown = [t for t in (tests or []) if t not in _JE_SPEC]
    if unknown:
        raise ValueError(f'未知测试 id {unknown}；可用: {list(_JE_SPEC)}')
    res, line_hits = [], {}
    for tid in ids:
        try:
            r = _JE_IMPL[tid](ctx)
        except Exception as e:                      # 单个测试崩不许带垮整族
            r = _je_na(ctx, tid, f'执行异常 {type(e).__name__}: {e}')
        line_hits[tid] = r.pop('_mask')
        res.append(r)
    T = pd.DataFrame(res)
    if '缺' not in T:                 # 全部测试都跑了 → 没有'缺'列
        T['缺'] = ''
    else:                             # 只有 ✗ 项才填，其余留 NaN 会打印成一列 nan
        T['缺'] = T['缺'].fillna('')
    LH = pd.DataFrame(line_hits, index=df.index)
    if not quiet:
        print(f'\n══ je_tests：{len(ids)} 项测试（四家族）══')
        print(f'  总体: {len(df):,} 行 / {ctx["n_entries"]:,} 张凭证；'
              f'手工总体 {int(ctx["manual"].sum()):,} 行')
        print(f'  手工/自动口径: {ctx["manual_src"]}')
        show = T.drop(columns=[c for c in ('假阳性提示',) if c in T])
        show = _je_fmt(show, money=['命中金额', '占手工行%'], ints=['命中行'])
        print(show.to_markdown(index=False, disable_numparse=True))
        st = T['状态'].value_counts()
        print(f'\n  状态分布: ' + ', '.join(f'{k}={v}' for k, v in st.items()))
        na = T[T['状态'] == _JE_NA]
        if len(na):
            print(f'\n  ✗ 不可做 {len(na)} 项（**未覆盖范围，必须在底稿如实声明**）:')
            for _, r in na.iterrows():
                print(f'    {r["测试"]} {r["名称"]} —— {r["口径/说明"].replace("不可做原因：", "")}')
        deg = T[T['状态'] == _JE_DEG]
        if len(deg):
            print(f'\n  ⊘ 降级 {len(deg)} 项（用代理指标，结论强度受限）: '
                  + ', '.join(f'{r["测试"]}' for _, r in deg.iterrows()))
        print('\n  假阳性提示（逐项，判读时必读）:')
        for _, r in T.iterrows():
            if r['状态'] in (_JE_OK, _JE_DEG) and r['假阳性提示'] != '—':
                print(f'    {r["测试"]}: {r["假阳性提示"]}')
    hit_any = LH.any(axis=1)
    cols_out = [c for c in ['key', 'post_date', 'doc_date', 'poster', 'approver', 'acct',
                            'acct_desc', 'desc', 'party', 'doc_type'] if M.get(c) or c == 'key']
    det = pd.DataFrame({'凭证主键': ctx['key']})
    for c in cols_out:
        if c == 'key':
            continue
        det[_JE_ROLE_CN.get(c, c)] = (ctx[c] if c in ('post_date', 'doc_date')
                                      else _je_txt(ctx, c))
    det['金额'] = ctx['amt']
    det['命中测试'] = LH.apply(lambda r: ','.join([k for k, v in r.items() if v]), axis=1)
    det['命中数'] = LH.sum(axis=1)
    det = det[hit_any].sort_values('金额', key=lambda s: s.abs(), ascending=False)
    return {'表': T, '明细': det.head(top_hits), '命中总行数': int(hit_any.sum()),
            'line_hits': LH, '列映射': M, '口径': ctx['manual_src'],
            '不可做清单': [f'{r["测试"]} {r["名称"]}' for _, r in T.iterrows()
                          if r['状态'] == _JE_NA],
            '降级清单': [f'{r["测试"]} {r["名称"]}' for _, r in T.iterrows()
                        if r['状态'] == _JE_DEG],
            '命中行数': {r['测试']: int(r['命中行']) for _, r in T.iterrows()},
            '命中金额': {r['测试']: float(r['命中金额']) for _, r in T.iterrows()}}


def je_profile(df, cols=None, tb=None, tb_acct=None, tb_debit=None, tb_credit=None,
               manual_types=None, params=None, quiet=False):
    """JE 测试的**前置闸**：先证明这份序时账完整、口径清楚，再谈跑哪些测试。

    外部原文把这一步放在所有测试之前，理由是"完整性证明做不出来，后面所有命中率
    都是对一个未知总体的比率"。三项完整性检查：
      ① 借贷平衡——按凭证主键聚合，每张凭证借方合计应等于贷方合计；
      ② 期间一致——过帐期间/会计年度字段应与过帐日期所属期间一致；
      ③ 勾稽科目余额表——序时账按科目汇总的本期发生额应等于科目余额表发生额。
         **需要调用方传 tb=**（科目余额表）；不传则如实报"未执行"，并说明这一项
         正是"找出没人导出来的那批分录"的检查，跳过它意味着总体完整性未经证明。

    另附：规模与期间、凭证类型分布（供声明 manual_types）、关键字段缺失率
    （直接决定 26 个测试里哪些能做）、制单人/审核人/记账人分布与审核人缺失率、
    科目大类分布。返回 dict，所有数字均为实算。
    """
    M = je_map_cols(df, cols, quiet=quiet)
    ctx = _je_ctx(df, M, params, manual_types)
    out = {'列映射': M, '行数': len(df), '凭证数': ctx['n_entries'],
           '手工口径': ctx['manual_src']}
    def _pr(*a, **k):
        """quiet 只抑制打印，**不得抑制计算**（见模块 changelog v2.1.4 补丁⑩）。"""
        if not quiet:
            print(*a, **k)

    if True:      # 原写法把整块计算包在 `if not quiet:` 里 → quiet=True 时返回的 dict
                  # 缺键，调用方会误读成"检查通过"。此处保留原缩进以免大段反缩进出错。
        _pr('══ je_profile：JE 测试前置闸（先证完整性，再谈命中率）══')
        d = ctx['d']
        _pr(f'  规模: {len(df):,} 行 / {ctx["n_entries"]:,} 张凭证 / '
              f'{len(df.columns)} 列')
        if d is not None and d.notna().any():
            _pr(f'  期间: {d.min().date()} ~ {d.max().date()}'
                  f'（取自 {M["post_date"] or M["doc_date"]}）；日期缺失 {int(d.isna().sum()):,} 行')
        _pr(f'  金额: 借正贷负合计 {float(ctx["amt"].sum()):,.2f}；'
              f'绝对值合计 {float(ctx["absamt"].sum()):,.2f}')
        if M.get('debit') and M.get('credit'):
            _dr = pd.to_numeric(ctx['df'][M['debit']], errors='coerce').fillna(0)
            _cr = pd.to_numeric(ctx['df'][M['credit']], errors='coerce').fillna(0)
            red = int(((_dr < 0) | (_cr < 0)).sum())
            _pr(f'  发生额口径: {M["debit"]} 合计 {float(_dr.sum()):,.2f} / '
                  f'{M["credit"]} 合计 {float(_cr.sum()):,.2f}'
                  f'（两者相加 {float(_dr.sum() + _cr.sum()):,.2f}）')
            if red:
                _pr(f'  **红字（负数）分录 {red:,} 行** → sum|带符号金额| 会大于借+贷合计'
                      f'（本表 {float(ctx["absamt"].sum()):,.2f} vs '
                      f'{float(_dr.sum() + _cr.sum()):,.2f}）；因此借贷发生额一律直接汇总借/贷列，'
                      '不得按带符号金额的正负拆分')

        # ── 完整性检查 ① 借贷平衡 ──
        _pr('\n  ── 完整性检查 ① 借贷平衡（按凭证主键）──')
        n_tot = int(ctx['total_rows'].sum())
        if n_tot:
            _pr(f'    已剔除合计/小计行 {n_tot} 行（标识字段全空但金额非零）：'
                  f'金额绝对值 {float(ctx["absamt"][ctx["total_rows"]].sum()):,.2f}')
        nodoc = ctx['valid'] & _je_blank(ctx['df'][ctx['M']['doc_no']]) if ctx['M'].get('doc_no') \
            else pd.Series(False, index=ctx['df'].index)
        if int(nodoc.sum()):
            _pr(f'    **有科目号但缺凭证编号 {int(nodoc.sum())} 行**（无法归入任何凭证，'
                  f'金额绝对值 {float(ctx["absamt"][nodoc].sum()):,.2f}）'
                  '——数据质量问题，须向被审单位问明来源，**不当作合计行剔除**')
        bal = ctx['amt'][ctx['valid']].groupby(ctx['key'][ctx['valid']]).sum()
        tol = 0.01
        bad = bal[bal.abs() > tol]
        _pr(f'    不平衡凭证 {len(bad):,} / {len(bal):,} 张'
              f'（容差 {tol}）；不平衡额绝对值合计 {float(bad.abs().sum()):,.2f}')
        if len(bad):
            top = bad.reindex(bad.abs().sort_values(ascending=False).index).head(5)
            for k, v in top.items():
                _pr(f'      {k}  差额 {v:,.2f}')
            _pr('    **不平衡凭证是控制缺陷或导出不完整的直接证据，须先解释再跑测试**')
        out['不平衡凭证数'], out['不平衡金额'] = len(bad), float(bad.abs().sum())

        # ── 完整性检查 ② 期间一致 ──
        _pr('\n  ── 完整性检查 ② 期间字段与日期一致 ──')
        if ctx['post_date'] is not None and M['period']:
            per = pd.to_numeric(df[M['period']], errors='coerce')
            # 必须先过 valid（剔合计行）且两侧非空：NaN != NaN 在 pandas 里是 True，
            # 旧写法的 .fillna(False) 挡不住，合计行与空日期行会被算成"不一致"（补丁⑮）
            _cmp = ctx['valid'] & per.notna() & ctx['post_date'].notna()
            mis_p = int((per[_cmp] != ctx['post_date'][_cmp].dt.month).sum())
            _pr(f'    过帐期间 ≠ 过帐日期月份: {mis_p:,} 行'
                f'（参与比较 {int(_cmp.sum()):,} 行；因合计行或两侧缺值排除 '
                f'{len(df) - int(_cmp.sum()):,} 行）')
            out['期间不一致行'] = mis_p
            out['期间比较行数'] = int(_cmp.sum())
        else:
            _pr('    未执行（缺 过帐期间 或 过帐日期 列）')
            out['期间不一致行'] = None
        if M['fy'] and ctx['post_date'] is not None:
            fy = pd.to_numeric(df[M['fy']], errors='coerce')
            _cmpy = ctx['valid'] & fy.notna() & ctx['post_date'].notna()
            mis_y = int((fy[_cmpy] != ctx['post_date'][_cmpy].dt.year).sum())
            _pr(f'    会计年度 ≠ 过帐日期年份: {mis_y:,} 行'
                f'（参与比较 {int(_cmpy.sum()):,} 行；因合计行或两侧缺值排除 '
                f'{len(df) - int(_cmpy.sum()):,} 行）')
            out['年度不一致行'] = mis_y
            out['年度比较行数'] = int(_cmpy.sum())

        # ── 完整性检查 ③ 勾稽科目余额表 ──
        _pr('\n  ── 完整性检查 ③ 勾稽科目余额表 ──')
        if tb is None:
            _pr('    **未执行**：调用方未传 tb=（科目余额表）。')
            _pr('    这一项是"找出没人导出来的那批分录"的检查——外部原文记载某行首年')
            _pr('    漏了 140 笔顶层调整分录，正是靠这项对出来的。跳过它意味着')
            _pr('    **总体完整性未经证明，所有命中率都只是对"已导出部分"的比率**。')
            out['勾稽科目余额表'] = '未执行（未提供 tb=）'
        elif not M['acct']:
            _pr('    未执行：序时账缺科目编号列，无法按科目汇总')
            out['勾稽科目余额表'] = '未执行（序时账缺科目列）'
        else:
            vd = ctx['valid'] & (ctx['acct'].astype(str).str.strip() != '')
            # 借/贷发生额**必须直接汇总借方列与贷方列**，不能用带符号金额的正负拆分：
            # 真数据里有红字（负数）分录，按符号拆会把红字整体算到对面去。
            # 历史项目 2023 实测：按符号拆差异 461 亿（相对 3.7e-1），直接汇总差异 24.1 万（相对 2.0e-6）。
            if M.get('debit') and M.get('credit'):
                _d = pd.to_numeric(ctx['df'][M['debit']], errors='coerce').fillna(0)[vd]
                _c = pd.to_numeric(ctx['df'][M['credit']], errors='coerce').fillna(0)[vd]
                gl = pd.DataFrame({'_a': ctx['acct'][vd].values, '借方': _d.values,
                                   '贷方': _c.values}).groupby('_a').sum()
                gl_src = f'直接汇总 {M["debit"]} / {M["credit"]} 两列'
            else:
                gl = ctx['amt'][vd].groupby(ctx['acct'][vd]).agg(
                    借方=lambda x: float(x[x > 0].sum()), 贷方=lambda x: float(-x[x < 0].sum()))
                gl_src = ('**降级**：表内无独立借方/贷方列，只能按带符号金额的正负拆分'
                          '——若存在红字（负数）分录，本项勾稽结果不可用')
                _pr(f'    {gl_src}')
            ac, dc, cc = tb_acct or '科目编号', tb_debit or '借方发生额', tb_credit or '贷方发生额'
            for c, nm in [(ac, '科目列'), (dc, '借方发生额列'), (cc, '贷方发生额列')]:
                if c not in tb.columns:
                    raise ValueError(f'tb 缺{nm} {c!r}；实有列 {list(tb.columns)[:14]}。'
                                     f'可用 tb_acct=/tb_debit=/tb_credit= 指定')
            t = tb.copy()
            # 两侧必须走同一个规范化：序时账侧科目编号已是 _je_norm_id 结果（去了 .0 尾巴），
            # 余额表侧若用 astype(str) 会保持 '1002010010.0' → 键永不相等，勾稽全是假不一致。
            t['_a'] = _je_norm_id(t[ac])
            # 余额表同样有合计行（历史项目真数据：1 行全空标识、借=贷=61,944,850,000.00）。
            # 不剔会把差异从 262.62 元抬到 1,700 亿，整项检查变噪声。
            tb_tot = t['_a'].astype(str).str.strip() == ''
            if int(tb_tot.sum()):
                tj = pd.to_numeric(t[dc], errors='coerce').fillna(0)[tb_tot].sum()
                tc = pd.to_numeric(t[cc], errors='coerce').fillna(0)[tb_tot].sum()
                _pr(f'    余额表侧剔除合计/小计行 {int(tb_tot.sum())} 行'
                      f'（借 {float(tj):,.2f} / 贷 {float(tc):,.2f}）')
                t = t[~tb_tot]
            t = t.groupby('_a').agg(**{'tb借': (dc, lambda s: pd.to_numeric(s, errors='coerce').sum()),
                                       'tb贷': (cc, lambda s: pd.to_numeric(s, errors='coerce').sum())})
            j = gl.join(t, how='outer').fillna(0.0)
            j['借方差'] = (j['借方'] - j['tb借']).abs()
            j['贷方差'] = (j['贷方'] - j['tb贷']).abs()
            j['总差'] = j['借方差'] + j['贷方差']
            # 净额口径（借−贷）：红字冲销在序时账与余额表里的列示位置常常不同，
            # 毛额对不上但净额对得上 → 是口径差异不是错账，必须分开报。
            j['净差'] = ((j['借方'] - j['贷方']) - (j['tb借'] - j['tb贷'])).abs()
            bad2 = j[(j['借方差'] > 0.01) | (j['贷方差'] > 0.01)]
            diff_abs = float(bad2['借方差'].sum() + bad2['贷方差'].sum())
            base_abs = float(j['tb借'].sum() + j['tb贷'].sum()) or 1.0
            rel = diff_abs / base_abs
            net_bad = j[j['净差'] > 0.01]
            net_abs = float(net_bad['净差'].sum())
            rel_net = net_abs / base_abs
            gross_only = j[(j['总差'] > 0.01) & (j['净差'] <= 0.01)]
            _pr(f'    科目数: 序时账 {len(gl)} / 余额表 {len(t)} / 并集 {len(j)}')
            _pr(f'    **毛额口径**（借方、贷方分别比）不一致 {len(bad2)} 个科目；'
                  f'差异绝对值 {diff_abs:,.2f}；相对差异率 {rel:.3e}')
            _pr(f'    **净额口径**（借−贷）不一致 {len(net_bad)} 个科目；'
                  f'差异绝对值 {net_abs:,.2f}；相对差异率 {rel_net:.3e}')
            _pr('      判读口径：**以净额为准，不要只看毛额**。毛额差里混着红字冲销的列示口径'
                  '差异（序时账把红字记在贷方列、余额表把净额记在借方列），净额差才是真缺口；'
                  '但总比率小也可能是正负差异相互抵消，故仍须逐科目下钻。')
            if len(gross_only):
                _pr(f'      其中 **{len(gross_only)} 个科目"毛额不符但净额相符"** → 属上述列示口径差异，'
                      '**不是错账**；须在底稿写明口径后排除，不得当作缺口上报。')
            if rel_net <= 1e-7:
                _pr(f'      净额相对差异率 {rel_net:.3e} 已属舍入级（≤1e-7）→ 多为导出文本按有效数字'
                      '截断所致：本项目历史项目 2023 用的是 .md 抽取件，金额被截到 7 位有效数字，'
                      '余额表因此出现整千整万的截断值，而序时账是分级明细值。'
                      '**此类差异不可直接作为定量结论，须换原始 XLSX 复核。**')
            _t5 = j[j['总差'] > 0.01].sort_values(['净差', '总差'], ascending=False).head(5)
            if len(_t5):
                _dm = (dict(zip(ctx['acct'], ctx['df'][ctx['M']['acct_desc']].astype(str)))
                       if ctx['M'].get('acct_desc') else {})
                _pr(f'      差异最大的 {len(_t5)} 个科目（按**净差**排序）：')
                for _a, _r in _t5.iterrows():
                    # 标签按**相对量**判：绝对阈值 0.01 在跨量级科目上必然失真
                    # （大额科目的 7 位有效数字舍入噪声就远超 0.01）
                    _nb = max(abs(_r['借方'] - _r['贷方']), abs(_r['tb借'] - _r['tb贷']), 1.0)
                    _rn = _r['净差'] / _nb
                    if _r['净差'] <= 0.01:
                        _tag = '毛额差/净额符→列示口径'
                    elif _rn <= 1e-6:
                        _tag = f'舍入级（净差/净额 {_rn:.1e}）'
                    else:
                        _tag = f'**净额不符→须查**（净差/净额 {_rn:.1e}）'
                    _pr(f'        {str(_a):<12}{str(_dm.get(_a, ""))[:18]:<20}'
                          f'序时账 借{_r["借方"]:,.2f}/贷{_r["贷方"]:,.2f} | '
                          f'余额表 借{_r["tb借"]:,.2f}/贷{_r["tb贷"]:,.2f} | '
                          f'总差 {_r["总差"]:,.2f} / 净差 {_r["净差"]:,.2f}  {_tag}')
            only_tb = sorted(set(t.index) - set(gl.index))
            only_gl = sorted(set(gl.index) - set(t.index))
            # "仅余额表有"里发生额非零的才是真信号：账上有发生、序时账却一行都没有
            nz_tb = [a for a in only_tb
                     if abs(float(j.loc[a, 'tb借'])) > 0.01 or abs(float(j.loc[a, 'tb贷'])) > 0.01]
            if nz_tb:
                amt_nz = float(j.loc[nz_tb, 'tb借'].abs().sum() + j.loc[nz_tb, 'tb贷'].abs().sum())
                _pr(f'    **仅在余额表出现且发生额非零的科目 {len(nz_tb)} 个**'
                      f'（发生额绝对值 {amt_nz:,.2f}）→ 序时账可能缺这批分录，'
                      f'**这是本项检查的主要产出**: {", ".join(nz_tb[:8])}'
                      f'{"…" if len(nz_tb) > 8 else ""}')
            elif only_tb:
                _pr(f'    仅在余额表出现的科目 {len(only_tb)} 个，但发生额均为 0（只有余额）'
                      '→ 不构成序时账缺口')
            if only_gl:
                _pr(f'    仅在序时账出现的科目 {len(only_gl)} 个: {", ".join(only_gl[:8])}')
            out['勾稽科目余额表'] = {'不一致科目数': len(bad2), '表': j,
                                    '借贷发生额口径': gl_src,
                                    '差异绝对值': diff_abs, '相对差异率': rel,
                                    '净额不一致科目数': len(net_bad),
                                    '净额差异绝对值': float(net_bad['净差'].sum()),
                                    '仅毛额不符科目数': len(gross_only),
                                    '仅余额表有': only_tb, '仅余额表有且非零': nz_tb,
                                    '仅序时账有': only_gl}

        # ── 凭证类型分布（供声明 manual_types）──
        if M['doc_type']:
            _pr('\n  ── 凭证类型分布（**据此声明 manual_types，否则手工与自动混跑**）──')
            vc = df[M['doc_type']].astype(str).str.strip().value_counts()
            t = pd.DataFrame({'凭证类型': vc.index, '行数': vc.values})
            t['占比%'] = (100 * t['行数'] / len(df)).round(2)
            g = ctx['df'].assign(_t=df[M['doc_type']].astype(str).str.strip(),
                                 _v=ctx['absamt']).groupby('_t')['_v'].sum()
            t['金额绝对值'] = t['凭证类型'].map(g).round(2)
            _pr(_je_fmt(t, money=['金额绝对值', '占比%'], ints=['行数'])
                  .to_markdown(index=False, disable_numparse=True))
            _pr('    SAP 常见约定（**须与该账套配置核对，不得照搬**）：'
                  'SA=总账科目凭证(手工)、AB=会计凭证、AA=资产、RV=销售开票、'
                  'KR/KZ=供应商发票/付款、DR/DZ=客户、MR=采购发票校验、WL=发货、'
                  'PR=价格变更、ML=物料账。手工通常是 SA/AB/AA。')
            out['凭证类型分布'] = t

        # ── 关键字段缺失率（决定哪些测试能做）──
        _pr('\n  ── 关键角色字段缺失率（缺失率决定 26 个测试里哪些能做）──')
        rows = []
        for role, _, _ in _JE_ROLE_PATS:
            c = M[role]
            used = ', '.join(k for k, v in _JE_SPEC.items() if role in v[3] or role in v[4])
            if c is None:
                rows.append({'角色': role, '中文': _JE_ROLE_CN[role], '列': '—（无此列）',
                             '缺失率%': 100.0, '影响的测试': used or '—'})
            else:
                miss = float(_je_blank(df[c]).mean() * 100)
                rows.append({'角色': role, '中文': _JE_ROLE_CN[role], '列': c,
                             '缺失率%': round(miss, 2), '影响的测试': used or '—'})
        FT = pd.DataFrame(rows)
        _pr(_je_fmt(FT, money=['缺失率%'], width=44)
              .to_markdown(index=False, disable_numparse=True))
        out['字段缺失率'] = FT

        # ── 人与科目 ──
        if M['poster']:
            p = _je_txt(ctx, 'poster')
            _pr(f'\n  制单人 {p[p != ""].nunique()} 人；'
                  f'空 {int((p == "").sum()):,} 行（{100 * float((p == "").mean()):,.2f}%）')
            tv = p[p != ''].value_counts().head(8)
            _pr('    top8: ' + ', '.join(f'{k}={v}' for k, v in tv.items()))
        if M['approver']:
            a = _je_blank(df[M['approver']])
            _pr(f'  审核人缺失 {int(a.sum()):,} 行（{100 * float(a.mean()):,.2f}%）'
                  '  ← 若手工分录也大面积缺失，U7 会是本报告最重的一条')
        if ctx['acct_cls'] is not None:
            g = ctx['df'].assign(_c=ctx['acct_cls'], _v=ctx['absamt']) \
                .groupby('_c').agg(行数=('_v', 'size'), 金额=('_v', 'sum')).reset_index()
            g = g.rename(columns={'_c': '科目大类'}).sort_values('金额', ascending=False)
            g['行占比%'] = (100 * g['行数'] / len(df)).round(2)
            _pr(f'\n  ── 科目大类分布（首位判定，科目表口径={ctx.get("acct_scheme", "2007准则")}，**须与被审单位科目表核对**）──')
            _pr(_je_fmt(g, money=['金额', '行占比%'], ints=['行数'])
                  .to_markdown(index=False, disable_numparse=True))
            if ctx.get('acct_scheme_warn'):
                _pr('    ' + ctx['acct_scheme_warn'])
            out['科目大类'] = g
        _pr('\n  下一步：je_tests(df, manual_types=[...]) → je_score(df, res=...)')
    return out


def je_score(df, cols=None, res=None, weights=None, amount_bands=None,
             manual_types=None, params=None, baseline_df=None, top=30,
             mask_names=False, quiet=False):
    """JE 复合风险评分：把 je_tests 的命中折成凭证级分数并排序，输出检查优先级。

    模型（外部原文，故意做得简单到能向审计委员会解释、能被外审重算）：
      · 每个测试命中即得该测试的权重分（5/4/3/2/1）；
      · 行级命中上卷到凭证——一张凭证里有一行可疑，整张凭证就得那个测试的分（同一
        测试不重复计分）；
      · 金额乘数 1.0/1.5/2.0/3.0 按凭证绝对金额（**不是净额**）分档，避免
        "高分的 200 元排在中等分的 200 万前面"；
      · 只累计**实际跑过**的测试（✓/○/⊘），✗ 不可做的测试不计入可得满分——
        所以另出一个归一化分（实得/可得），这是跨数据集可比的口径（CCH 做法）。

    纪律（三条，缺一条结论就不能用）：
      ① **五分测试每次命中必查，不论总分**（外部原文：自审自批就是控制缺陷，
         与它别的特征多不多无关）——单列强制检查清单；
      ② **金额乘数的阈值必须有来源**。未传 amount_bands → 乘数一律 1.0 并打印
         "大额定性缺失"，此时排序**不代表**审计优先级；
      ③ **模型要自检**：随机抽一批低分凭证一并送查，若查出问题说明权重有漏，
         须回调。返回 '自检抽样' 给出这批凭证号（默认 15 张，可 random_low_n 调）。

    参数 res= 可直接传 je_tests 的返回值，避免重跑 26 个测试。
    mask_names=True 时制单人/审核人姓名按 _mask_pii 掩码（对外发送前必须掩码；
    默认 False 因为姓名就是本测试的证据本体，函数每次都会打印外发提醒）。
    """
    M = je_map_cols(df, cols, quiet=True)
    ctx = _je_ctx(df, M, params, manual_types)
    if res is None:
        res = je_tests(df, cols=cols, manual_types=manual_types, params=params,
                       baseline_df=baseline_df, quiet=True)
    LH, T = res['line_hits'], res['表']
    W = {r['测试']: int(r['权重']) for _, r in T.iterrows()}
    if weights:
        W.update({k: int(v) for k, v in weights.items()})
        print(f'  权重覆盖: {weights}（覆盖理由须写进底稿：外部原文要求每轮按'
              '上一轮的假阳性率与证实率回调权重）')
    ran = {r['测试'] for _, r in T.iterrows() if r['状态'] in _JE_RAN}
    skipped = [r['测试'] for _, r in T.iterrows() if r['状态'] == _JE_NA]
    achiev = sum(W[t] for t in ran)

    # 凭证级：每个测试"该凭证是否有任一行命中"。
    # **评分总体必须与测试总体完全一致**（补丁⑫）：26 项测试每个都 AND 了
    # ctx['manual']，此处若对全部行分组，则合计行（键 '||'）会被当凭证评分、
    # 从未测过的自动凭证全部得 0 分涌入 ④<5分 档（低分自检抽样因此形同虚设）、
    # 且凭证占比% 的分母也错。
    _sel = ctx['manual']
    _key = ctx['key'][_sel]
    ent = (LH.loc[_sel, list(ran)].groupby(_key).max() if ran
           else pd.DataFrame(index=pd.unique(_key)))
    base = pd.Series(0.0, index=ent.index)
    contrib = {}
    for t in sorted(ent.columns):
        pts = ent[t].astype(float) * W[t]
        base = base + pts
        contrib[t] = pts
    ent_abs = (pd.DataFrame({'_k': _key, '_v': ctx['absamt'][_sel]})
               .groupby('_k')['_v'].sum())
    ent_abs = ent_abs.reindex(ent.index).fillna(0.0)

    # 金额乘数
    if amount_bands:
        for k in ('review', 'pm', 'om'):
            if k not in amount_bands:
                raise ValueError(f'amount_bands 需含 review(复核阈值)/pm(执行重要性)/om(总体重要性)，缺 {k}')
        for k in ('review', 'pm', 'om'):
            if not amount_bands.get(k + '_src'):
                print(f'  ⚠ amount_bands[{k}_src] 未声明来源（{amount_bands[k]:,.2f}）——'
                      '重要性水平必须来自审计方案，底稿须补记来源')
        mult = pd.Series(1.0, index=ent.index)
        mult = mult.where(ent_abs < float(amount_bands['review']), 1.5)
        mult = mult.where(ent_abs < float(amount_bands['pm']), 2.0)
        mult = mult.where(ent_abs < float(amount_bands['om']), 3.0)
        msrc = (f'review={amount_bands["review"]:,.2f} / pm={amount_bands["pm"]:,.2f} / '
                f'om={amount_bands["om"]:,.2f}（来源: '
                f'{amount_bands.get("review_src", "未声明")} / '
                f'{amount_bands.get("pm_src", "未声明")} / '
                f'{amount_bands.get("om_src", "未声明")}）')
    else:
        mult = pd.Series(1.0, index=ent.index)
        msrc = ('**未提供 amount_bands → 金额乘数一律 1.0，大额定性缺失**；'
                '此时排序只反映特征多少、不反映审计重要性，不得当作检查优先级直接使用')

    S = pd.DataFrame({'凭证主键': ent.index, '基础分': base.values,
                      '可得满分': float(achiev),
                      '归一化%': ((100 * base / achiev) if achiev else pd.Series(0.0, index=ent.index)).round(2),
                      '金额乘数': mult.values, '凭证金额绝对值': ent_abs.values})
    S['最终分'] = S['基础分'] * S['金额乘数']
    S['命中测试'] = [''] * len(S)
    cm = pd.DataFrame(contrib, index=ent.index) if contrib else None
    if cm is not None:
        S['命中测试'] = cm.apply(
            lambda r: ','.join(f'{c}({int(W[c])}分)' for c in cm.columns if r[c] > 0), axis=1).values
    S['命中五分测试'] = (cm[[c for c in cm.columns if W.get(c) == 5]] > 0).any(axis=1).values \
        if cm is not None and any(W.get(c) == 5 for c in cm.columns) else False

    def _band_abs(x):
        return '①>15分' if x > 15 else ('②10-15分' if x >= 10 else ('③5-10分' if x >= 5 else '④<5分'))

    def _band_norm(x):
        return '①≥50%' if x >= 50 else ('②25-50%' if x >= 25 else ('③10-25%' if x >= 10 else '④<10%'))

    S['绝对分档'] = S['基础分'].map(_band_abs)
    S['归一化分档'] = S['归一化%'].map(_band_norm)
    # 返回的主表必须**按最终分降序**：本函数的产出就是检查优先级，
    # 若留着 groupby 的键序，调用方 head(30) 拿到的是凭证号最小的 30 张
    # 而不是风险最高的 30 张（补丁⑬）。同分按凭证金额绝对值降序。
    S = S.sort_values(['最终分', '凭证金额绝对值'], ascending=False).reset_index(drop=True)
    low_disc = {}          # quiet 下也要有定义；块内会覆写（补丁⑩的同类教训）

    def _pr(*a, **k):
        """quiet 只抑制打印，**不得抑制计算**（见模块 changelog v2.1.4 补丁⑩）。"""
        if not quiet:
            print(*a, **k)

    if True:      # 原写法把整块计算包在 `if not quiet:` 里 → quiet=True 时返回的 dict
                  # 缺键，调用方会误读成"检查通过"。此处保留原缩进以免大段反缩进出错。
        _pr('══ je_score：JE 复合风险评分 ══')
        _pr(f'  **评分总体 {len(S):,} 张凭证**（= 手工总体，与 26 项测试的受测范围一致）；'
            f'全表 {ctx["n_entries"]:,} 张 → 排除 {ctx["n_entries"] - len(S):,} 张'
            '（自动凭证与合计行不在手工测试范围内，**不是"没问题"，是"没测"**）')
        _pr(f'  手工口径: {ctx["manual_src"][:96]}…')
        _pr(f'  实际跑过 {len(ran)} 项测试、可得满分 {achiev} 分；✗ 不可做 {len(skipped)} 项'
              f'{("(" + ",".join(skipped) + ")") if skipped else ""} → 不计入可得满分')
        _pr(f'  金额乘数口径: {msrc}')
        _pr(f'\n  ── 绝对分档（外部原文口径；**仅在全部测试都跑时可比**：'
              f'本次实跑 {len(ran)} / 全族 {len(_JE_SPEC)} 项）──')
        g = S.groupby('绝对分档').agg(凭证数=('基础分', 'size'),
                                     基础分合计=('基础分', 'sum'),
                                     金额绝对值=('凭证金额绝对值', 'sum')).reset_index()
        g['凭证占比%'] = (100 * g['凭证数'] / len(S)).round(2)
        _pr(_je_fmt(g, money=['金额绝对值', '基础分合计', '凭证占比%'], ints=['凭证数'])
              .to_markdown(index=False, disable_numparse=True))
        _pr('\n  ── 归一化分档（实得/可得；**跨数据集可比的口径**）──')
        g2 = S.groupby('归一化分档').agg(凭证数=('基础分', 'size'),
                                       金额绝对值=('凭证金额绝对值', 'sum')).reset_index()
        g2['凭证占比%'] = (100 * g2['凭证数'] / len(S)).round(2)
        _pr(_je_fmt(g2, money=['金额绝对值', '凭证占比%'], ints=['凭证数'])
              .to_markdown(index=False, disable_numparse=True))

        mand = S[S['命中五分测试'] == True]      # noqa: E712  显式布尔比较（Series 用 is True 会全 False）
        _pr(f'\n  ── 强制检查清单：命中任一 5 分测试的凭证 {len(mand):,} 张 ──')
        _pr('    外部原文纪律：五分测试（自审自批 U2 / 离职过账 U4 / 冻结主体 C5 /'
              '跨期过账 T1 / 审核人缺失 U7）**每次命中都必查，不论总分高低**')
        five = [c for c in (cm.columns if cm is not None else []) if W.get(c) == 5]
        if cm is not None and five:
            cnt = {c: int((cm[c] > 0).sum()) for c in five}
            _pr('    分项: ' + ', '.join(f'{k}={v:,}张' for k, v in cnt.items() if v))

        # ── 低区分度警告 ──
        # 一个测试若在评分总体里命中面过广，它已不是在判别异常、而是在描述这份数据的
        # 完整性特征，却仍按权重把一大批凭证的分数推高 → 排序被它主导，而读者看不出来。
        # 历史项目真数据实测：C3（关联方属性为空）命中手工总体的 36.46%、权重 4 分，
        # Top 15 榜里几乎每张都带 C3。外部原文要求每轮按假阳性率与证实率回调权重，
        # 回调之前必须先让人看见是谁在主导。
        _hi = float((params or {}).get('low_disc_rate', 0.20))
        low_disc = {}
        if cm is not None and len(cm):
            low_disc = {t: round(float((cm[t] > 0).mean()), 4) for t in cm.columns}
            _ld = sorted([(t, r) for t, r in low_disc.items() if r > _hi],
                         key=lambda x: -x[1])
            if _ld:
                _pr(f'\n  ── ⚠ 低区分度测试（命中 > {_hi:.0%} 的评分总体）──')
                _pr('    这些测试命中面过广，**已不是在判别异常，而是在描述数据完整性特征**，'
                    '却仍按权重推高一批凭证的分数 → 当前排序被它们主导。'
                    '在按假阳性率/证实率回调权重之前，**不得把排序直接当作检查优先级**。')
                for _t, _r in _ld:
                    _pr(f'      {_t}（{W.get(_t)} 分）命中 {_r:.2%} 的评分总体凭证'
                        f'（{int((cm[_t] > 0).sum()):,} / {len(cm):,} 张）')

        show = S.sort_values(['最终分', '凭证金额绝对值'], ascending=False).head(top).copy()
        first = ctx['df'][_sel].assign(_k=_key)
        info = first.groupby('_k').agg(
            **{'过帐日期': (M['post_date'], 'first') if M['post_date'] else ('_k', 'first')}) \
            if M['post_date'] else None
        for role in ('poster', 'approver', 'doc_type', 'desc'):
            if M.get(role):
                t = first.groupby('_k')[M[role]].first()
                # 空值要显示成'（空）'而不是 'nan'：审核人为空正是 U7 的证据本体
                show[_JE_ROLE_CN[role]] = show['凭证主键'].map(t).fillna('（空）').values
        if info is not None:
            show['过帐日期'] = show['凭证主键'].map(info['过帐日期']).values
        show = show[['凭证主键', '最终分', '基础分', '归一化%', '金额乘数',
                     '凭证金额绝对值', '命中测试'] +
                    [c for c in ['过帐日期', '制单人', '审核人', '凭证类型', '摘要'] if c in show]]
        if mask_names:
            for c in ('制单人', '审核人'):
                if c in show:
                    # **（空）占位符必须原样保留**：先 fillna 再掩码会把它变成 '（**'，
                    # 而审核人为空正是 U7（5 分强制检查项）的证据本体 —— 掩掉它等于
                    # 在审计师最先看的 Top 表里毁掉这条证据（补丁⑭）。
                    show[c] = show[c].map(
                        lambda v: ('（空）' if v == '（空）' else _mask_pii(v))
                        if isinstance(v, str) and v else v)
        _pr(f'\n  ── Top {len(show)} 高风险凭证（按最终分、同分按金额）──')
        show = _je_fmt(show, money=['最终分', '基础分', '归一化%', '金额乘数',
                                    '凭证金额绝对值'], width=44)
        _pr(show.to_markdown(index=False, disable_numparse=True))
        if not mask_names and (M.get('poster') or M.get('approver')):
            _pr('  ⚠ 上表含员工姓名（制单人/审核人）。**对外发送前必须用 mask_names=True 重跑**，'
                  '与 id_collision 的标识值掩码、token 脱敏同一纪律。')
        n_low = int(params.get('random_low_n', 15)) if params else 15
        low = S[S['绝对分档'] == '④<5分']
        samp = low.sample(min(n_low, len(low)), random_state=20260926) if len(low) else low
        _pr(f'\n  ── 模型自检抽样（低分随机 {len(samp)} 张，seed=20260926）──')
        _pr('    外部原文要求：每轮都要送查一批低分凭证，**若查出问题说明模型有漏、权重须回调**。'
              '不查低分就等于假设模型完美。')
        _pr('    ' + (', '.join(samp['凭证主键'].astype(str).head(15)) or '（低分档为空）'))
        out_samp = list(samp['凭证主键'])

    return {'凭证评分': S, '强制检查清单': S[S['命中五分测试'] == True],      # noqa: E712
            '评分总体凭证数': int(len(S)), '全表凭证数': int(ctx['n_entries']),
            '可得满分': float(achiev), '实跑测试': sorted(ran), '不可做测试': skipped,
            '金额乘数口径': msrc, '自检抽样': out_samp,
            '各测试凭证命中率': low_disc,
            '低区分度测试': [t for t, r in low_disc.items()
                           if r > float((params or {}).get('low_disc_rate', 0.20))],
            '贡献分解': cm, '测试汇总': T, '权重': W}
