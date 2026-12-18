"""用需求文档给出的示例数据，逐字符校验导出格式。
测试使用独立数据库，绝不碰正式库 data/timekeeper.db。
"""
import os
import sys
import tempfile

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import db
db.DB_PATH = os.path.join(tempfile.gettempdir(), "timekeeper_export_test.db")
if os.path.exists(db.DB_PATH):
    os.remove(db.DB_PATH)

import service
from exporter import export_text, fmt_delta, roman, letter, desc_lines

EXPECTED = """牧野工作汇总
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
4.彭帆  MES/MES：裁切系统排产模块联调
2026-12-8
4.彭帆  MES/MES：排产模块优化
2026-12-9
4.彭帆  MES/MES：现场联调
工作时长异表
4.彭帆
2026-12-8 -3h
2026-12-9 +1h"""


def node_id(conn, path):
    nodes = db.all_nodes(conn)
    for n in nodes:
        if n["path"] == path:
            return n["id"]
    raise KeyError(path)


def emp_id(conn, name):
    r = conn.execute("SELECT id FROM employees WHERE name = ?", (name,)).fetchone()
    return r["id"]


def add(conn, name, day, path, desc, hours, wtype="work"):
    conn.execute(
        """INSERT INTO work_records
           (employee_id, work_date, node_id, project_path, description, hours, work_type, overtime_ok)
           VALUES (?,?,?,?,?,?,?,1)""",
        (emp_id(conn, name), day, node_id(conn, path), path, desc, hours, wtype),
    )


def main():
    conn = db.connect()
    db.init_schema(conn)
    db.seed(conn, force=True)

    # 2026-12-07 起的一周
    add(conn, "孙威", "2026-12-07", "牧野/上位机/MuyeCPS技术支持",
        "小吴：诊断现场中断状态任务重启上位机丢失问题", 2)
    add(conn, "孙威", "2026-12-07", "牧野/上位机/MuyeCPS技术支持",
        "何继帆：分析现场网络配置问题，澄清倍福西门子系统连接等", 2)
    add(conn, "孙威", "2026-12-07", "牧野/上位机/MuyeCPS-V8",
        "双横刀导出G代码处理Z2转刀指令", 4)
    add(conn, "老虫", "2026-12-07", "牧野/WCS/AGV全控制开发", "系统选型", 4)
    add(conn, "老虫", "2026-12-07", "牧野/WCS/AGV全控制开发", "伺服电机接入", 4)
    add(conn, "彭帆", "2026-12-07", "牧野/MES/MES", "裁切系统排产模块联调", 8)

    # 异表数据：彭帆 12-08 5h(-3)，12-09 9h(+1)；张彤 12-09 请假 0h(-8)
    add(conn, "彭帆", "2026-12-08", "牧野/MES/MES", "排产模块优化", 5)
    add(conn, "彭帆", "2026-12-09", "牧野/MES/MES", "现场联调", 9)
    add(conn, "张彤", "2026-12-09", "杂项/请假", "事假", 0)
    conn.commit()

    branch = node_id(conn, "牧野")
    summary = service.weekly_summary(conn, branch_node_id=branch,
                                     week_start="2026-12-07")
    actual = export_text(summary)

    print("=" * 60)
    print(actual)
    print("=" * 60)

    if actual == EXPECTED:
        print("[PASS] 导出格式与需求示例逐字符一致")
    else:
        import difflib
        diff = "\n".join(difflib.unified_diff(
            EXPECTED.splitlines(), actual.splitlines(),
            fromfile="expected", tofile="actual", lineterm=""))
        print("[FAIL] 差异如下：")
        print(diff)
        sys.exit(1)

    # 辅助函数单测
    assert fmt_delta(-3) == "-3h"
    assert fmt_delta(1) == "+1h"
    assert fmt_delta(-2.5) == "-2.5h"
    assert roman(1) == "i" and roman(2) == "ii" and roman(11) == "xi"
    assert letter(1) == "A" and letter(2) == "B"
    assert desc_lines(" 单行 \n\n  ") == ["单行"]
    print("[PASS] 辅助格式函数校验通过")

    conn.close()


def test_multiline():
    """多行描述逐行编号（i./ii./iii.）；单行不加编号。"""
    conn = db.connect()
    db.init_schema(conn)
    db.seed(conn, force=True)

    add(conn, "吴小亮", "2026-12-07", "牧野/上位机/MuyeCPS技术支持",
        "诊断切片机启动后不执行切割\n检查现场网络配置\n复测切割流程", 8)
    conn.commit()

    summary = service.weekly_summary(
        conn, branch_node_id=node_id(conn, "牧野"), week_start="2026-12-07")
    expected = """牧野工作汇总
2026-12-7
2.吴小亮
\tA.上位机/MuyeCPS技术支持
\t\ti.诊断切片机启动后不执行切割
\t\tii.检查现场网络配置
\t\tiii.复测切割流程"""
    actual = export_text(summary)
    if actual != expected:
        import difflib
        print("\n".join(difflib.unified_diff(
            expected.splitlines(), actual.splitlines(),
            fromfile="expected", tofile="actual", lineterm="")))
        sys.exit(1)
    print("[PASS] 多行描述逐行编号、单行不加编号")

    conn.close()


def test_dates():
    """补录日期范围与区间查询。"""
    from datetime import date
    days = service.allowed_dates(date(2026, 12, 8))
    assert len(days) == 9, days
    # 倒序：本周二 → 本周一 → 上周日 → … → 上周一，标签带年份
    assert days[0]["date"] == "2026-12-08" and days[0]["label"] == "本周二 2026-12-08"
    assert days[1]["date"] == "2026-12-07" and days[1]["label"] == "本周一 2026-12-07"
    assert days[2]["date"] == "2026-12-06" and days[2]["label"] == "上周日 2026-12-06"
    assert days[-1]["date"] == "2026-11-30" and days[-1]["week_label"] == "上周"
    assert service.is_date_allowed("2026-11-30", today=date(2026, 12, 8))
    assert service.is_date_allowed("2026-12-08", today=date(2026, 12, 8))
    assert not service.is_date_allowed("2026-11-29", today=date(2026, 12, 8))
    assert not service.is_date_allowed("2026-12-09", today=date(2026, 12, 8))

    conn = db.connect()
    db.init_schema(conn)
    db.seed(conn, force=True)
    add(conn, "吴小亮", "2026-12-01", "牧野/MES/MES", "旧记录", 1)
    add(conn, "吴小亮", "2026-12-02", "牧野/MES/MES", "新记录", 2)
    conn.commit()
    rows = service.records_for_range(
        conn, emp_id(conn, "吴小亮"), "2026-12-01", "2026-12-08")
    assert len(rows) == 2 and rows[0]["work_date"] < rows[1]["work_date"]
    print("[PASS] 补录日期范围与区间查询")
    conn.close()


def test_update():
    """编辑记录：正常修改、超时确认、越权与日期范围拦截。"""
    conn = db.connect()
    db.init_schema(conn)
    db.seed(conn, force=True)

    today = service.allowed_dates()[0]["date"]
    add(conn, "吴小亮", today, "牧野/MES/MES", "原描述", 8)
    conn.commit()
    eid = emp_id(conn, "吴小亮")
    rid = conn.execute("SELECT id FROM work_records WHERE employee_id = ?",
                       (eid,)).fetchone()["id"]
    nid = node_id(conn, "牧野/MES/MES")

    r = service.update_record(conn, rid, eid, today, nid, "改后描述", 6)
    assert r["saved"] and r["day_total"] == 6, r
    row = conn.execute("SELECT * FROM work_records WHERE id = ?", (rid,)).fetchone()
    assert row["description"] == "改后描述" and row["hours"] == 6

    r = service.update_record(conn, rid, eid, today, nid, "加班修改", 10)
    assert r["need_confirm"] and not r["saved"], r
    r = service.update_record(conn, rid, eid, today, nid, "加班修改", 10,
                              overtime_ok=True)
    assert r["saved"], r

    try:
        service.update_record(conn, rid, emp_id(conn, "彭帆"), today, nid, "越权", 1)
        assert False, "越权编辑未被拦截"
    except ValueError:
        pass
    try:
        service.update_record(conn, rid, eid, "2000-01-01", nid, "早期", 1)
        assert False, "更早日期未被拦截"
    except ValueError:
        pass

    print("[PASS] 记录编辑：修改、超时确认、越权与日期拦截")
    conn.close()


def test_roles_and_scope():
    """多角色解析、权限判定、汇报关系与缺失可见范围。"""
    conn = db.connect()
    db.init_schema(conn)
    db.seed(conn, force=True)
    db.migrate_v3(conn)

    # 角色解析与互斥
    assert service.roles_of("leader,manager") == {"leader", "manager"}
    assert service.roles_of("staff,leader") == {"leader"}  # staff 与管理角色互斥
    assert service.roles_of("") == {"staff"}
    assert service.highest_role("leader,manager,admin") == "admin"

    # 权限：Leader 可管项目但不可管用户；Manager 可管用户
    assert service.can("leader", "edit_tree") and not service.can("leader", "manage_user")
    assert service.can("manager", "edit_tree") and service.can("manager", "manage_user")
    assert service.can("admin", "manage_user")
    assert not service.can("staff", "view_missing")

    # 汇报关系（种子）：孙威->经理、吴小亮/何继帆->孙威、彭帆/张彤->老虫
    emps = {e["name"]: e for e in service.list_employees(conn)}

    def scope_names(name):
        ids = service.scope_employee_ids(conn, emps[name])
        return {e["name"] for e in emps.values() if e["id"] in ids}

    assert scope_names("孙威") == {"吴小亮", "何继帆"}, scope_names("孙威")
    assert scope_names("老虫") == {"彭帆", "张彤"}, scope_names("老虫")
    assert scope_names("经理") == {"孙威", "老虫", "吴小亮", "何继帆", "彭帆", "张彤", "经理"}
    assert scope_names("管理员") == set(emps.keys())
    assert scope_names("吴小亮") == set()

    # missing_report 按 viewer 过滤：孙威只看得到自己的下属
    week = "2026-12-07"
    rep_all = service.missing_report(conn, week)
    rep_leader = service.missing_report(conn, week, viewer=emps["孙威"])
    all_ids = {i["employee_id"] for i in rep_all["items"]}
    leader_ids = {i["employee_id"] for i in rep_leader["items"]}
    assert leader_ids == {emps["吴小亮"]["id"], emps["何继帆"]["id"]}, leader_ids
    assert leader_ids < all_ids

    # update_employee：多角色 + 改汇报 Leader + 自查环
    sw = emps["孙威"]
    updated = service.update_employee(conn, sw["id"], ["leader", "manager"], emps["经理"]["id"])
    assert set(service.roles_of(updated["role"])) == {"leader", "manager"}
    try:
        service.update_employee(conn, sw["id"], "leader", sw["id"])
        assert False, "自查环未被拦截"
    except ValueError:
        pass

    print("[PASS] 多角色权限、汇报关系与缺失可见范围")
    conn.close()


def test_reports():
    """工时树 rollup（父=子之和）与周期聚合（日/周/月/年）。"""
    conn = db.connect()
    db.init_schema(conn)
    db.seed(conn, force=True)
    db.migrate_v3(conn)

    # 造数据：MuyeCPS技术支持 12/07 3h + 12/08 5h；MuyeCPS开发 12/09 8h
    add(conn, "吴小亮", "2026-12-07", "牧野/上位机/MuyeCPS技术支持", "A", 3)
    add(conn, "吴小亮", "2026-12-08", "牧野/上位机/MuyeCPS技术支持", "B", 5)
    add(conn, "何继帆", "2026-12-09", "牧野/上位机/MuyeCPS开发", "C", 8)
    conn.commit()

    up_id = node_id(conn, "牧野/上位机")
    rep = service.project_hours_tree(conn, up_id)
    by_path = {x["path"]: x for x in rep["items"]}
    assert by_path["牧野/上位机/MuyeCPS技术支持"]["total_hours"] == 8
    assert by_path["牧野/上位机/MuyeCPS开发"]["total_hours"] == 8
    assert by_path["牧野/上位机"]["total_hours"] == 16  # 父 = 两子之和
    assert rep["total_hours"] == 16

    # 日期范围过滤：只取 12/08
    rep2 = service.project_hours_tree(conn, up_id, "2026-12-08", "2026-12-08")
    by2 = {x["path"]: x for x in rep2["items"]}
    assert by2["牧野/上位机/MuyeCPS技术支持"]["total_hours"] == 5
    assert by2["牧野/上位机"]["total_hours"] == 5

    # 周期聚合
    tech_id = node_id(conn, "牧野/上位机/MuyeCPS技术支持")
    day = service.period_series(conn, tech_id, "day")
    assert day["series"] == [
        {"key": "2026-12-07", "hours": 3}, {"key": "2026-12-08", "hours": 5}], day
    week = service.period_series(conn, tech_id, "week")
    assert len(week["series"]) == 1 and week["series"][0]["hours"] == 8
    month = service.period_series(conn, tech_id, "month")
    assert month["series"][0]["key"] == "2026-12"
    year = service.period_series(conn, tech_id, "year")
    assert year["series"][0]["key"] == "2026"
    # 不含子项目：父节点直接工时为 0
    solo = service.period_series(conn, up_id, "day", include_desc=False)
    assert solo["total_hours"] == 0

    print("[PASS] 工时树 rollup 与周期聚合")
    conn.close()


def test_employee_status():
    """员工状态：休假/离职软停用，缺失与提醒自动跳过，历史数据保留。"""
    conn = db.connect()
    db.init_schema(conn)
    db.seed(conn, force=True)
    db.migrate_v4(conn)

    wxl = emp_id(conn, "吴小亮")
    hjn = emp_id(conn, "何继帆")
    sw = emp_id(conn, "孙威")
    before = service.get_employee(conn, wxl)
    assert before["status"] == "active" and before["active"] == 1

    # 设为休假：active 同步为 0，但角色 / Leader / 记录都保留
    updated = service.update_employee(conn, wxl, before["role"], before["leader_id"], "leave")
    assert updated["status"] == "leave" and updated["active"] == 0
    assert service.get_employee(conn, wxl)["role"] == before["role"]
    assert wxl not in {e["id"] for e in service.list_employees(conn)}
    assert wxl in {e["id"] for e in service.list_employees(conn, active_only=False)}

    # 缺失与提醒范围：孙威只看得到其余在职下属
    leader = service.get_employee(conn, sw)
    scope = service.scope_employee_ids(conn, leader)
    assert wxl not in scope and hjn in scope
    rep = service.missing_report(conn, "2026-12-07", viewer=leader)
    ids = {i["employee_id"] for i in rep["items"]}
    assert wxl not in ids and hjn in ids

    # 提醒分发传了休假员工也只记在职者，重复 id 不重复写
    n = service.log_reminders(conn, "2026-12-07", [wxl, hjn, wxl])
    assert n == 1, n
    logged = {r["employee_id"] for r in conn.execute(
        "SELECT employee_id FROM reminders").fetchall()}
    assert logged == {hjn}, logged

    # 恢复在职后重新可见；离职同样跳过；非法状态被拦截
    service.update_employee(conn, wxl, before["role"], before["leader_id"], "active")
    assert service.get_employee(conn, wxl)["active"] == 1
    assert wxl in service.scope_employee_ids(conn, leader)
    service.update_employee(conn, wxl, before["role"], before["leader_id"], "离职")
    assert service.get_employee(conn, wxl)["status"] == "resigned"

    # 历史汇总不受状态影响：休假员工的历史工时异表仍保留
    add(conn, "彭帆", "2026-12-08", "牧野/MES/MES", "排产模块优化", 5)
    conn.commit()
    pf = emp_id(conn, "彭帆")
    before_pf = service.get_employee(conn, pf)
    service.update_employee(conn, pf, before_pf["role"], before_pf["leader_id"], "leave")
    history = service.weekly_summary(conn, week_start="2026-12-07")
    assert any(a["employee_id"] == pf for a in history["anomalies"])

    try:
        service.update_employee(conn, wxl, before["role"], before["leader_id"], "unknown")
        assert False, "非法状态未被拦截"
    except ValueError:
        pass

    print("[PASS] 员工状态：软停用保留历史数据，缺失/提醒自动跳过")
    conn.close()


def test_leader_deactivation_clears_reports():
    """Leader 转休假/离职：清空直接下属 Leader，并返回值供前端提示。"""
    conn = db.connect()
    db.init_schema(conn)
    db.seed(conn, force=True)
    db.migrate_v4(conn)

    sw = emp_id(conn, "孙威")
    wxl = emp_id(conn, "吴小亮")
    hjn = emp_id(conn, "何继帆")
    sw_row = service.get_employee(conn, sw)
    listed = {e["id"]: e for e in service.list_employees(conn)}
    assert listed[sw]["subordinate_count"] == 2

    result = service.update_employee(conn, sw, sw_row["role"], sw_row["leader_id"], "leave")
    assert len(result["cleared_subordinates"]) == 2, result["cleared_subordinates"]
    assert {x["id"] for x in result["cleared_subordinates"]} == {wxl, hjn}
    assert service.get_employee(conn, wxl)["leader_id"] is None
    assert service.get_employee(conn, hjn)["leader_id"] is None
    assert service.scope_employee_ids(conn, service.get_employee(conn, sw)) == set()

    # 再转离职不会重复清空；恢复在职也不会自动恢复原汇报关系
    again = service.update_employee(conn, sw, sw_row["role"], sw_row["leader_id"], "resigned")
    assert again["cleared_subordinates"] == []
    service.update_employee(conn, sw, sw_row["role"], sw_row["leader_id"], "active")
    assert service.get_employee(conn, wxl)["leader_id"] is None

    print("[PASS] Leader 停用清空下属 Leader 并返回提示信息")
    conn.close()


def test_cost_factor():
    """成本系数：角色缺省值、上限校验、自定义值保留、报表折算。"""
    conn = db.connect()
    db.init_schema(conn)
    db.seed(conn, force=True)
    db.migrate_v5(conn)

    def factor(name):
        return service.get_employee(conn, emp_id(conn, name))["cost_factor"]

    # 角色缺省：staff 0.4 / leader 0.8 / manager 1 / admin 1
    assert factor("吴小亮") == 0.4
    assert factor("孙威") == 0.8
    assert factor("经理") == 1.0
    assert factor("管理员") == 1.0
    assert all(e["cost_factor"] is not None for e in service.list_employees(conn))

    # 角色变化时，仍是旧默认值的系数跟随新角色；自定义值不覆盖
    sw = emp_id(conn, "孙威")
    sw_row = service.get_employee(conn, sw)
    r = service.update_employee(conn, sw, ["leader", "manager"], sw_row["leader_id"])
    assert r["cost_factor"] == 1.0, r

    wxl = emp_id(conn, "吴小亮")
    wxl_row = service.get_employee(conn, wxl)
    service.update_employee(conn, wxl, wxl_row["role"], wxl_row["leader_id"], None, 0.55)
    assert factor("吴小亮") == 0.55
    service.update_employee(conn, wxl, "leader", wxl_row["leader_id"])
    assert factor("吴小亮") == 0.55

    try:
        service.update_employee(conn, wxl, "leader", wxl_row["leader_id"], None, 1.2)
        assert False, "成本系数上限未被拦截"
    except ValueError:
        pass

    # 复位为 0.4 / 0.8，下面用整系数验证折算
    service.update_employee(conn, sw, ["leader", "manager"], sw_row["leader_id"], None, 0.8)
    service.update_employee(conn, wxl, "leader", wxl_row["leader_id"], None, 0.4)

    # 报表折算：10h 两种系数 -> 4h + 8h
    add(conn, "吴小亮", "2026-12-07", "牧野/上位机/MuyeCPS技术支持", "A", 10)
    add(conn, "孙威", "2026-12-07", "牧野/上位机/MuyeCPS技术支持", "B", 10)
    conn.commit()
    up_id = node_id(conn, "牧野/上位机")

    raw = service.project_hours_tree(conn, up_id)
    cost = service.project_hours_tree(conn, up_id, use_cost=True)
    assert raw["total_hours"] == 20, raw["total_hours"]
    assert cost["total_hours"] == 12, cost["total_hours"]
    assert cost["use_cost"] is True
    by_path = {x["path"]: x for x in cost["items"]}
    assert by_path["牧野/上位机/MuyeCPS技术支持"]["total_hours"] == 12

    raw_series = service.period_series(conn, up_id, "day")
    cost_series = service.period_series(conn, up_id, "day", use_cost=True)
    assert raw_series["total_hours"] == 20
    assert cost_series["total_hours"] == 12
    assert cost_series["series"] == [{"key": "2026-12-07", "hours": 12}]
    assert cost_series["use_cost"] is True

    print("[PASS] 成本系数默认值、上限校验与报表折算")
    conn.close()


if __name__ == "__main__":
    main()
    test_multiline()
    test_dates()
    test_update()
    test_roles_and_scope()
    test_reports()
    test_employee_status()
    test_leader_deactivation_clears_reports()
    test_cost_factor()
