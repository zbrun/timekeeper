"""
TimeKeeper HTTP API 服务（Python 标准库，零第三方依赖）
启动：python server.py   然后浏览器打开 http://127.0.0.1:8765
"""
import json
import os
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import auth
import db
import service
from exporter import export_text

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
WEB_DIR = os.path.join(BASE_DIR, "web")

# 全局数据库连接（ThreadingHTTPServer 下每个请求独立连接更安全，这里用线程局部）
import threading
_local = threading.local()


def get_conn():
    conn = getattr(_local, "conn", None)
    if conn is None:
        conn = db.connect()
        _local.conn = conn
    return conn


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print("[%s] %s" % (self.log_date_time_string(), fmt % args))

    # ---------- 响应工具 ----------
    def _send(self, status, body, content_type="application/json; charset=utf-8"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False)
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        if self.path.startswith("/api/"):
            self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def ok(self, data=None):
        self._send(200, data if data is not None else {"ok": True})

    def fail(self, code, msg):
        self._send(code, {"ok": False, "error": str(msg)})

    def body(self):
        n = int(self.headers.get("Content-Length", 0))
        if not n:
            return {}
        raw = self.rfile.read(n).decode("utf-8")
        try:
            return json.loads(raw)
        except Exception:
            return {}

    def session_token(self):
        scheme, _, token = self.headers.get("Authorization", "").partition(" ")
        return token if scheme.lower() == "bearer" else ""

    def current_employee(self, conn):
        employee_id = auth.session_employee_id(conn, self.session_token())
        if employee_id is not None:
            employee = service.get_employee(conn, employee_id)
            if employee and employee["active"] and not employee["deleted_at"]:
                return employee
        return None

    def may_update_employee(self, conn, viewer, employee_id, roles):
        if not service.can(viewer["role"], "manage_user"):
            return False
        if service.can(viewer["role"], "manage_employee"):
            return True
        target = service.get_employee(conn, employee_id)
        return (not target or not service.can(target["role"], "manage_employee")) and (
            db.ROLE_ADMIN not in service.roles_of(roles)
        )

    def do_OPTIONS(self):
        self.ok({})

    # ---------- GET ----------
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)
        q = lambda k, d=None: qs.get(k, [d])[0]

        try:
            if path == "/" or path == "/index.html":
                return self.serve_file(os.path.join(WEB_DIR, "index.html"), "text/html; charset=utf-8")

            if path.startswith("/static/"):
                name = os.path.basename(path)
                return self.serve_file(os.path.join(WEB_DIR, name), self.mime(name))

            conn = get_conn()
            viewer = self.current_employee(conn)

            if path == "/api/bootstrap" and not viewer:
                return self.ok({
                    "employees": [{key: emp[key] for key in ("id", "emp_no", "name")}
                                  for emp in service.list_employees(conn)],
                })
            if not viewer:
                return self.fail(401, "请先登录")

            if path == "/api/bootstrap":
                monday, sunday = service.last_complete_week()
                return self.ok({
                    "employees": service.list_employees(conn),
                    "nodes": service.list_nodes(conn),
                    "week": {"week_start": monday.isoformat(), "week_end": sunday.isoformat()},
                    "allowed_dates": service.allowed_dates(),
                    "roles": list(db.ROLES),
                })

            if path == "/api/employees":
                if not service.can(viewer["role"], "manage_user"):
                    return self.fail(403, "无权限管理用户")
                # 用户管理页需要看到离职/休假用户，才能恢复状态；登录/填报仍只用在职列表
                return self.ok(service.list_employees(conn, active_only=False))

            if path == "/api/nodes":
                return self.ok(service.list_nodes(conn))

            if path == "/api/records":
                eid = viewer["id"]
                date_from, date_to = q("date_from"), q("date_to")
                if date_from and date_to:
                    return self.ok(service.records_for_range(conn, eid, date_from, date_to))
                day = q("date")
                if not day:
                    return self.fail(400, "缺少 date 或 date_from/date_to")
                return self.ok(service.records_for_day(conn, eid, day))

            if path == "/api/missing":
                if not service.can(viewer["role"], "view_missing"):
                    return self.fail(403, "无权限查看缺失记录")
                report = service.missing_report(conn, q("week_start"), viewer=viewer)
                return self.ok(report)

            if path in ("/api/reports/project-hours", "/api/reports/period-series"):
                if not service.can(viewer["role"], "view_reports"):
                    return self.fail(403, "无权限查看统计报表")
                use_cost = q("use_cost", "0") in ("1", "true", "True")
                if path == "/api/reports/project-hours":
                    return self.ok(service.project_hours_tree(
                        conn, q("branch_id"), q("date_from"), q("date_to"), use_cost))
                return self.ok(service.period_series(
                    conn, q("node_id"), q("period", "day"),
                    q("date_from"), q("date_to"),
                    q("include_desc", "1") not in ("0", "false", "False"),
                    use_cost))

            if path == "/api/summary":
                if not service.can(viewer["role"], "view_summary"):
                    return self.fail(403, "无权限查看周报")
                branch = q("branch_id")
                summary = service.weekly_summary(
                    conn,
                    branch_node_id=int(branch) if branch else None,
                    week_start=q("week_start"),
                )
                if q("format") == "text":
                    return self._send(200, export_text(summary), "text/plain; charset=utf-8")
                return self.ok(summary)

            return self.fail(404, "未知接口: " + path)
        except Exception as e:
            return self.fail(500, e)

    # ---------- POST ----------
    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        data = self.body()

        try:
            conn = get_conn()

            if path == "/api/login":
                eid = data.get("id")
                emp = service.get_employee(conn, int(eid)) if eid else None
                stored = auth.get_password_hash(conn, emp["id"]) if emp else None
                if emp and not emp["deleted_at"] and stored is None:
                    auth.init_passwords(conn)
                    stored = auth.get_password_hash(conn, emp["id"])
                if not stored or emp["deleted_at"] or not auth.password_matches(data.get("password"), stored):
                    return self.fail(401, "姓名或密码错误")
                if not emp["active"]:
                    label = service.STATUS_LABELS.get(emp.get("status"), "离职/休假")
                    return self.fail(403, "员工处于%s状态，无法登录填报" % label)
                return self.ok({"employee": emp, "token": auth.issue_session(emp["id"], stored)})

            if path == "/api/logout":
                auth.revoke_session(self.session_token())
                return self.ok()

            viewer = self.current_employee(conn)
            if not viewer:
                return self.fail(401, "请先登录")

            if path == "/api/password":
                updated = auth.change_password(conn, viewer["id"], data.get("current_password"),
                                               data.get("new_password"))
                return self.ok({"token": auth.issue_session(viewer["id"], updated)})

            if path == "/api/records":
                result = service.submit_record(
                    conn,
                    viewer["id"],
                    data["date"],
                    int(data["node_id"]),
                    data["description"],
                    data["hours"],
                    data.get("work_type", "work"),
                    bool(data.get("overtime_ok", False)),
                )
                return self.ok(result)

            if path == "/api/records/week":
                return self.ok(service.submit_week(
                    conn, viewer["id"], data["week_start"],
                    data["records"], data.get("overtime_ok") is True,
                ))

            if path == "/api/records/update":
                result = service.update_record(
                    conn,
                    int(data["id"]),
                    viewer["id"],
                    data["date"],
                    int(data["node_id"]),
                    data["description"],
                    data["hours"],
                    bool(data.get("overtime_ok", False)),
                )
                return self.ok(result)

            if path == "/api/records/delete":
                service.delete_record(conn, int(data["id"]), viewer["id"])
                return self.ok()

            if path == "/api/nodes":
                if not service.can(viewer["role"], "edit_tree"):
                    return self.fail(403, "无权限编辑工作项目")
                action = data.get("action", "add")
                if action == "add":
                    nid = service.add_node(conn, data.get("parent_id"), data["name"])
                    return self.ok({"id": nid})
                if action == "rename":
                    service.rename_node(conn, int(data["id"]), data["name"])
                    return self.ok()
                if action == "move":
                    service.move_node(conn, int(data["id"]), data.get("parent_id"))
                    return self.ok()
                if action == "delete":
                    service.delete_node(conn, int(data["id"]))
                    return self.ok()
                return self.fail(400, "未知操作")

            if path == "/api/employees/update":
                employee_id = int(data["id"])
                if not self.may_update_employee(conn, viewer, employee_id, data.get("roles")):
                    return self.fail(403, "无权限管理用户")
                emp = service.update_employee(conn, employee_id,
                                              data.get("roles"), data.get("leader_id"),
                                              data.get("status"), data.get("cost_factor"))
                return self.ok(emp)

            if path == "/api/employees/password":
                if not service.can(viewer["role"], "manage_employee"):
                    return self.fail(403, "仅管理员可修改用户密码")
                employee_id = int(data["id"])
                employee = service.get_employee(conn, employee_id)
                if not employee or employee["deleted_at"]:
                    return self.fail(404, "员工不存在")
                updated = auth.reset_password(conn, employee_id, data.get("new_password"))
                if employee_id == viewer["id"]:
                    return self.ok({"token": auth.issue_session(employee_id, updated)})
                return self.ok()

            if path == "/api/employees/delete":
                if not service.can(viewer["role"], "manage_employee"):
                    return self.fail(403, "仅管理员可删除用户")
                with conn:
                    conn.execute("BEGIN IMMEDIATE")
                    service.delete_employee(conn, int(data["id"]))
                return self.ok()

            if path == "/api/employees/role":
                # 兼容旧接口
                employee_id = int(data["id"])
                if not self.may_update_employee(conn, viewer, employee_id, data["new_role"]):
                    return self.fail(403, "无权限管理用户")
                service.update_employee_role(conn, employee_id, data["new_role"])
                return self.ok()

            if path == "/api/reminders":
                if not service.can(viewer["role"], "view_missing"):
                    return self.fail(403, "无权限")
                ids = [int(x) for x in data.get("employee_ids", [])]
                scope = service.scope_employee_ids(conn, viewer)
                out_of_scope = [x for x in ids if x not in scope]
                if out_of_scope:
                    return self.fail(403, "提醒对象超出可见范围: %s" % out_of_scope)
                n = service.log_reminders(conn, data.get("week_start"), ids)
                return self.ok({"sent": n})

            return self.fail(404, "未知接口: " + path)
        except ValueError as e:
            return self.fail(400, e)
        except KeyError as e:
            return self.fail(400, "缺少参数: %s" % e)
        except Exception as e:
            return self.fail(500, e)

    # ---------- 静态文件 ----------
    def mime(self, name):
        return {
            ".html": "text/html; charset=utf-8",
            ".js": "application/javascript; charset=utf-8",
            ".css": "text/css; charset=utf-8",
        }.get(os.path.splitext(name)[1], "application/octet-stream")

    def serve_file(self, path, ctype):
        if not os.path.isfile(path):
            return self.fail(404, "文件不存在")
        with open(path, "rb") as f:
            self._send(200, f.read(), ctype)


def main():
    conn = db.connect()
    db.init_schema(conn)
    db.seed(conn)
    db.migrate_v2(conn)
    db.migrate_v3(conn)
    db.migrate_v4(conn)
    db.migrate_v5(conn)
    db.ensure_nodes(conn)
    db.dedupe_nodes(conn)
    auth.init_passwords(conn)
    conn.close()

    port = int(os.environ.get("TIMEKEEPER_PORT", "8765"))
    host = os.environ.get("TIMEKEEPER_HOST", "0.0.0.0")
    server = ThreadingHTTPServer((host, port), Handler)
    print(f"TimeKeeper 已启动: http://{host}:{port}")
    print("按 Ctrl+C 停止")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
        server.shutdown()


if __name__ == "__main__":
    main()
