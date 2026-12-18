"""
可选：生成最近一个完整周的演示数据，方便启动后直接查看效果。
用法：python demo.py       （追加演示记录）
      python demo.py --reset  （清空记录后重新生成）
正式使用前不要运行，或运行后删掉 data/timekeeper.db 重新开始。
"""
import sys
from datetime import timedelta

import db
import service

WEEK = service.last_complete_week()[0]  # 最近完整周一
CUR_WEEK = WEEK + timedelta(days=7)      # 本周，放多行描述示例


def d(offset):
    return (WEEK + timedelta(days=offset)).isoformat()


def cd(offset):
    return (CUR_WEEK + timedelta(days=offset)).isoformat()


# (姓名, 日期偏移, 项目路径, 描述, 工时, 类型)
DEMO = [
    ("孙威", 0, "牧野/上位机/MuyeCPS技术支持", "诊断现场中断状态任务重启上位机丢失问题", 2, "work"),
    ("孙威", 0, "牧野/上位机/MuyeCPS技术支持", "分析现场网络配置问题，澄清倍福西门子系统连接等", 2, "work"),
    ("孙威", 0, "牧野/上位机/MuyeCPS-V8", "双横刀导出G代码处理Z2转刀指令", 4, "work"),
    ("老虫", 0, "牧野/WCS/AGV全控制开发", "系统选型", 4, "work"),
    ("老虫", 0, "牧野/WCS/AGV全控制开发", "伺服电机接入", 4, "work"),
    ("彭帆", 0, "牧野/MES/MES", "裁切系统排产模块联调", 8, "work"),
    ("孙威", 1, "牧野/上位机/MuyeCPS开发", "CPS 客户端缓存策略优化", 6, "work"),
    ("孙威", 1, "同济大学/有限元软件", "计算结果后处理脚本", 2, "work"),
    ("吴小亮", 1, "牧野/设备管理网站/上位机权限系统", "权限矩阵重构", 8, "work"),
    ("老虫", 1, "牧野/WCS/WCS后端", "任务调度队列压测", 8, "work"),
    ("彭帆", 1, "牧野/MES/MES", "排产模块优化", 5, "work"),
    ("何继帆", 2, "牧野/上位机/MuyeCPS技术支持", "现场网络问题排查", 8, "work"),
    ("彭帆", 2, "牧野/MES/MES", "现场联调", 9, "work"),
    ("张彤", 2, "杂项/请假", "事假", 0, "work"),
    ("孙威", 2, "牧野/上位机/MuyeCPS-V8", "V8 版本发布准备", 8, "work"),
    ("老虫", 3, "牧野/WCS/WCS-AGV", "AGV 路径冲突处理", 8, "work"),
    ("吴小亮", 3, "其他项目/国全", "接口对接会议", 8, "work"),
    ("张彤", 3, "牧野/其他系统/AI文字识别", "识别模型准确率验证", 8, "work"),
    ("何继帆", 4, "牧野/上位机/MuyeCPS流水线对接", "流水线信号对接\n信号时序复测", 8, "work"),
    ("彭帆", 4, "牧野/MES/MES-裁切系统", "裁切参数下发联调", 8, "work"),
]


def main():
    conn = db.connect()
    db.init_schema(conn)
    db.seed(conn)
    if "--reset" in sys.argv:
        conn.execute("DELETE FROM reminders")
        conn.execute("DELETE FROM work_records")
        conn.commit()

    nodes = {n["path"]: n["id"] for n in db.all_nodes(conn)}
    emps = {e["name"]: e["id"] for e in service.list_employees(conn)}

    count = 0
    for name, off, path, desc, hours, wtype in DEMO:
        if path not in nodes or name not in emps:
            print(f"跳过：{name} / {path}")
            continue
        conn.execute(
            """INSERT INTO work_records
               (employee_id, work_date, node_id, project_path, description, hours, work_type, overtime_ok)
               VALUES (?,?,?,?,?,?,?,1)""",
            (emps[name], d(off), nodes[path], path, desc, hours, wtype),
        )
        count += 1
    # 本周示例：同一描述框内换行，验证汇总逐行编号
    CURRENT = [
        ("吴小亮", 0, "牧野/上位机/MuyeCPS技术支持",
         "诊断切片机启动后不执行切割\n检查现场网络配置", 8),
        ("何继帆", 1, "牧野/上位机/MuyeCPS技术支持",
         "分析现场网络配置问题\n澄清倍福西门子系统连接等", 8),
    ]
    for name, off, path, desc, hours in CURRENT:
        if path not in nodes or name not in emps:
            continue
        conn.execute(
            """INSERT INTO work_records
               (employee_id, work_date, node_id, project_path, description, hours, work_type, overtime_ok)
               VALUES (?,?,?,?,?,?,?,1)""",
            (emps[name], cd(off), nodes[path], path, desc, hours, "work"),
        )
        count += 1
    conn.commit()
    print(f"已写入 {count} 条演示记录，周窗口 {WEEK} ~ {WEEK + timedelta(days=6)}")
    print(f"本周多行示例：{CUR_WEEK} ~ {CUR_WEEK + timedelta(days=6)}")
    conn.close()


if __name__ == "__main__":
    main()
