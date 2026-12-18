"""
TimeKeeper 数据层：SQLite 表结构 + 种子数据 + 通用访问函数
零第三方依赖，仅用 Python 标准库。
"""
import sqlite3
import os
from datetime import date

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
DB_PATH = os.path.join(DATA_DIR, "timekeeper.db")

# ---------------- 角色 ----------------
ROLE_ADMIN = "admin"      # 系统管理员（群管理员），最高权限
ROLE_MANAGER = "manager"  # 经理：管理 Leader 权限、点选分支导出
ROLE_LEADER = "leader"    # Leader：增删改工作项目、查看汇总
ROLE_STAFF = "staff"      # 员工：提交日报
ROLES = (ROLE_ADMIN, ROLE_MANAGER, ROLE_LEADER, ROLE_STAFF)

# ---------------- 成本系数 ----------------
# 上限 1；多角色按最高角色取值（admin/manager 同为 1）
COST_FACTOR_BY_ROLE = {
    ROLE_STAFF: 0.4,
    ROLE_LEADER: 0.8,
    ROLE_MANAGER: 1.0,
    ROLE_ADMIN: 1.0,
}
COST_FACTOR_MAX = 1.0
COST_FACTOR_MIN = 0.0


def default_cost_factor(roles):
    """按角色返回缺省成本系数，多角色取最高。"""
    values = [COST_FACTOR_BY_ROLE.get(str(r).strip().lower(), COST_FACTOR_BY_ROLE[ROLE_STAFF])
              for r in str(roles or "").split(",") if r.strip()]
    return max(values) if values else COST_FACTOR_BY_ROLE[ROLE_STAFF]

# ---------------- 项目树种子数据 ----------------
# 结构: (名称, 子节点列表)
PROJECT_TREE = [
    ("牧野", [
        ("上位机", [
            ("MuyeCPS技术支持", []),
            ("MuyeCPS开发", []),
            ("MuyeCPS-V8", []),
            ("MuyeCPS-MES对接", []),
            ("MuyeCPS流水线对接", []),
            ("辅助APP", []),
            ("其他", []),
        ]),
        ("WCS", [
            ("WCS后端", []),
            ("WCS-前端", []),
            ("WCS-AGV", []),
            ("WCS-App", []),
            ("AGV全控制开发", []),
        ]),
        ("PInt", [
            ("PIntMuye", []),
            ("PIntMES", []),
            ("Mypx路径编辑器", []),
        ]),
        ("MES", [
            ("MES", []),
            ("MES-裁切系统", []),
        ]),
        ("设备管理网站", [
            ("设备管理系统", []),
            ("上位机权限系统", []),
            ("上位机授权APP", []),
        ]),
        ("其他系统", [
            ("轮廓检测", []),
            ("AI文字识别", []),
        ]),
    ]),
    ("同济大学", [
        ("有限元软件", []),
        ("苏通大桥", []),
    ]),
    ("PInt", []),
    ("其他项目", [
        ("国全", []),
        ("天文台", []),
        ("昆山乾坤", []),
        ("久章智能", []),
    ]),
    ("杂项", [
        ("请假", []),
        ("内部会议", []),
        ("团建", []),
    ]),
]

# 员工种子：编号 -> 姓名, 角色, 直接汇报的 Leader 编号（可空）
# 角色可多选，用逗号分隔（如 "leader,manager"）；单独 staff 表示普通员工。
EMPLOYEE_SEED = [
    (0, "lsccmcicd", ROLE_ADMIN, None),
    (1, "孙威", ROLE_STAFF, None),
    (2, "卞臻", ROLE_STAFF, None),
    (3, "袁斌", ROLE_STAFF, None), 
    (4, "彭帆", ROLE_STAFF, None),
    (5, "张彤", ROLE_STAFF, None),
    (6, "吴乐宝", ROLE_STAFF, None),
    (7, "张泽兵", ROLE_STAFF, None),
    (8, "雷若迪", ROLE_STAFF, None),
    (9, "唐文承", ROLE_STAFF, None),
    (10, "娄炳麟", ROLE_STAFF, None),
    (11, "杏志豪", ROLE_STAFF, None),
    (12, "马愈龄", ROLE_STAFF, None),
    (13, "杨国浩", ROLE_STAFF, None),
    (14, "王宇灵", ROLE_STAFF, None),
]


def connect():
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_schema(conn):
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS employees (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        emp_no      INTEGER NOT NULL UNIQUE,          -- 员工编号，决定汇总排序
        name        TEXT NOT NULL,
        wecom_id    TEXT UNIQUE,                      -- 企微 userid，预留免登
        role        TEXT NOT NULL DEFAULT 'staff',    -- 可多个角色，逗号分隔；无管理角色即 staff
        leader_id   INTEGER REFERENCES employees(id), -- 直接汇报的 Leader，可为空
        status      TEXT NOT NULL DEFAULT 'active',   -- active / leave / resigned；软停用，不删历史
        active      INTEGER NOT NULL DEFAULT 1,       -- 1=在职；与 status 同步，兼容旧代码
        deleted_at  TEXT,
        cost_factor REAL NOT NULL DEFAULT 0.4,        -- 成本系数 0~1；报表可选用折算工时
        created_at  TEXT NOT NULL DEFAULT (datetime('now','localtime'))
    );

    CREATE TABLE IF NOT EXISTS employee_passwords (
        employee_id INTEGER PRIMARY KEY REFERENCES employees(id) ON DELETE CASCADE,
        password_hash TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS project_nodes (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        parent_id   INTEGER REFERENCES project_nodes(id) ON DELETE CASCADE,
        name        TEXT NOT NULL,
        sort_order  INTEGER NOT NULL DEFAULT 0,
        is_leaf     INTEGER NOT NULL DEFAULT 1,
        created_at  TEXT NOT NULL DEFAULT (datetime('now','localtime'))
    );

    CREATE TABLE IF NOT EXISTS work_records (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        employee_id  INTEGER NOT NULL REFERENCES employees(id),
        work_date    TEXT NOT NULL,                   -- YYYY-MM-DD
        node_id      INTEGER NOT NULL REFERENCES project_nodes(id),
        project_path TEXT NOT NULL,                   -- 路径快照，防树结构变更污染历史
        description  TEXT NOT NULL,
        hours        REAL NOT NULL,
        work_type    TEXT NOT NULL DEFAULT 'work',    -- work / leave
        overtime_ok  INTEGER NOT NULL DEFAULT 0,      -- >8h 已确认
        created_at   TEXT NOT NULL DEFAULT (datetime('now','localtime')),
        updated_at   TEXT NOT NULL DEFAULT (datetime('now','localtime'))
    );
    CREATE INDEX IF NOT EXISTS idx_wr_emp_date ON work_records(employee_id, work_date);
    CREATE INDEX IF NOT EXISTS idx_wr_date ON work_records(work_date);

    CREATE TABLE IF NOT EXISTS reminders (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        week_start    TEXT NOT NULL,                  -- 周起始日 YYYY-MM-DD
        employee_id   INTEGER NOT NULL REFERENCES employees(id),
        missing_dates TEXT NOT NULL,                  -- JSON 数组
        sent_at       TEXT NOT NULL DEFAULT (datetime('now','localtime')),
        status        TEXT NOT NULL DEFAULT 'sent'    -- sent / failed（企微接入后写真实结果）
    );

    CREATE TABLE IF NOT EXISTS settings (
        key   TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );
    """)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(employees)")}
    if "deleted_at" not in columns:
        conn.execute("ALTER TABLE employees ADD COLUMN deleted_at TEXT")
    conn.commit()


def seed(conn, force=False):
    """写入项目树与员工种子数据；force=True 时先清空再写。"""
    if force:
        conn.execute("DELETE FROM reminders")
        conn.execute("DELETE FROM work_records")
        conn.execute("DELETE FROM project_nodes")
        conn.execute("DELETE FROM employees")
        conn.execute("DELETE FROM sqlite_sequence WHERE name IN "
                     "('reminders','work_records','project_nodes','employees')")
        conn.commit()

    if conn.execute("SELECT COUNT(*) FROM project_nodes").fetchone()[0] > 0:
        return False

    # 员工：先建编号->id 映射，再写入（leader_id 引用自身表）
    id_by_no = {}
    for emp_no, name, role, leader_no in EMPLOYEE_SEED:
        cur = conn.execute(
            "INSERT INTO employees(emp_no, name, role, cost_factor) VALUES (?,?,?,?)",
            (emp_no, name, role, default_cost_factor(role)),
        )
        id_by_no[emp_no] = cur.lastrowid
    for emp_no, name, role, leader_no in EMPLOYEE_SEED:
        if leader_no is not None and leader_no in id_by_no:
            conn.execute("UPDATE employees SET leader_id = ? WHERE id = ?",
                         (id_by_no[leader_no], id_by_no[emp_no]))

    # 项目树（递归写入，sort_order 保持声明顺序）
    def insert_nodes(nodes, parent_id=None):
        for idx, (name, children) in enumerate(nodes):
            cur = conn.execute(
                "INSERT INTO project_nodes(parent_id, name, sort_order, is_leaf) "
                "VALUES (?,?,?,?)",
                (parent_id, name, idx, 1 if not children else 0),
            )
            insert_nodes(children, cur.lastrowid)

    insert_nodes(PROJECT_TREE)
    conn.execute("INSERT OR REPLACE INTO settings(key,value) VALUES ('seeded','1')")
    conn.commit()
    return True


def ensure_nodes(conn, tree=None, parent_id=None):
    """增量补齐树中缺失的节点（用于升级已有数据库，不删除任何记录）。
    返回新增节点数。"""
    tree = PROJECT_TREE if tree is None else tree
    added = 0
    for idx, (name, children) in enumerate(tree):
        row = conn.execute(
            "SELECT id FROM project_nodes WHERE parent_id IS ? AND name = ?",
            (parent_id, name),
        ).fetchone()
        if row:
            node_id = row["id"]
        else:
            max_order = conn.execute(
                "SELECT COALESCE(MAX(sort_order), -1) FROM project_nodes WHERE parent_id IS ?",
                (parent_id,),
            ).fetchone()[0]
            cur = conn.execute(
                "INSERT INTO project_nodes(parent_id, name, sort_order, is_leaf) VALUES (?,?,?,?)",
                (parent_id, name, max_order + idx + 1, 1 if not children else 0),
            )
            node_id = cur.lastrowid
            added += 1
        if children:
            added += ensure_nodes(conn, children, node_id)
    if added:
        conn.commit()
    return added


def migrate_v2(conn):
    """
    老库升级：
      - 一级分类「其他」改名为「其他项目」
      - 其下的 请假/内部会议/团建 移到新的一级分类「杂项」
      - 同步刷新所有工作记录的路径快照
    幂等，可重复执行。返回是否做了改动。
    """
    changed = False

    old = conn.execute(
        "SELECT id FROM project_nodes WHERE parent_id IS NULL AND name = '其他'"
    ).fetchone()
    other_project = conn.execute(
        "SELECT id FROM project_nodes WHERE parent_id IS NULL AND name = '其他项目'"
    ).fetchone()

    if old and not other_project:
        conn.execute("UPDATE project_nodes SET name = '其他项目' WHERE id = ?", (old["id"],))
        changed = True
        other_id = old["id"]
    elif other_project:
        other_id = other_project["id"]
    else:
        other_id = None

    # 新的一级分类「杂项」
    misc = conn.execute(
        "SELECT id FROM project_nodes WHERE parent_id IS NULL AND name = '杂项'"
    ).fetchone()
    if not misc:
        max_order = conn.execute(
            "SELECT COALESCE(MAX(sort_order), -1) FROM project_nodes WHERE parent_id IS NULL"
        ).fetchone()[0]
        cur = conn.execute(
            "INSERT INTO project_nodes(parent_id, name, sort_order, is_leaf) VALUES (?,?,?,0)",
            (None, "杂项", max_order + 1),
        )
        misc_id = cur.lastrowid
        changed = True
    else:
        misc_id = misc["id"]

    # 搬家：从「其他项目」下移到「杂项」
    if other_id:
        for name in ("请假", "内部会议", "团建"):
            kid = conn.execute(
                "SELECT id FROM project_nodes WHERE parent_id = ? AND name = ?",
                (other_id, name),
            ).fetchone()
            if not kid:
                # 也可能之前已被误挂到残留的「其他」下
                kid = conn.execute(
                    "SELECT n.id FROM project_nodes n JOIN project_nodes p ON n.parent_id = p.id "
                    "WHERE p.parent_id IS NULL AND p.name = '其他' AND n.name = ?",
                    (name,),
                ).fetchone()
            if kid and kid["id"] != misc_id:
                conn.execute("UPDATE project_nodes SET parent_id = ? WHERE id = ?",
                             (misc_id, kid["id"]))
                changed = True

    # 残留的旧一级「其他」合并到「其他项目」（先迁子节点，避免外键约束）
    dups = conn.execute(
        "SELECT id FROM project_nodes WHERE parent_id IS NULL AND name = '其他'"
    ).fetchall()
    for d in dups:
        target = other_id or misc_id
        for kid in conn.execute(
            "SELECT id FROM project_nodes WHERE parent_id = ?", (d["id"],)
        ).fetchall():
            conn.execute("UPDATE project_nodes SET parent_id = ? WHERE id = ?",
                         (target, kid["id"]))
        conn.execute("DELETE FROM project_nodes WHERE id = ?", (d["id"],))
        changed = True

    if changed:
        conn.commit()

    # 无论结构是否变化，都刷新一次路径快照（确保历史记录显示新路径）
    refreshed = 0
    for r in conn.execute("SELECT id, node_id, project_path FROM work_records").fetchall():
        p = node_path(conn, r["node_id"])
        if p and p != r["project_path"]:
            conn.execute("UPDATE work_records SET project_path = ? WHERE id = ?", (p, r["id"]))
            refreshed += 1
    if refreshed:
        conn.commit()
    return changed or refreshed > 0


def dedupe_nodes(conn):
    """清理同一父节点下的同名重复节点，把记录与子节点重定向到保留项。"""
    rows = conn.execute(
        "SELECT id, parent_id, name FROM project_nodes ORDER BY id"
    ).fetchall()
    seen = {}
    removed = 0
    for r in rows:
        key = (r["parent_id"], r["name"])
        if key in seen:
            keep = seen[key]
            conn.execute("UPDATE project_nodes SET parent_id = ? WHERE parent_id = ?",
                         (keep, r["id"]))
            conn.execute("UPDATE work_records SET node_id = ? WHERE node_id = ?",
                         (keep, r["id"]))
            conn.execute("DELETE FROM project_nodes WHERE id = ?", (r["id"],))
            removed += 1
        else:
            seen[key] = r["id"]
    if removed:
        conn.commit()
    return removed


def migrate_v3(conn):
    """
    老库升级：
      - employees 增加 leader_id 列（直接汇报的 Leader，可空）
      - 按种子数据补齐默认汇报关系（仅对尚未设置过的员工生效，不覆盖用户改动）
      - 把旧的单一角色 staff 保持原样（组合角色由用户管理界面写入）
    幂等，可重复执行。返回是否做了改动。
    """
    changed = False
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(employees)").fetchall()}
    if "leader_id" not in cols:
        conn.execute("ALTER TABLE employees ADD COLUMN leader_id INTEGER REFERENCES employees(id)")
        changed = True

    # 仅对 leader_id 全为空的情况写入默认汇报关系，避免覆盖用户后续调整
    assigned = conn.execute(
        "SELECT COUNT(*) FROM employees WHERE leader_id IS NOT NULL"
    ).fetchone()[0]
    if assigned == 0:
        id_by_no = {r["emp_no"]: r["id"] for r in conn.execute(
            "SELECT emp_no, id FROM employees").fetchall()}
        for emp_no, name, role, leader_no in EMPLOYEE_SEED:
            eid = id_by_no.get(emp_no)
            if eid and leader_no in id_by_no:
                conn.execute("UPDATE employees SET leader_id = ? WHERE id = ?",
                             (id_by_no[leader_no], eid))
                changed = True

    if changed:
        conn.commit()
    return changed


def migrate_v4(conn):
    """
    老库升级：
      - employees 增加 status 列（active / leave / resigned）
      - 原 active=0 的历史停用用户 mapping 为 resigned
      - active 与 status 保持一致，旧代码继续用 active 判断可否登录/填报
    幂等，可重复执行。返回是否做了改动。
    """
    changed = False
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(employees)").fetchall()}
    if "status" not in cols:
        conn.execute("ALTER TABLE employees ADD COLUMN status TEXT NOT NULL DEFAULT 'active'")
        conn.execute("UPDATE employees SET status = 'resigned' WHERE active = 0")
        changed = True

    # 兜底：空值按在职处理（兼容手工改库）
    cur = conn.execute("UPDATE employees SET status = 'active' WHERE status IS NULL OR status = ''")
    changed = changed or cur.rowcount > 0
    # 保证 active 与 status 同步
    cur = conn.execute("UPDATE employees SET active = 1 WHERE status = 'active' AND active != 1")
    changed = changed or cur.rowcount > 0
    cur = conn.execute("UPDATE employees SET active = 0 WHERE status IN ('leave','resigned') AND active != 0")
    changed = changed or cur.rowcount > 0
    conn.commit()
    return changed


def migrate_v5(conn):
    """
    老库升级：
      - employees 增加 cost_factor 列（0~1）
      - 首次升级时按角色回填缺省值：staff 0.4 / leader 0.8 / manager、admin 1
      - 已存在的自定义系数不被覆盖；仅把越界值收敛到 [0,1]
    幂等，可重复执行。返回是否做了改动。
    """
    changed = False
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(employees)").fetchall()}
    if "cost_factor" not in cols:
        conn.execute("ALTER TABLE employees ADD COLUMN cost_factor REAL NOT NULL DEFAULT 0.4")
        for r in conn.execute("SELECT id, role FROM employees").fetchall():
            conn.execute("UPDATE employees SET cost_factor = ? WHERE id = ?",
                         (default_cost_factor(r["role"]), r["id"]))
        changed = True

    cur = conn.execute("UPDATE employees SET cost_factor = 0 WHERE cost_factor IS NULL OR cost_factor < 0")
    changed = changed or cur.rowcount > 0
    cur = conn.execute("UPDATE employees SET cost_factor = 1 WHERE cost_factor > 1")
    changed = changed or cur.rowcount > 0
    conn.commit()
    return changed


def node_path(conn, node_id):
    """返回从根到该节点的斜线分隔路径字符串。"""
    rows = conn.execute(
        """
        WITH RECURSIVE tree(id, name, parent_id, depth) AS (
            SELECT id, name, parent_id, 0 FROM project_nodes WHERE id = ?
            UNION ALL
            SELECT p.id, p.name, p.parent_id, t.depth + 1
            FROM project_nodes p JOIN tree t ON p.id = t.parent_id
        )
        SELECT name FROM tree ORDER BY depth DESC
        """,
        (node_id,),
    ).fetchall()
    return "/".join(r["name"] for r in rows)


def descendant_ids(conn, node_id):
    """返回该节点及其所有子孙的 id 集合（用于分支筛选）。"""
    rows = conn.execute(
        """
        WITH RECURSIVE tree(id) AS (
            SELECT id FROM project_nodes WHERE id = ?
            UNION ALL
            SELECT p.id FROM project_nodes p JOIN tree t ON p.parent_id = t.id
        )
        SELECT id FROM tree
        """,
        (node_id,),
    ).fetchall()
    return {r["id"] for r in rows}


def all_nodes(conn):
    """按树序返回全部节点，附带 parent_id / 深度 / 路径。"""
    rows = conn.execute(
        "SELECT id, parent_id, name, sort_order, is_leaf FROM project_nodes"
    ).fetchall()
    by_parent = {}
    for r in rows:
        by_parent.setdefault(r["parent_id"], []).append(r)
    for lst in by_parent.values():
        lst.sort(key=lambda x: x["sort_order"])

    result = []

    def walk(parent_id, depth):
        for r in by_parent.get(parent_id, []):
            result.append({
                "id": r["id"],
                "parent_id": r["parent_id"],
                "name": r["name"],
                "depth": depth,
                "is_leaf": bool(r["is_leaf"]),
                "path": node_path(conn, r["id"]),
            })
            walk(r["id"], depth + 1)

    walk(None, 0)
    return result


if __name__ == "__main__":
    c = connect()
    init_schema(c)
    created = seed(c)
    migrated = migrate_v2(c)
    migrated_v3 = migrate_v3(c)
    migrated_v4 = migrate_v4(c)
    migrated_v5 = migrate_v5(c)
    added = ensure_nodes(c)
    removed = dedupe_nodes(c)
    print(f"DB: {DB_PATH}")
    print("种子数据已写入" if created else "种子数据已存在，跳过")
    if migrated_v3:
        print("已执行 v3 迁移：employees.leader_id 汇报关系")
    if migrated_v4:
        print("已执行 v4 迁移：employees.status 员工状态")
    if migrated_v5:
        print("已执行 v5 迁移：employees.cost_factor 成本系数")
    if added:
        print(f"增量补齐 {added} 个节点")
    if migrated:
        print("已执行 v2 迁移：其他 → 其他项目 / 杂项")
    if removed:
        print(f"清理重复节点 {removed} 个")
    print(f"员工 {c.execute('SELECT COUNT(*) FROM employees').fetchone()[0]} 人，"
          f"项目节点 {c.execute('SELECT COUNT(*) FROM project_nodes').fetchone()[0]} 个")
    c.close()
