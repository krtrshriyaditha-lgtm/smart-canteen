from flask import Flask, render_template, request, jsonify, session, redirect, url_for, send_from_directory, make_response
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime
from zoneinfo import ZoneInfo
import logging
import os
import re
import secrets
import sqlite3
import time

app = Flask(__name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
IS_VERCEL = bool(os.environ.get("VERCEL"))
DATA_DIR = "/tmp" if IS_VERCEL else BASE_DIR
LOG_FILE = os.path.join(DATA_DIR, "canteen.log")

logger = logging.getLogger("smart_canteen")
logger.setLevel(logging.INFO)
if not logger.handlers:
    _file_handler = logging.FileHandler(LOG_FILE, encoding="utf-8")
    _file_handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    logger.addHandler(_file_handler)


def _get_or_create_secret_key():
    """Load SECRET_KEY from environment or persist a generated 256-bit key."""
    env_key = os.environ.get("SECRET_KEY")
    if env_key:
        return env_key
    key_file = os.path.join(DATA_DIR, ".secret_key")
    if os.path.exists(key_file):
        with open(key_file, "r", encoding="utf-8") as f:
            stored = f.read().strip()
            if stored:
                return stored
    key = secrets.token_hex(32)
    with open(key_file, "w", encoding="utf-8") as f:
        f.write(key)
    return key


app.secret_key = _get_or_create_secret_key()
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
)
DB_NAME = os.environ.get("DATABASE_PATH") or os.path.join(DATA_DIR, "canteen.db")

DEFAULT_KITCHEN_USERNAME = "admin"
DEFAULT_LOGS_USERNAME = "logsadmin"
MAX_LOGIN_ATTEMPTS = 5
LOCKOUT_SECONDS = 300
_failed_login_attempts = {}

TIME_SLOTS = [
    "9:30 AM - 9:45 AM",
    "9:45 AM - 10:00 AM",
    "10:00 AM - 10:15 AM",
    "10:15 AM - 10:30 AM",
    "10:30 AM - 10:45 AM",
    "10:45 AM - 11:00 AM",
    "11:00 AM - 11:15 AM",
    "11:15 AM - 11:30 AM",
    "11:30 AM - 11:45 AM",
    "11:45 AM - 12:00 PM",
    "12:00 PM - 12:15 PM",
    "12:15 PM - 12:30 PM",
    "12:30 PM - 12:45 PM",
    "12:45 PM - 01:00 PM",
    "01:00 PM - 01:15 PM",
    "01:15 PM - 01:30 PM",
    "01:30 PM - 01:45 PM",
    "01:45 PM - 02:00 PM",
    "02:00 PM - 02:15 PM",
    "02:15 PM - 02:30 PM",
    "02:30 PM - 02:45 PM",
    "02:45 PM - 03:00 PM",
    "03:00 PM - 03:15 PM",
    "03:15 PM - 03:30 PM",
    "03:30 PM - 03:45 PM",
    "03:45 PM - 04:00 PM",
    "04:00 PM - 04:15 PM",
    "04:15 PM - 04:30 PM",
    "04:30 PM - 04:45 PM",
    "04:45 PM - 05:00 PM",
    "05:00 PM - 05:15 PM"
]


def get_student_slot_statuses():
    """Return each pickup slot's status using Indian Standard Time."""
    now = datetime.now(ZoneInfo("Asia/Kolkata"))
    statuses = {}
    for slot in TIME_SLOTS:
        start_text, end_text = slot.split(" - ")
        start = datetime.strptime(start_text, "%I:%M %p").time()
        end = datetime.strptime(end_text, "%I:%M %p").time()
        if now.time() < start:
            status = "Upcoming"
        elif now.time() < end:
            status = "Ongoing"
        else:
            status = "Completed"
        statuses[slot] = status
    return statuses

def init_db():
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute('''
            CREATE TABLE IF NOT EXISTS menu_items (
                item_id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                price INTEGER NOT NULL,
                prep_time INTEGER NOT NULL
            )
        ''')
        conn.execute('''
            CREATE TABLE IF NOT EXISTS orders (
                order_id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_name TEXT NOT NULL,
                item_name TEXT NOT NULL,
                quantity INTEGER NOT NULL,
                time_slot TEXT NOT NULL,
                total_prep_time INTEGER NOT NULL,
                estimated_wait INTEGER NOT NULL,
                status TEXT DEFAULT 'Preparing'
            )
        ''')
        conn.execute('''
            CREATE TABLE IF NOT EXISTS slot_unavailable (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                item_id INTEGER NOT NULL,
                time_slot TEXT NOT NULL,
                UNIQUE(item_id, time_slot)
            )
        ''')
        conn.execute('''
            CREATE TABLE IF NOT EXISTS staff_users (
                user_id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'kitchen'
            )
        ''')
        cols = {
            row[1] for row in conn.execute("PRAGMA table_info(staff_users)").fetchall()
        }
        if "role" not in cols:
            conn.execute("ALTER TABLE staff_users ADD COLUMN role TEXT NOT NULL DEFAULT 'kitchen'")
        conn.execute('''
            CREATE TABLE IF NOT EXISTS audit_logs (
                log_id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                actor TEXT NOT NULL,
                action TEXT NOT NULL,
                details TEXT DEFAULT ''
            )
        ''')
        conn.execute('''
            CREATE TABLE IF NOT EXISTS students (
                student_id INTEGER PRIMARY KEY AUTOINCREMENT,
                full_name TEXT NOT NULL,
                email TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        ''')
        kitchen_exists = conn.execute(
            "SELECT 1 FROM staff_users WHERE username = ?", (DEFAULT_KITCHEN_USERNAME,)
        ).fetchone()
        if not kitchen_exists:
            initial_password = os.environ.get("KITCHEN_ADMIN_PASSWORD", "kitchen123")
            conn.execute(
                "INSERT INTO staff_users (username, password_hash, role) VALUES (?, ?, 'kitchen')",
                (DEFAULT_KITCHEN_USERNAME, generate_password_hash(initial_password))
            )
        logs_exists = conn.execute(
            "SELECT 1 FROM staff_users WHERE username = ?", (DEFAULT_LOGS_USERNAME,)
        ).fetchone()
        if not logs_exists:
            initial_logs_password = os.environ.get("LOGS_ADMIN_PASSWORD", "logs123")
            conn.execute(
                "INSERT INTO staff_users (username, password_hash, role) VALUES (?, ?, 'logs')",
                (DEFAULT_LOGS_USERNAME, generate_password_hash(initial_logs_password))
            )
        count = conn.execute("SELECT COUNT(*) FROM menu_items").fetchone()[0]
        if count == 0:
            sample_menu = [
                ("Masala Dosa", 50, 5),
                ("Idli Vada (2 pcs)", 35, 3),
                ("Veg Fried Rice", 70, 8),
                ("Paneer Roll", 60, 6),
                ("Filter Coffee / Masala Chai", 15, 2)
            ]
            conn.executemany(
                "INSERT INTO menu_items (name, price, prep_time) VALUES (?, ?, ?)",
                sample_menu
            )

def log_event(action, actor, details=""):
    """Record an event in both canteen.log and the audit_logs SQLite table."""
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    logger.info("%s | actor=%s | %s", action, actor, details)
    try:
        with sqlite3.connect(DB_NAME) as conn:
            conn.execute(
                "INSERT INTO audit_logs (timestamp, actor, action, details) VALUES (?, ?, ?, ?)",
                (timestamp, actor, action, details)
            )
    except sqlite3.Error as exc:
        logger.error("Failed to write audit log: %s", exc)


def get_slot_queue_wait(time_slot=None):
    with sqlite3.connect(DB_NAME) as conn:
        if time_slot:
            cur = conn.execute(
                "SELECT SUM(total_prep_time) FROM orders WHERE status = 'Preparing' AND time_slot = ?",
                (time_slot,)
            )
        else:
            cur = conn.execute("SELECT SUM(total_prep_time) FROM orders WHERE status = 'Preparing'")
        result = cur.fetchone()[0]
    return result if result is not None else 0

GMAIL_PATTERN = re.compile(r"^[a-z0-9._%+-]+@gmail\.com$")


# --- Student Portal (Gmail Auth + Pre-Order) ---
@app.route('/student/signup', methods=['GET', 'POST'])
def student_signup():
    error = None
    if request.method == 'POST':
        full_name = request.form.get('full_name', '').strip()
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '').strip()
        confirm_password = request.form.get('confirm_password', '').strip()

        if not full_name:
            error = "Please enter your full name."
        elif not GMAIL_PATTERN.match(email):
            error = "Please enter a valid @gmail.com email address."
        elif len(password) < 6:
            error = "Password must be at least 6 characters."
        elif password != confirm_password:
            error = "Passwords do not match."
        else:
            with sqlite3.connect(DB_NAME) as conn:
                existing = conn.execute(
                    "SELECT 1 FROM students WHERE email = ?", (email,)
                ).fetchone()
                if existing:
                    error = "An account with this Gmail ID already exists. Please log in."
                else:
                    conn.execute(
                        "INSERT INTO students (full_name, email, password_hash, created_at) VALUES (?, ?, ?, ?)",
                        (full_name, email, generate_password_hash(password), datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
                    )
                    session['student_logged_in'] = True
                    session['student_email'] = email
                    session['student_name'] = full_name
                    log_event("STUDENT_SIGNUP", email, f"name={full_name}")
                    return redirect(url_for('student_page'))
    return render_template('student_signup.html', error=error)


@app.route('/student/login', methods=['GET', 'POST'])
def student_login():
    error = None
    if request.method == 'POST':
        client_ip = request.remote_addr or "unknown"
        rate_key = f"student:{client_ip}"
        now = time.time()
        recent_attempts = [
            ts for ts in _failed_login_attempts.get(rate_key, [])
            if now - ts < LOCKOUT_SECONDS
        ]
        _failed_login_attempts[rate_key] = recent_attempts

        if len(recent_attempts) >= MAX_LOGIN_ATTEMPTS:
            log_event("LOGIN_LOCKED", client_ip, "role=student, Too many failed login attempts")
            error = "Too many failed login attempts. Please wait 5 minutes and try again."
            return render_template('student_login.html', error=error), 429

        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '').strip()

        if not GMAIL_PATTERN.match(email):
            error = "Please enter a valid @gmail.com email address."
            return render_template('student_login.html', error=error)

        with sqlite3.connect(DB_NAME) as conn:
            row = conn.execute(
                "SELECT full_name, password_hash FROM students WHERE email = ?",
                (email,)
            ).fetchone()

        if row and check_password_hash(row[1], password):
            _failed_login_attempts.pop(rate_key, None)
            session['student_logged_in'] = True
            session['student_email'] = email
            session['student_name'] = row[0]
            log_event("STUDENT_LOGIN_SUCCESS", email, f"ip={client_ip}")
            return redirect(url_for('student_page'))

        _failed_login_attempts.setdefault(rate_key, []).append(now)
        log_event("STUDENT_LOGIN_FAILED", email or "unknown", f"ip={client_ip}")
        error = "Invalid Gmail ID or password."
    return render_template('student_login.html', error=error)


@app.route('/student/logout')
def student_logout():
    actor = session.pop('student_email', 'unknown')
    session.pop('student_logged_in', None)
    session.pop('student_name', None)
    log_event("STUDENT_LOGOUT", actor, "Student logged out")
    return redirect(url_for('student_login'))


@app.route('/sw.js')
def service_worker():
    response = make_response(send_from_directory(os.path.join(BASE_DIR, 'static'), 'sw.js'))
    response.headers['Content-Type'] = 'application/javascript'
    response.headers['Service-Worker-Allowed'] = '/'
    return response


@app.route('/')
def student_page():
    if not session.get('student_logged_in'):
        return redirect(url_for('student_login'))
    with sqlite3.connect(DB_NAME) as conn:
        conn.row_factory = sqlite3.Row
        menu = conn.execute("SELECT * FROM menu_items ORDER BY item_id ASC").fetchall()
    slot_statuses = get_student_slot_statuses()
    selected_slot = next(
        (slot for slot in TIME_SLOTS if slot_statuses[slot] == "Ongoing"),
        next((slot for slot in TIME_SLOTS if slot_statuses[slot] == "Upcoming"), TIME_SLOTS[0])
    )
    return render_template(
        'index.html',
        menu=menu,
        time_slots=TIME_SLOTS,
        slot_statuses=slot_statuses,
        selected_slot=selected_slot,
        student_name=session.get('student_name', ''),
        student_email=session.get('student_email', '')
    )

def _handle_role_login(template_name, role, session_flag, session_user_key, redirect_endpoint):
    """Shared login handler with rate limiting and salted password verification."""
    error = None
    if request.method == 'POST':
        client_ip = request.remote_addr or "unknown"
        rate_key = f"{role}:{client_ip}"
        now = time.time()
        recent_attempts = [
            ts for ts in _failed_login_attempts.get(rate_key, [])
            if now - ts < LOCKOUT_SECONDS
        ]
        _failed_login_attempts[rate_key] = recent_attempts

        if len(recent_attempts) >= MAX_LOGIN_ATTEMPTS:
            log_event("LOGIN_LOCKED", client_ip, f"role={role}, Too many failed login attempts")
            error = "Too many failed login attempts. Please wait 5 minutes and try again."
            return render_template(template_name, error=error), 429

        username = request.form.get('username', '').strip()
        password = request.form.get('password', '').strip()

        with sqlite3.connect(DB_NAME) as conn:
            row = conn.execute(
                "SELECT password_hash FROM staff_users WHERE username = ? AND role = ?",
                (username, role)
            ).fetchone()

        if row and check_password_hash(row[0], password):
            _failed_login_attempts.pop(rate_key, None)
            session[session_flag] = True
            session[session_user_key] = username
            log_event("LOGIN_SUCCESS", username, f"role={role}, ip={client_ip}")
            return redirect(url_for(redirect_endpoint))

        _failed_login_attempts.setdefault(rate_key, []).append(now)
        log_event("LOGIN_FAILED", username or "unknown", f"role={role}, ip={client_ip}")
        error = "Invalid username or password."
    return render_template(template_name, error=error)


# --- Kitchen Login, Logout & Protected Dashboard ---
@app.route('/login', methods=['GET', 'POST'])
def login():
    return _handle_role_login(
        'login.html', 'kitchen', 'kitchen_logged_in', 'kitchen_username', 'kitchen_page'
    )

@app.route('/logout')
def logout():
    actor = session.pop('kitchen_username', 'unknown')
    session.pop('kitchen_logged_in', None)
    log_event("LOGOUT", actor, "Kitchen staff logged out")
    return redirect(url_for('login'))

@app.route('/kitchen')
def kitchen_page():
    if not session.get('kitchen_logged_in'):
        return redirect(url_for('login'))
    return render_template('kitchen.html', time_slots=TIME_SLOTS)

# --- Audit Logs Login, Logout & Protected Page ---
@app.route('/logs/login', methods=['GET', 'POST'])
def logs_login():
    return _handle_role_login(
        'logs_login.html', 'logs', 'logs_logged_in', 'logs_username', 'logs_page'
    )

@app.route('/logs/logout')
def logs_logout():
    actor = session.pop('logs_username', 'unknown')
    session.pop('logs_logged_in', None)
    log_event("LOGOUT", actor, "Logs admin logged out")
    return redirect(url_for('logs_login'))

@app.route('/logs')
def logs_page():
    if not session.get('logs_logged_in'):
        return redirect(url_for('logs_login'))
    return render_template('logs.html')

# --- Menu Management & Slot Availability APIs ---
@app.route('/api/menu', methods=['GET'])
def get_menu():
    slot = request.args.get('slot', '').strip()
    with sqlite3.connect(DB_NAME) as conn:
        conn.row_factory = sqlite3.Row
        items = conn.execute("SELECT * FROM menu_items ORDER BY item_id ASC").fetchall()
        unavailable_ids = set()
        if slot:
            rows = conn.execute(
                "SELECT item_id FROM slot_unavailable WHERE time_slot = ?", (slot,)
            ).fetchall()
            unavailable_ids = {r['item_id'] for r in rows}

    result = []
    for row in items:
        item_dict = dict(row)
        item_dict['available_for_slot'] = item_dict['item_id'] not in unavailable_ids
        result.append(item_dict)
    return jsonify(result)

@app.route('/api/menu', methods=['POST'])
def add_menu_item():
    if not session.get('kitchen_logged_in'):
        return jsonify({"error": "Unauthorized access"}), 401

    data = request.json
    name = data.get('name', '').strip()
    price = int(data.get('price', 0))
    prep_time = int(data.get('prep_time', 0))

    if not name or price <= 0 or prep_time <= 0:
        return jsonify({"error": "Enter a valid dish name, price, and prep time."}), 400

    with sqlite3.connect(DB_NAME) as conn:
        conn.execute(
            "INSERT INTO menu_items (name, price, prep_time) VALUES (?, ?, ?)",
            (name, price, prep_time)
        )
    log_event("MENU_ADDED", session.get('kitchen_username', 'admin'), f"name={name}, price={price}, prep_time={prep_time}")
    return jsonify({"message": f"{name} added to menu!"})

@app.route('/api/menu/<int:item_id>', methods=['DELETE'])
def delete_menu_item(item_id):
    if not session.get('kitchen_logged_in'):
        return jsonify({"error": "Unauthorized access"}), 401

    with sqlite3.connect(DB_NAME) as conn:
        conn.execute("DELETE FROM menu_items WHERE item_id = ?", (item_id,))
        conn.execute("DELETE FROM slot_unavailable WHERE item_id = ?", (item_id,))
    log_event("MENU_DELETED", session.get('kitchen_username', 'admin'), f"item_id={item_id}")
    return jsonify({"message": "Dish removed from menu."})

@app.route('/api/slot-availability', methods=['POST'])
def toggle_slot_availability():
    if not session.get('kitchen_logged_in'):
        return jsonify({"error": "Unauthorized access"}), 401

    data = request.json
    item_id = int(data.get('item_id'))
    time_slot = data.get('time_slot', '').strip()
    make_available = bool(data.get('available'))

    with sqlite3.connect(DB_NAME) as conn:
        if make_available:
            conn.execute(
                "DELETE FROM slot_unavailable WHERE item_id = ? AND time_slot = ?",
                (item_id, time_slot)
            )
        else:
            conn.execute(
                "INSERT OR IGNORE INTO slot_unavailable (item_id, time_slot) VALUES (?, ?)",
                (item_id, time_slot)
            )
    log_event(
        "SLOT_AVAILABILITY_UPDATED",
        session.get('kitchen_username', 'admin'),
        f"item_id={item_id}, slot={time_slot}, available={make_available}"
    )
    return jsonify({"message": "Slot availability updated."})

# --- Order & Queue APIs ---
@app.route('/api/slot-wait', methods=['GET'])
def check_slot_wait():
    slot = request.args.get('slot')
    return jsonify({"slot_wait": get_slot_queue_wait(slot)})

@app.route('/api/order', methods=['POST'])
def place_order():
    if not session.get('student_logged_in'):
        return jsonify({"error": "Please log in to place an order."}), 401

    data = request.json
    # The authenticated account is authoritative for every order's student name.
    student_name = (session.get('student_name') or '').strip()
    item_name = data.get('item_name')
    time_slot = data.get('time_slot', '').strip()
    prep_time = int(data.get('prep_time'))
    quantity = int(data.get('quantity', 1))

    if not student_name or not item_name or not time_slot or quantity < 1:
        return jsonify({"error": "Please fill in your name, item, and time slot."}), 400

    with sqlite3.connect(DB_NAME) as conn:
        blocked = conn.execute('''
            SELECT 1 FROM slot_unavailable su
            JOIN menu_items m ON su.item_id = m.item_id
            WHERE m.name = ? AND su.time_slot = ?
        ''', (item_name, time_slot)).fetchone()
        if blocked:
            return jsonify({"error": f"{item_name} is unavailable for {time_slot}."}), 400

        order_prep = prep_time * quantity
        queue_ahead = get_slot_queue_wait(time_slot)
        estimated_wait = queue_ahead + order_prep

        cur = conn.execute(
            '''INSERT INTO orders (student_name, item_name, quantity, time_slot, total_prep_time, estimated_wait)
               VALUES (?, ?, ?, ?, ?, ?)''',
            (student_name, item_name, quantity, time_slot, order_prep, estimated_wait)
        )
        order_id = cur.lastrowid

    log_event(
        "ORDER_PLACED",
        student_name,
        f"order_id={order_id}, item={item_name}, qty={quantity}, slot={time_slot}"
    )
    return jsonify({
        "order_id": order_id,
        "time_slot": time_slot,
        "estimated_wait": estimated_wait,
        "new_slot_wait": get_slot_queue_wait(time_slot)
    })

@app.route('/api/student-orders', methods=['GET'])
def get_student_orders():
    with sqlite3.connect(DB_NAME) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute('''
            SELECT
                o.order_id,
                o.student_name,
                o.item_name,
                o.quantity,
                o.time_slot,
                CASE
                    WHEN o.status = 'Ready' THEN 0
                    ELSE (
                        SELECT COALESCE(SUM(q.total_prep_time), 0)
                        FROM orders q
                        WHERE q.status = 'Preparing'
                          AND q.time_slot = o.time_slot
                          AND q.order_id <= o.order_id
                    )
                END AS estimated_wait,
                o.status
            FROM orders o
            WHERE o.status != 'Picked Up'
            ORDER BY o.order_id DESC
            LIMIT 15
        ''').fetchall()
    return jsonify([dict(row) for row in rows])

@app.route('/api/pickup/<int:order_id>', methods=['POST'])
def pickup_order(order_id):
    if not session.get('student_logged_in'):
        return jsonify({"error": "Please log in first."}), 401

    with sqlite3.connect(DB_NAME) as conn:
        cur = conn.execute(
            "UPDATE orders SET status = 'Picked Up' WHERE order_id = ? AND status = 'Ready'",
            (order_id,)
        )
        if cur.rowcount == 0:
            return jsonify({"error": "Order must be marked Ready before it can be picked up."}), 400
    log_event("ORDER_PICKED_UP", session.get('student_email', 'student'), f"order_id={order_id}")
    return jsonify({"message": f"Order #{order_id} picked up"})

@app.route('/api/queue', methods=['GET'])
def get_queue():
    if not session.get('kitchen_logged_in'):
        return jsonify({"error": "Unauthorized access"}), 401

    slot_order = {slot: idx for idx, slot in enumerate(TIME_SLOTS)}
    with sqlite3.connect(DB_NAME) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM orders WHERE status = 'Preparing' ORDER BY order_id ASC"
        ).fetchall()

    orders = [dict(row) for row in rows]
    orders.sort(key=lambda o: (slot_order.get(o['time_slot'], len(TIME_SLOTS)), o['order_id']))

    grouped = {}
    for order in orders:
        slot = order['time_slot']
        if slot not in grouped:
            grouped[slot] = {"time_slot": slot, "slot_wait": 0, "orders": []}
        grouped[slot]["orders"].append(order)
        grouped[slot]["slot_wait"] += order["total_prep_time"]

    return jsonify({
        "orders": orders,
        "grouped_orders": list(grouped.values()),
        "total_wait": get_slot_queue_wait()
    })
@app.route('/api/complete/<int:order_id>', methods=['POST'])
def complete_order(order_id):
    if not session.get('kitchen_logged_in'):
        return jsonify({"error": "Unauthorized access"}), 401

    with sqlite3.connect(DB_NAME) as conn:
        conn.execute("UPDATE orders SET status = 'Ready' WHERE order_id = ?", (order_id,))
    log_event("ORDER_READY", session.get('kitchen_username', 'admin'), f"order_id={order_id}")
    return jsonify({"message": f"Order #{order_id} marked Ready"})

@app.route('/api/logs', methods=['GET'])
def get_audit_logs():
    if not session.get('logs_logged_in'):
        return jsonify({"error": "Unauthorized access"}), 401

    with sqlite3.connect(DB_NAME) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT log_id, timestamp, actor, action, details FROM audit_logs ORDER BY log_id DESC LIMIT 50"
        ).fetchall()
    return jsonify([dict(row) for row in rows])

init_db()

if __name__ == '__main__':
    app.run(debug=True)
