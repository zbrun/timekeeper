"""员工密码和登录会话。"""

import hashlib
import hmac
import secrets
import threading
import time

DEFAULT_PASSWORD = "ls123"
PASSWORD_ITERATIONS = 600_000
SESSION_SECONDS = 12 * 60 * 60
_sessions = {}
_session_lock = threading.Lock()


def hash_password(password):
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, PASSWORD_ITERATIONS)
    return f"{salt.hex()}:{digest.hex()}"


def password_matches(password, stored):
    if not isinstance(password, str) or not 1 <= len(password) <= 128:
        return False
    salt, expected = stored.split(":")
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt),
                                PASSWORD_ITERATIONS)
    return hmac.compare_digest(digest.hex(), expected)


def init_passwords(conn):
    employees = conn.execute(
        "SELECT id FROM employees WHERE id NOT IN (SELECT employee_id FROM employee_passwords)"
    ).fetchall()
    with conn:
        conn.executemany(
            "INSERT OR IGNORE INTO employee_passwords(employee_id, password_hash) VALUES (?, ?)",
            ((row[0], hash_password(DEFAULT_PASSWORD)) for row in employees),
        )


def get_password_hash(conn, employee_id):
    row = conn.execute(
        "SELECT password_hash FROM employee_passwords WHERE employee_id = ?", (employee_id,)
    ).fetchone()
    return row[0] if row else None


def change_password(conn, employee_id, current, new):
    stored = get_password_hash(conn, employee_id)
    if not stored or not password_matches(current, stored):
        raise ValueError("当前密码错误")
    if new == current:
        raise ValueError("新密码须与当前密码不同")
    updated = new_password_hash(new)
    with conn:
        result = conn.execute(
            "UPDATE employee_passwords SET password_hash = ? WHERE employee_id = ? AND password_hash = ?",
            (updated, employee_id, stored),
        )
        if not result.rowcount:
            raise ValueError("密码已更改，请重新登录")
    return updated


def new_password_hash(password):
    if not isinstance(password, str) or not 8 <= len(password) <= 128 or not password.strip():
        raise ValueError("新密码须为 8 到 128 个字符")
    return hash_password(password)


def reset_password(conn, employee_id, new):
    updated = new_password_hash(new)
    with conn:
        conn.execute(
            """INSERT INTO employee_passwords(employee_id, password_hash) VALUES (?, ?)
               ON CONFLICT(employee_id) DO UPDATE SET password_hash = excluded.password_hash""",
            (employee_id, updated),
        )
    return updated


def issue_session(employee_id, password_hash):
    token = secrets.token_urlsafe(32)
    now = time.monotonic()
    with _session_lock:
        for expired in [key for key, (_, _, end) in _sessions.items() if end <= now]:
            del _sessions[expired]
        _sessions[token] = (employee_id, password_hash, now + SESSION_SECONDS)
    return token


def revoke_session(token):
    with _session_lock:
        _sessions.pop(token, None)


def session_employee_id(conn, token):
    with _session_lock:
        session = _sessions.get(token)
    if session is None:
        return None
    employee_id, password_hash, expires = session
    if expires <= time.monotonic() or get_password_hash(conn, employee_id) != password_hash:
        revoke_session(token)
        return None
    return employee_id
