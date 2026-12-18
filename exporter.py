"""
TimeKeeper 导出生成器

格式规则：
  牧野工作汇总
  2026-12-7
  1.孙威
  \tA.上位机/MuyeCPS技术支持
  \t\ti.小吴：诊断现场中断状态任务重启上位机丢失问题
  \t\tii.何继帆：分析现场网络配置问题，澄清倍福西门子系统连接等
  \tB.上位机/MuyeCPS-V8：双横刀导出G代码处理Z2转刀指令
  3.老虫
  \tA.WCS/AGV全控制开发
  \t\ti.系统选型
  \t\tii.伺服电机接入
  工作时长异表
  4.彭帆
  2026-12-8 -3h
  2026-12-9 +1h

补充规则（2026-12-08）：
  * 工作描述含换行时，每个非空行成为一条独立内容，汇总中按顺序编号 i. ii. iii. …
    只有一行时不加编号。
  * 某员工当日只有一条内容时，与该员工的编号姓名写在同一行，中间空 2 格。
"""
from datetime import date

ROMAN = ["i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x",
         "xi", "xii", "xiii", "xiv", "xv", "xvi", "xvii", "xviii", "xix", "xx"]


def fmt_date(d):
    """YYYY-M-D，不补零，与需求示例一致。"""
    if isinstance(d, date):
        return f"{d.year}-{d.month}-{d.day}"
    s = str(d)
    y, m, day = s.split("-")
    return f"{int(y)}-{int(m)}-{int(day)}"


def roman(n):
    """1 -> i, 2 -> ii ... 超过 20 用数字。"""
    if 1 <= n <= len(ROMAN):
        return ROMAN[n - 1]
    return str(n)


def letter(n):
    """1 -> A, 2 -> B ... 26 以后用 AA/AB。"""
    s = ""
    while n > 0:
        n, rem = divmod(n - 1, 26)
        s = chr(65 + rem) + s
    return s


def fmt_delta(value):
    """工时偏差：-3h / +1h / -2.5h；0 不输出。"""
    v = round(float(value), 2)
    if abs(v) < 1e-6:
        return "0h"
    if abs(v - int(v)) < 1e-6:
        return f"{int(v):+d}h"
    sign = "+" if v > 0 else "-"
    return f"{sign}{abs(v):g}h"


def desc_lines(description):
    """把一条工作描述按换行拆成内容行，去掉空行与首尾空白。"""
    if description is None:
        return []
    text = str(description).replace("\r\n", "\n").replace("\r", "\n")
    return [line.strip() for line in text.split("\n") if line.strip()]


def flatten_groups(groups):
    """把项目分组展平为 [(path, [内容行, ...]), ...]，空组丢弃。"""
    out = []
    for group in groups or []:
        items = []
        for rec in group.get("records", []):
            items.extend(desc_lines(rec.get("description")))
        if items:
            out.append((group["path"], items))
    return out


def export_text(summary):
    """把 weekly_summary() 的结构化数据渲染为需求格式的文本。"""
    branch = summary.get("branch_name") or "全部"
    lines = [f"{branch}工作汇总"]

    for day in summary.get("days", []):
        active = []
        for emp in day.get("employees", []):
            groups = flatten_groups(emp.get("groups"))
            if groups:
                active.append((emp, groups))
        if not active:
            continue

        lines.append(fmt_date(day["date"]))
        for emp, groups in active:
            who = f"{emp['emp_no']}.{emp['name']}"
            # 当日只有一条内容：和编号姓名同一行，空 2 格，不加 A. 与罗马编号
            if len(groups) == 1 and len(groups[0][1]) == 1:
                path, items = groups[0]
                lines.append(f"{who}  {path}：{items[0]}")
                continue

            lines.append(who)
            for gi, (path, items) in enumerate(groups, start=1):
                prefix = f"\t{letter(gi)}.{path}"
                if len(items) == 1:
                    lines.append(f"{prefix}：{items[0]}")
                else:
                    lines.append(prefix)
                    for ri, item in enumerate(items, start=1):
                        lines.append(f"\t\t{roman(ri)}.{item}")

    anomalies = summary.get("anomalies", [])
    if anomalies:
        lines.append("工作时长异表")
        for a in anomalies:
            lines.append(f"{a['emp_no']}.{a['name']}")
            for item in a["items"]:
                lines.append(f"{fmt_date(item['date'])} {fmt_delta(item['delta'])}")

    return "\n".join(lines)
