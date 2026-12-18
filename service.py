"""
TimeKeeper 业务逻辑层
口径（2026-12-08 确认）：
  1. 周窗口固定为「最近一个完整的周一 00:00 ~ 周日 23:59」
  2. 缺失 = 该员工当日没有任何提交记录；异表 = 分支内有工作的员工，日总工时 != 8h
  3. 请假由员工自己填写时长，计入当日总工时
  4. 全部实时计算，不冻结快照
  5. 分支导出 = 该节点整棵子树
"""
import json
import math
from datetime import date, timedelta

import db
from db import (ROLE_ADMIN, ROLE_MANAGER, ROLE_LEADER, ROLE_STAFF,
                COST_FACTOR_MIN, COST_FACTOR_MAX, default_cost_factor,
                node_path, descendant_ids)

STANDARD_HOURS = 8.0

# 员工状态：软停用而不删除，保留历史记录与汇总数据
STATUS_ACTIVE = "active"
STATUS_LEAVE = "leave"
STATUS_RESIGNED = "resigned"
EMPLOYEE_STATUSES = {STATUS_ACTIVE, STATUS_LEAVE, STATUS_RESIGNED}
STATUS_LABELS = {
    STATUS_ACTIVE: "在职",
    STATUS_LEAVE: "休假",
    STATUS_RESIGNED: "离职",
}


def normalize_status(value):
    """把 UI / API / 历史数据中的状态写法归一为内部枚举。"""
    if value is None or value == "":
        return STATUS_ACTIVE
    s = str(value).strip().lower()
    if s in (STATUS_ACTIVE, "在职", "1", "true"):
        return STATUS_ACTIVE
    if s in (STATUS_LEAVE, "休假", "请假", "vacation"):
        return STATUS_LEAVE
    if s in (STATUS_RESIGNED, "离职", "停用", "inactive", "0", "false"):
        return STATUS_RESIGNED
    raise ValueError("员工状态无效：%s" % value)


def normalize_cost_factor(value):
    """校验并归一成本系数，范围 0~1。"""
    if value is None or value == "":
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        raise ValueError("成本系数必须是数字")
    if f < COST_FACTOR_MIN or f > COST_FACTOR_MAX:
        raise ValueError("成本系数必须在 0 到 1 之间")
    return round(f, 2)


WEEKDAY_CN = ["一", "二", "三", "四", "五", "六", "日"]

# 异表工时口径：
#   "all"    = 当天所有项目总工时（默认，符合「工作时长异表」语义）
#   "branch" = 仅当前导出分支内的工时（改成这个即可切换）
ANOMALY_HOURS_BASE = "all"


# ---------------- 时间窗口 ----------------
def last_complete_week(today=None):
    """返回最近一个完整周的 (周一, 周日)。今天为周一/周二时也指向上一周。"""
    today = today or date.today()
    if isinstance(today, str):
        today = date.fromisoformat(today)
    this_monday = today - timedelta(days=today.weekday())
    monday = this_monday - timedelta(days=7)
    return monday, monday + timedelta(days=6)


def week_days(monday):
    """给定周一，返回该周 7 个 date 对象。"""
    return [monday + timedelta(days=i) for i in range(7)]


def allowed_dates(today=None):
    """可补录日期：上一周整周 + 本周一至今天（更早不允许补录）。

    每项含 date / week_start / week_label / label，供前端生成有限下拉。
    """
    today = today or date.today()
    if isinstance(today, str):
        today = date.fromisoformat(today)
    last_monday, _ = last_complete_week(today)
    this_monday = today - timedelta(days=today.weekday())

    out = []

    def add(d, week_start, week_label):
        wd = WEEKDAY_CN[d.weekday()]
        out.append({
            "date": d.isoformat(),
            "week_start": week_start.isoformat(),
            "week_label": week_label,
            "weekday": wd,
            "label": f"{week_label}{wd} {d.isoformat()}",
        })

    # 倒序：今天 → 本周一 → 上周日 → … → 上周一
    d = today
    while d >= this_monday:
        add(d, this_monday, "本周")
        d -= timedelta(days=1)
    d = last_monday + timedelta(days=6)
    while d >= last_monday:
        add(d, last_monday, "上周")
        d -= timedelta(days=1)
    return out


def is_date_allowed(work_date, today=None):
    """提交范围校验：上周一 ~ 今天（含）。"""
    d = date.fromisoformat(work_date) if isinstance(work_date, str) else work_date
    today = today or date.today()
    if isinstance(today, str):
        today = date.fromisoformat(today)
    lower, _ = last_complete_week(today)
    return lower <= d <= today


def parse_week_start(week_start, today=None):
    """week_start 为空则取最近完整周，否则解析 YYYY-MM-DD 并归一到所在周一。"""
    if not week_start:
        return last_complete_week(today)[0]
    d = date.fromisoformat(week_start)
    return d - timedelta(days=d.weekday())


# ---------------- 权限 ----------------
# role 字段可含多个角色（逗号分隔），例如 "leader,manager"；三个管理权限都没有即 staff。
PERMISSIONS = {
    "submit_report":   (ROLE_STAFF, ROLE_LEADER, ROLE_MANAGER, ROLE_ADMIN),
    "edit_tree":       (ROLE_LEADER, ROLE_MANAGER, ROLE_ADMIN),  # Leader/Manager/Admin 均可管项目
    "view_summary":    (ROLE_LEADER, ROLE_MANAGER, ROLE_ADMIN),
    "export_summary":  (ROLE_MANAGER, ROLE_ADMIN),
    "manage_user":     (ROLE_MANAGER, ROLE_ADMIN),  # 用户管理（含角色与汇报关系）
    "manage_leader":   (ROLE_MANAGER, ROLE_ADMIN),  # 兼容旧调用名
    "manage_employee": (ROLE_ADMIN,),
    "view_missing":    (ROLE_LEADER, ROLE_MANAGER, ROLE_ADMIN),  # Staff 无缺失/提醒功能
    "view_reports":    (ROLE_LEADER, ROLE_MANAGER, ROLE_ADMIN),  # 统计报表 Leader/经理/Admin
}


def roles_of(role):
    """把 role 字段解析为角色集合，兼容逗号分隔的多角色与旧的单角色。"""
    if isinstance(role, (set, list, tuple)):
        parts = {str(x).strip() for x in role if str(x).strip()}
    elif role:
        parts = {p.strip() for p in str(role).split(",") if p.strip()}
    else:
        parts = set()
    parts = {p for p in parts if p in db.ROLES}
    if not parts:
        return {ROLE_STAFF}
    # staff 与管理角色互斥：含任一管理角色时去掉 staff
    if parts - {ROLE_STAFF}:
        parts.discard(ROLE_STAFF)
    return parts


def can(role, action):
    roles = roles_of(role) if isinstance(role, str) else set(role or [])
    return bool(roles & set(PERMISSIONS.get(action, ())))


def highest_role(role):
    """多角色时取最高权限角色，用于展示与范围判定。"""
    roles = roles_of(role)
    for r in (ROLE_ADMIN, ROLE_MANAGER, ROLE_LEADER, ROLE_STAFF):
        if r in roles:
            return r
    return ROLE_STAFF


# ---------------- 员工 ----------------
def list_employees(conn, active_only=True, include_deleted=False):
    sql = ("SELECT e.id, e.emp_no, e.name, e.role, e.leader_id, e.status, e.active, e.wecom_id, "
           "e.cost_factor, "
           "(SELECT COUNT(*) FROM employees sub WHERE sub.leader_id = e.id) AS subordinate_count, "
           "l.name AS leader_name FROM employees e "
           "LEFT JOIN employees l ON e.leader_id = l.id")
    filters = []
    if not include_deleted:
        filters.append("e.deleted_at IS NULL")
    if active_only:
        filters.append("e.active = 1")
    if filters:
        sql += " WHERE " + " AND ".join(filters)
    sql += " ORDER BY e.emp_no"
    return [dict(r) for r in conn.execute(sql).fetchall()]


def get_employee(conn, employee_id):
    r = conn.execute("SELECT * FROM employees WHERE id = ?", (employee_id,)).fetchone()
    return dict(r) if r else None


def update_employee(conn, employee_id, roles, leader_id=None, status=None, cost_factor=None):
    """更新员工角色（多角色）、汇报 Leader、在职状态与成本系数。"""
    emp = get_employee(conn, employee_id)
    if not emp or emp["deleted_at"]:
        raise ValueError("员工不存在")

    role_set = roles_of(roles)
    role_str = ",".join(r for r in (ROLE_ADMIN, ROLE_MANAGER, ROLE_LEADER) if r in role_set)
    if not role_str:
        role_str = ROLE_STAFF

    # 成本系数：显式传入优先；未传时若角色变化且原系数仍是旧角色默认值，则跟随新角色
    current_factor = float(emp.get("cost_factor") or 0)
    if cost_factor is None:
        old_default = default_cost_factor(emp["role"])
        new_default = default_cost_factor(role_str)
        if (abs(current_factor - old_default) < 1e-9
                and abs(new_default - old_default) > 1e-9):
            final_factor = new_default
        else:
            final_factor = normalize_cost_factor(current_factor)
    else:
        final_factor = normalize_cost_factor(cost_factor)

    if status is None:
        final_status = normalize_status(emp.get("status") or
                                       (STATUS_ACTIVE if emp["active"] else STATUS_RESIGNED))
    else:
        final_status = normalize_status(status)
    final_active = 1 if final_status == STATUS_ACTIVE else 0

    if leader_id in ("", None, "null", "None"):
        final_leader = None
    else:
        try:
            final_leader = int(leader_id)
        except (TypeError, ValueError):
            raise ValueError("汇报 Leader 无效")
        if final_leader == int(employee_id):
            raise ValueError("员工不能汇报给自己")
        leader = get_employee(conn, final_leader)
        if not leader or leader["deleted_at"]:
            raise ValueError("汇报 Leader 不存在")

    # 在职 → 休假/离职：该用户不再适合作为汇报对象，清空其直接下属的 Leader 字段
    cleared = []
    if final_active == 0 and emp["active"] == 1:
        cleared = [dict(r) for r in conn.execute(
            "SELECT id, emp_no, name FROM employees WHERE leader_id = ? ORDER BY emp_no",
            (int(employee_id),)).fetchall()]
        if cleared:
            conn.execute("UPDATE employees SET leader_id = NULL WHERE leader_id = ?",
                         (int(employee_id),))

    updated = conn.execute(
        "UPDATE employees SET role = ?, leader_id = ?, status = ?, active = ?, "
        "cost_factor = ? WHERE id = ? AND deleted_at IS NULL",
        (role_str, final_leader, final_status, final_active, final_factor, int(employee_id)),
    )
    if not updated.rowcount:
        conn.rollback()
        raise ValueError("员工不存在")
    conn.commit()
    result = get_employee(conn, employee_id)
    result["cleared_subordinates"] = cleared
    return result


def update_employee_role(conn, employee_id, role):
    """兼容旧接口：仅设置单角色。"""
    employee = get_employee(conn, employee_id)
    if not employee:
        raise ValueError("员工不存在")
    return update_employee(conn, employee_id, role, employee["leader_id"])


def delete_employee(conn, employee_id):
    """移除员工账号，保留关联的工时和提醒记录。由调用方管理事务。"""
    employee = get_employee(conn, employee_id)
    if not employee:
        raise ValueError("员工不存在")
    if can(employee["role"], "manage_employee"):
        raise ValueError("管理员账号不能删除")
    if employee["deleted_at"]:
        return
    conn.execute(
        "UPDATE employees SET active = 0, status = 'resigned', leader_id = NULL, "
        "deleted_at = datetime('now') WHERE id = ?", (employee_id,),
    )
    conn.execute("UPDATE employees SET leader_id = NULL WHERE leader_id = ?", (employee_id,))


# ---------------- 缺失/提醒可见范围 ----------------
def scope_employee_ids(conn, viewer):
    """返回查看者在缺失/提醒页面可见的员工 id 集合。

    Admin：所有在职用户；Manager：所有在职非 Admin 用户（普通员工 + Leader + 其他 Manager）；
    Leader：leader_id 指向本人的在职用户；Staff：空集合（无此功能）。
    离职 / 休假用户（active=0）一律跳过，不进入缺失与提醒。
    """
    vroles = roles_of(viewer["role"] if isinstance(viewer, dict) else viewer)
    if ROLE_ADMIN in vroles:
        return {r["id"] for r in conn.execute(
            "SELECT id FROM employees WHERE active = 1").fetchall()}
    if ROLE_MANAGER in vroles:
        all_emps = conn.execute("SELECT id, role FROM employees WHERE active = 1").fetchall()
        return {r["id"] for r in all_emps if ROLE_ADMIN not in roles_of(r["role"])}
    if ROLE_LEADER in vroles:
        vid = viewer["id"] if isinstance(viewer, dict) else None
        if vid is None:
            return set()
        return {r["id"] for r in conn.execute(
            "SELECT id FROM employees WHERE leader_id = ? AND active = 1", (vid,)).fetchall()}
    return set()


# ---------------- 项目树 ----------------
def list_nodes(conn):
    return db.all_nodes(conn)


def add_node(conn, parent_id, name):
    if not name or not name.strip():
        raise ValueError("项目名称不能为空")
    is_leaf = 1  # 新增默认叶子，后续加子节点时自动改
    max_order = conn.execute(
        "SELECT COALESCE(MAX(sort_order), -1) FROM project_nodes WHERE parent_id IS ?",
        (parent_id,),
    ).fetchone()[0]
    cur = conn.execute(
        "INSERT INTO project_nodes(parent_id, name, sort_order, is_leaf) VALUES (?,?,?,?)",
        (parent_id, name.strip(), max_order + 1, is_leaf),
    )
    if parent_id is not None:
        conn.execute("UPDATE project_nodes SET is_leaf = 0 WHERE id = ?", (parent_id,))
    conn.commit()
    return cur.lastrowid


def rename_node(conn, node_id, name):
    if not name or not name.strip():
        raise ValueError("项目名称不能为空")
    conn.execute("UPDATE project_nodes SET name = ? WHERE id = ?", (name.strip(), node_id))
    conn.commit()


def move_node(conn, node_id, new_parent_id):
    if node_id == new_parent_id:
        raise ValueError("不能把节点移到自己下面")
    if new_parent_id is not None:
        ids = descendant_ids(conn, node_id)
        if new_parent_id in ids:
            raise ValueError("不能把节点移到自己的子孙下面")
    conn.execute("UPDATE project_nodes SET parent_id = ? WHERE id = ?",
                 (new_parent_id, node_id))
    if new_parent_id is not None:
        conn.execute("UPDATE project_nodes SET is_leaf = 0 WHERE id = ?", (new_parent_id,))
    conn.commit()


def delete_node(conn, node_id):
    kids = conn.execute(
        "SELECT COUNT(*) FROM project_nodes WHERE parent_id = ?", (node_id,)
    ).fetchone()[0]
    if kids:
        raise ValueError("该节点下有子节点，请先删除子节点")
    used = conn.execute(
        "SELECT COUNT(*) FROM work_records WHERE node_id = ?", (node_id,)
    ).fetchone()[0]
    if used:
        # 历史记录靠 project_path 快照保留，物理删除节点会导致外键约束失败
        # 这里采用逻辑删除：改名加后缀 + 移出树（parent_id = -1 不存在）
        conn.execute("UPDATE project_nodes SET parent_id = -1, name = name || '(已删除)' "
                     "WHERE id = ?", (node_id,))
    else:
        conn.execute("DELETE FROM project_nodes WHERE id = ?", (node_id,))
    conn.commit()


# ---------------- 日报提交 ----------------
def records_for_day(conn, employee_id, work_date):
    rows = conn.execute(
        """SELECT r.*, e.name AS employee_name FROM work_records r
           JOIN employees e ON e.id = r.employee_id
           WHERE r.employee_id = ? AND r.work_date = ?
           ORDER BY r.id""",
        (employee_id, work_date),
    ).fetchall()
    return [dict(r) for r in rows]


def records_for_range(conn, employee_id, date_from, date_to):
    """按日期区间查询记录，按日期 + 提交顺序排列。"""
    rows = conn.execute(
        """SELECT r.*, e.name AS employee_name FROM work_records r
           JOIN employees e ON e.id = r.employee_id
           WHERE r.employee_id = ? AND r.work_date >= ? AND r.work_date <= ?
           ORDER BY r.work_date, r.id""",
        (employee_id, date_from, date_to),
    ).fetchall()
    return [dict(r) for r in rows]


def day_hours(conn, employee_id, work_date, node_ids=None):
    """当日总工时；node_ids 不为空时只统计这些节点（分支口径）。"""
    sql = "SELECT COALESCE(SUM(hours), 0) FROM work_records WHERE employee_id = ? AND work_date = ?"
    args = [employee_id, work_date]
    if node_ids:
        ph = ",".join("?" for _ in node_ids)
        sql += f" AND node_id IN ({ph})"
        args.extend(node_ids)
    return conn.execute(sql, args).fetchone()[0]


def submit_record(conn, employee_id, work_date, node_id, description, hours,
                  work_type="work", overtime_ok=False):
    """新增一条工作记录，返回提示信息（工时不足/超标需确认）。"""
    with conn:
        return _insert_record(conn, employee_id, work_date, node_id, description,
                              hours, work_type, overtime_ok)


def _insert_record(conn, employee_id, work_date, node_id, description, hours,
                   work_type, overtime_ok, defer_overtime=False):
    emp = get_employee(conn, employee_id)
    if not emp or not emp["active"]:
        raise ValueError("员工不存在或已停用")

    node = conn.execute("SELECT * FROM project_nodes WHERE id = ?", (node_id,)).fetchone()
    if not node:
        raise ValueError("工作项目不存在")

    description = (description or "").strip()
    if not description:
        raise ValueError("工作描述为必填项")

    try:
        hours = float(hours)
    except (TypeError, ValueError):
        raise ValueError("工时必须是数字")
    # 允许 0 小时：请假等特殊内容可由员工填 0，仍算「当天已提交」
    # 这样 0h 会进工时异表（-8h）而不是被误判为缺失
    if not math.isfinite(hours) or hours < 0 or hours > 24:
        raise ValueError("工时必须在 0~24 之间")

    if work_type not in ("work", "leave"):
        raise ValueError("工作类型只能是 work 或 leave")

    d = date.fromisoformat(work_date)
    if not is_date_allowed(d):
        raise ValueError("只能补录本周及上一周的记录，更早日期不可补录")

    path = node_path(conn, node_id)
    before = day_hours(conn, employee_id, work_date)
    after = before + hours

    if after > STANDARD_HOURS and not (overtime_ok or defer_overtime):
        return {
            "saved": False,
            "need_confirm": True,
            "message": f"当日累计 {after:g}h 已超过 {STANDARD_HOURS:g}h，请确认后提交",
            "day_total": after,
        }

    conn.execute(
        """INSERT INTO work_records
           (employee_id, work_date, node_id, project_path, description, hours, work_type, overtime_ok)
           VALUES (?,?,?,?,?,?,?,?)""",
        (employee_id, work_date, node_id, path, description, hours, work_type,
         1 if overtime_ok else 0),
    )
    if after < STANDARD_HOURS:
        msg = f"已保存。当日累计 {after:g}h，不足 {STANDARD_HOURS:g}h"
    elif after > STANDARD_HOURS:
        msg = f"已保存。当日累计 {after:g}h（已确认超时）"
    else:
        msg = f"已保存。当日累计 {after:g}h"
    return {"saved": True, "need_confirm": False, "message": msg, "day_total": after}


def submit_week(conn, employee_id, week_start, records, overtime_ok=False):
    """校验并一次性保存同一周的工作记录。"""
    days = {item["date"] for item in allowed_dates() if item["week_start"] == week_start}
    if not days:
        raise ValueError("请选择本周或上周")
    if not isinstance(records, list) or not records:
        raise ValueError("请至少填写一条工作记录")

    totals = {}
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        for row in records:
            if not isinstance(row, dict) or not isinstance(row.get("date"), str):
                raise ValueError("工作记录缺少有效日期")
            day = row["date"]
            if day not in days:
                raise ValueError(f"{day} 不在所选周的可填报日期内")
            if not isinstance(row.get("description"), str):
                raise ValueError(f"{day} 工作描述为必填项")
            try:
                node_id = int(row.get("node_id"))
                result = _insert_record(conn, employee_id, day, node_id,
                                        row["description"], row.get("hours"), "work",
                                        overtime_ok, defer_overtime=True)
            except TypeError as exc:
                raise ValueError(f"{day} 请选择工作项目") from exc
            except ValueError as exc:
                raise ValueError(f"{day} {exc}") from exc
            totals[day] = result["day_total"]

        overtime = [f"{day} {total:g}h" for day, total in sorted(totals.items())
                    if total > STANDARD_HOURS]
        if overtime and not overtime_ok:
            conn.rollback()
            return {
                "need_confirm": True,
                "message": f"以下日期累计超过 {STANDARD_HOURS:g}h："
                           f"{'、'.join(overtime)}。确认提交本周记录？",
            }
    short = sum(total < STANDARD_HOURS for total in totals.values())
    message = f"已提交 {len(totals)} 天，共 {len(records)} 条记录"
    if short:
        message += f"。其中 {short} 天累计不足 {STANDARD_HOURS:g}h"
    return {"saved": True, "message": message}


def update_record(conn, record_id, employee_id, work_date, node_id, description,
                  hours, overtime_ok=False):
    """修改已有工作记录，仅允许编辑本人记录；返回与 submit_record 一致的提示结构。"""
    row = conn.execute("SELECT * FROM work_records WHERE id = ?", (record_id,)).fetchone()
    if not row:
        raise ValueError("记录不存在")
    if row["employee_id"] != int(employee_id):
        raise ValueError("只能编辑自己的记录")

    emp = get_employee(conn, employee_id)
    if not emp or not emp["active"]:
        raise ValueError("员工不存在或已停用")

    node = conn.execute("SELECT id FROM project_nodes WHERE id = ?", (node_id,)).fetchone()
    if not node:
        raise ValueError("工作项目不存在")

    description = (description or "").strip()
    if not description:
        raise ValueError("工作描述为必填项")

    try:
        hours = float(hours)
    except (TypeError, ValueError):
        raise ValueError("工时必须是数字")
    if hours < 0 or hours > 24:
        raise ValueError("工时必须在 0~24 之间")

    d = date.fromisoformat(work_date)
    if not is_date_allowed(d):
        raise ValueError("只能补录本周及上一周的记录，更早日期不可补录")

    path = node_path(conn, node_id)
    # 计算目标日累计时先扣掉本记录原来的工时
    before = day_hours(conn, employee_id, work_date)
    if row["work_date"] == work_date:
        before -= row["hours"]
    after = before + hours

    if after > STANDARD_HOURS and not overtime_ok:
        return {
            "saved": False,
            "need_confirm": True,
            "message": f"修改后当日累计 {after:g}h 已超过 {STANDARD_HOURS:g}h，请确认后保存",
            "day_total": after,
        }

    conn.execute(
        """UPDATE work_records
           SET work_date=?, node_id=?, project_path=?, description=?, hours=?, overtime_ok=?
           WHERE id=?""",
        (work_date, node_id, path, description, hours, 1 if overtime_ok else 0, record_id),
    )
    conn.commit()

    if after < STANDARD_HOURS:
        msg = f"已保存。当日累计 {after:g}h，不足 {STANDARD_HOURS:g}h"
    elif after > STANDARD_HOURS:
        msg = f"已保存。当日累计 {after:g}h（已确认超时）"
    else:
        msg = f"已保存。当日累计 {after:g}h"
    return {"saved": True, "need_confirm": False, "message": msg, "day_total": after}


def delete_record(conn, record_id, employee_id=None):
    sql = "DELETE FROM work_records WHERE id = ?"
    args = [record_id]
    if employee_id is not None:
        sql += " AND employee_id = ?"
        args.append(employee_id)
    conn.execute(sql, args)
    conn.commit()


# ---------------- 缺失扫描 ----------------
def missing_report(conn, week_start=None, today=None, viewer=None):
    """返回 {week_start, week_end, items:[...]}。
    viewer 不为空时，仅返回其可见范围内的员工缺失信息。"""
    monday = parse_week_start(week_start, today)
    sunday = monday + timedelta(days=6)
    days = [d.isoformat() for d in week_days(monday)]

    employees = list_employees(conn)
    if viewer is not None:
        scope = scope_employee_ids(conn, viewer)
        employees = [e for e in employees if e["id"] in scope]
    rows = conn.execute(
        """SELECT DISTINCT employee_id, work_date FROM work_records
           WHERE work_date >= ? AND work_date <= ?""",
        (days[0], days[-1]),
    ).fetchall()
    submitted = {(r["employee_id"], r["work_date"]) for r in rows}

    items = []
    for emp in employees:
        missing = [d for d in days if (emp["id"], d) not in submitted]
        items.append({
            "employee_id": emp["id"],
            "emp_no": emp["emp_no"],
            "name": emp["name"],
            "role": emp["role"],
            "missing_dates": missing,
            "missing_count": len(missing),
        })
    items.sort(key=lambda x: (x["missing_count"] == 0, x["emp_no"]))
    return {
        "week_start": monday.isoformat(),
        "week_end": sunday.isoformat(),
        "items": items,
    }


def log_reminders(conn, week_start, employee_ids):
    """记录提醒发送；离职/休假用户自动跳过，返回实际条数。"""
    monday = parse_week_start(week_start)
    ids = list(dict.fromkeys(int(x) for x in employee_ids))
    if not ids:
        return 0
    placeholders = ",".join("?" for _ in ids)
    active_ids = {r["id"] for r in conn.execute(
        "SELECT id FROM employees WHERE active = 1 AND id IN (%s)" % placeholders,
        ids).fetchall()}
    for eid in ids:
        if eid not in active_ids:
            continue
        conn.execute(
            "INSERT INTO reminders(week_start, employee_id, missing_dates) VALUES (?,?,?)",
            (monday.isoformat(), eid, "[]"),
        )
    conn.commit()
    return len(active_ids)


# ---------------- 汇总数据 ----------------
def weekly_summary(conn, branch_node_id=None, week_start=None, today=None):
    """
    返回结构化汇总：
      days: [{date, employees:[{emp_no, name, groups:[{path, records:[...]}]}]}]
      anomalies: [{emp_no, name, items:[{date, delta}]}]
    """
    monday = parse_week_start(week_start, today)
    sunday = monday + timedelta(days=6)
    days = week_days(monday)
    date_from, date_to = days[0].isoformat(), days[-1].isoformat()

    if branch_node_id:
        node_ids = descendant_ids(conn, int(branch_node_id))
        branch = conn.execute(
            "SELECT * FROM project_nodes WHERE id = ?", (int(branch_node_id),)
        ).fetchone()
        branch_name = branch["name"] if branch else "全部"
    else:
        node_ids = None
        branch_name = "全部"

    sql = (
        "SELECT r.*, e.emp_no, e.name AS employee_name "
        "FROM work_records r JOIN employees e ON e.id = r.employee_id "
        "WHERE r.work_date >= ? AND r.work_date <= ?"
    )
    args = [date_from, date_to]
    if node_ids:
        ph = ",".join("?" for _ in node_ids)
        sql += f" AND r.node_id IN ({ph})"
        args.extend(node_ids)
    sql += " ORDER BY r.work_date, e.emp_no, r.id"
    rows = conn.execute(sql, args).fetchall()

    # 按 日期 -> 员工 -> 项目路径 分组
    day_map = {}
    for r in rows:
        d = r["work_date"]
        eid = r["employee_id"]
        if d not in day_map:
            day_map[d] = {}
        if eid not in day_map[d]:
            day_map[d][eid] = {
                "employee_id": eid,
                "emp_no": r["emp_no"],
                "name": r["employee_name"],
                "groups": {},
            }
        groups = day_map[d][eid]["groups"]
        path = r["project_path"]
        if path not in groups:
            groups[path] = []
        groups[path].append({
            "description": r["description"],
            "hours": r["hours"],
            "work_type": r["work_type"],
        })

    # 树序索引：让 A./B. 按项目树中的顺序排列
    tree_order = {n["path"]: i for i, n in enumerate(db.all_nodes(conn))}
    prefix = branch_name + "/" if branch_node_id else ""

    out_days = []
    for d in days:
        ds = d.isoformat()
        employees = []
        for eid in sorted(day_map.get(ds, {}), key=lambda k: day_map[ds][k]["emp_no"]):
            e = day_map[ds][eid]
            groups = []
            for path in sorted(e["groups"], key=lambda p: tree_order.get(p, 9999)):
                display = path[len(prefix):] if prefix and path.startswith(prefix) else path
                groups.append({"path": display, "records": e["groups"][path]})
            employees.append({
                "employee_id": eid,
                "emp_no": e["emp_no"],
                "name": e["name"],
                "groups": groups,
            })
        out_days.append({"date": ds, "employees": employees})

    # 异表：只统计「当天在导出分支下有提交记录」的员工-日期组合
    # 完全没提交的日子属于「缺失」，由 missing_report 负责，不重复进异表
    branch_pairs = {(r["employee_id"], r["work_date"]) for r in rows}

    if ANOMALY_HOURS_BASE == "branch":
        hours_rows = conn.execute(
            "SELECT employee_id, work_date, SUM(hours) AS h FROM work_records "
            "WHERE work_date >= ? AND work_date <= ? AND node_id IN (" +
            ",".join("?" for _ in node_ids or [0]) + ") GROUP BY employee_id, work_date",
            [date_from, date_to] + list(node_ids or []),
        ).fetchall()
    else:
        hours_rows = conn.execute(
            "SELECT employee_id, work_date, SUM(hours) AS h FROM work_records "
            "WHERE work_date >= ? AND work_date <= ? GROUP BY employee_id, work_date",
            (date_from, date_to),
        ).fetchall()
    hours_map = {(r["employee_id"], r["work_date"]): r["h"] for r in hours_rows}

    # 历史汇总不受在职状态影响：离职/休假员工的历史记录与异表差异照常展示
    employees_by_id = {e["id"]: e for e in list_employees(conn, active_only=False,
                                                         include_deleted=True)}
    anomaly_by_emp = {}
    for eid, ds in sorted(branch_pairs,
                          key=lambda p: (employees_by_id.get(p[0], {}).get("emp_no", 0), p[1])):
        emp = employees_by_id.get(eid)
        if not emp:
            continue
        h = hours_map.get((eid, ds), 0) or 0
        delta = round(h - STANDARD_HOURS, 2)
        if abs(delta) <= 1e-6:
            continue
        anomaly_by_emp.setdefault(eid, {
            "employee_id": eid,
            "emp_no": emp["emp_no"],
            "name": emp["name"],
            "items": [],
        })["items"].append({"date": ds, "delta": delta})

    anomalies = list(anomaly_by_emp.values())

    return {
        "branch_name": branch_name,
        "week_start": monday.isoformat(),
        "week_end": sunday.isoformat(),
        "days": out_days,
        "anomalies": anomalies,
    }


# ---------------- 统计报表 ----------------
def _optional_date(value, label):
    if value in (None, "", "null"):
        return None
    try:
        return date.fromisoformat(str(value)).isoformat()
    except (TypeError, ValueError):
        raise ValueError(f"{label}日期格式无效，应为 YYYY-MM-DD")


def _date_clause(date_from, date_to):
    """生成可选的日期过滤 SQL 片段与参数；两个日期都可留空表示不限。"""
    df, dt = _optional_date(date_from, "开始"), _optional_date(date_to, "结束")
    if df and dt and df > dt:
        raise ValueError("开始日期不能晚于结束日期")
    parts, args = [], []
    if df:
        parts.append("work_date >= ?")
        args.append(df)
    if dt:
        parts.append("work_date <= ?")
        args.append(dt)
    return (" AND " + " AND ".join(parts) if parts else ""), args, df, dt


def project_hours_tree(conn, branch_node_id=None, date_from=None, date_to=None,
                       use_cost=False):
    """按项目分支结构统计工时。

    每个节点给出 direct_hours（直接挂在该节点上的工时）与 total_hours（含全部子孙的累计工时）。
    父节点累计 = 自身直接工时 + 各子节点累计。日期范围留空表示不限。
    use_cost=True 时，每条工时先乘以对应员工的成本系数再汇总（折算工时）。
    """
    nodes = db.all_nodes(conn)
    branch_name = "全部项目"
    if branch_node_id not in (None, "", "null"):
        bid = int(branch_node_id)
        row = conn.execute("SELECT name FROM project_nodes WHERE id = ?", (bid,)).fetchone()
        if not row:
            raise ValueError("项目分支不存在")
        branch_name = row["name"]
        scope = descendant_ids(conn, bid)
        nodes = [n for n in nodes if n["id"] in scope]

    where, where_args, df, dt = _date_clause(date_from, date_to)
    ids = [n["id"] for n in nodes]
    direct = {i: 0.0 for i in ids}
    if ids:
        ph = ",".join("?" for _ in ids)
        expr = ("COALESCE(SUM(r.hours * COALESCE(e.cost_factor, 1)), 0)"
                if use_cost else "COALESCE(SUM(r.hours), 0)")
        sql = (f"SELECT r.node_id, {expr} AS h FROM work_records r "
               f"LEFT JOIN employees e ON e.id = r.employee_id "
               f"WHERE r.node_id IN ({ph}){where} GROUP BY r.node_id")
        for r in conn.execute(sql, ids + where_args):
            direct[r["node_id"]] = round(r["h"] or 0, 2)

    idset = set(ids)
    children = {}
    for n in nodes:
        children.setdefault(n["parent_id"], []).append(n)

    totals = {}

    def walk(n):
        kid_trees = [walk(c) for c in children.get(n["id"], []) if c["id"] in idset]
        total = round(direct[n["id"]] + sum(k["total_hours"] for k in kid_trees), 2)
        totals[n["id"]] = total
        return {
            "id": n["id"], "name": n["name"], "path": n["path"], "depth": n["depth"],
            "direct_hours": direct[n["id"]], "total_hours": total, "children": kid_trees,
        }

    roots = [n for n in nodes if n["parent_id"] not in idset]
    tree = [walk(n) for n in roots]
    flat = [{
        "id": n["id"], "name": n["name"], "path": n["path"], "depth": n["depth"],
        "direct_hours": direct[n["id"]], "total_hours": totals[n["id"]],
    } for n in nodes]

    return {
        "branch_name": branch_name,
        "date_from": df, "date_to": dt,
        "use_cost": bool(use_cost),
        "tree": tree, "items": flat,
        # 只累加根节点，避免父子树重复计入
        "total_hours": round(sum(x["total_hours"] for x in tree), 2),
    }


def period_series(conn, node_id, period="day", date_from=None, date_to=None,
                  include_desc=True, use_cost=False):
    """单个项目（可含子树）按天/周/月/年聚合的工时变化序列。

    use_cost=True 时每条记录先按员工成本系数折算再分桶汇总。
    """
    nid = int(node_id)
    node = conn.execute("SELECT name FROM project_nodes WHERE id = ?", (nid,)).fetchone()
    if not node:
        raise ValueError("项目不存在")
    if period not in ("day", "week", "month", "year"):
        raise ValueError("周期只能是 day / week / month / year")

    ids = list(descendant_ids(conn, nid)) if include_desc else [nid]
    where, where_args, df, dt = _date_clause(date_from, date_to)
    ph = ",".join("?" for _ in ids)
    expr = "r.hours * COALESCE(e.cost_factor, 1)" if use_cost else "r.hours"
    rows = conn.execute(
        f"SELECT r.work_date, {expr} AS h FROM work_records r "
        f"LEFT JOIN employees e ON e.id = r.employee_id "
        f"WHERE r.node_id IN ({ph}){where}",
        ids + where_args,
    ).fetchall()

    buckets = {}
    for r in rows:
        d = date.fromisoformat(r["work_date"])
        if period == "day":
            key = d.isoformat()
        elif period == "week":
            key = (d - timedelta(days=d.weekday())).isoformat()
        elif period == "month":
            key = d.strftime("%Y-%m")
        else:
            key = d.strftime("%Y")
        buckets[key] = buckets.get(key, 0) + (r["h"] or 0)

    series = [{"key": k, "hours": round(v, 2)} for k, v in sorted(buckets.items())]
    return {
        "node_id": nid, "node_name": node["name"], "period": period,
        "include_desc": bool(include_desc), "use_cost": bool(use_cost),
        "date_from": df, "date_to": dt,
        "series": series,
        "total_hours": round(sum(x["hours"] for x in series), 2),
    }
