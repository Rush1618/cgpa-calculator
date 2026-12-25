import os
import re
import shutil
import sqlite3

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

CONFLICT_TARGETS = {
    'student_marks': ('user_id', 'component_id'),
    'subject_results': ('user_id', 'subject_id'),
    'cgpa': ('user_id',),
}


def get_database_url():
    url = os.getenv('DATABASE_URL', '').strip()
    if url.startswith('postgres://'):
        url = 'postgresql://' + url[len('postgres://'):]
    return url


def is_postgres():
    return bool(get_database_url())


def get_db_path():
    custom_path = os.getenv('DATABASE_PATH', '').strip()
    if custom_path:
        return custom_path
    local_db = os.path.join(BASE_DIR, 'database.db')
    if os.getenv('VERCEL'):
        tmp_db = '/tmp/database.db'
        if not os.path.exists(tmp_db) and os.path.exists(local_db):
            shutil.copy2(local_db, tmp_db)
        return tmp_db
    return local_db


def _translate_qmarks_to_pg(sql):
    """Replace SQLite ? placeholders with PostgreSQL %s outside string literals."""
    out = []
    in_single = False
    in_double = False
    i = 0
    while i < len(sql):
        ch = sql[i]
        if ch == "'" and not in_double:
            if in_single and i + 1 < len(sql) and sql[i + 1] == "'":
                out.append("''")
                i += 2
                continue
            in_single = not in_single
            out.append(ch)
        elif ch == '"' and not in_single:
            in_double = not in_double
            out.append(ch)
        elif ch == '%' and not in_single and not in_double:
            out.append('%%')
        elif ch == '?' and not in_single and not in_double:
            out.append('%s')
        else:
            out.append(ch)
        i += 1
    return ''.join(out)


def _translate_insert_or_replace(sql):
    """Convert SQLite INSERT OR REPLACE INTO t (cols) VALUES (...) to PostgreSQL ON CONFLICT DO UPDATE."""
    match = re.match(
        r'^\s*INSERT\s+OR\s+REPLACE\s+INTO\s+(\w+)\s*\(([^)]+)\)\s*VALUES\s*\((.+)\)\s*;?\s*$',
        sql,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if not match:
        return sql
    table = match.group(1)
    cols = [c.strip() for c in match.group(2).split(',')]
    values_part = match.group(3).strip()
    conflict_cols = CONFLICT_TARGETS.get(table)
    if not conflict_cols:
        return sql
    update_cols = [c for c in cols if c not in conflict_cols]
    conflict_str = ', '.join(conflict_cols)
    if update_cols:
        set_str = ', '.join(f'{c} = EXCLUDED.{c}' for c in update_cols)
        action = f'DO UPDATE SET {set_str}'
    else:
        action = 'DO NOTHING'
    return f'INSERT INTO {table} ({", ".join(cols)}) VALUES ({values_part}) ON CONFLICT ({conflict_str}) {action}'


class PostgresCursorWrapper:
    def __init__(self, pg_cursor):
        self._cursor = pg_cursor
        self.lastrowid = None

    @property
    def description(self):
        return self._cursor.description

    @property
    def rowcount(self):
        return self._cursor.rowcount

    def execute(self, sql, params=None):
        stripped = sql.strip()
        upper = stripped.upper()

        if upper.startswith('INSERT OR REPLACE'):
            sql = _translate_insert_or_replace(stripped)
            stripped = sql.strip()
            upper = stripped.upper()

        pg_sql = _translate_qmarks_to_pg(sql)

        want_returning_id = (
            upper.startswith('INSERT INTO ')
            and 'RETURNING ' not in upper
            and 'ON CONFLICT' not in upper
        )

        if want_returning_id:
            try:
                self._cursor.execute(pg_sql.rstrip().rstrip(';') + ' RETURNING id', params)
                row = self._cursor.fetchone()
                self.lastrowid = row[0] if row else None
                return self
            except Exception:
                # Fallback if table has no id column
                self._cursor.connection.rollback()
                self._cursor.execute(pg_sql, params)
                self.lastrowid = None
                return self

        self._cursor.execute(pg_sql, params)
        self.lastrowid = None
        return self

    def executemany(self, sql, seq_of_params):
        pg_sql = _translate_qmarks_to_pg(sql)
        return self._cursor.executemany(pg_sql, seq_of_params)

    def fetchone(self):
        return self._cursor.fetchone()

    def fetchall(self):
        return self._cursor.fetchall()

    def fetchmany(self, size=None):
        return self._cursor.fetchmany(size)

    def close(self):
        return self._cursor.close()


class PostgresConnectionWrapper:
    def __init__(self, pg_conn):
        self._conn = pg_conn

    def cursor(self):
        return PostgresCursorWrapper(self._conn.cursor())

    def commit(self):
        return self._conn.commit()

    def rollback(self):
        return self._conn.rollback()

    def close(self):
        return self._conn.close()


def create_connection():
    if is_postgres():
        import psycopg2
        pg_conn = psycopg2.connect(get_database_url())
        return PostgresConnectionWrapper(pg_conn)

    db_path = get_db_path()
    os.makedirs(os.path.dirname(db_path) or '.', exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=30)
    conn.execute('PRAGMA foreign_keys = OFF')
    return conn


def get_tables(conn):
    cursor = conn.cursor()
    if is_postgres():
        cursor.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_type = 'BASE TABLE' "
            "ORDER BY table_name"
        )
    else:
        cursor.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    return [row[0] for row in cursor.fetchall()]


def get_table_columns(conn, table):
    cursor = conn.cursor()
    if is_postgres():
        cursor.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = ? "
            "ORDER BY ordinal_position",
            (table,),
        )
        return [row[0] for row in cursor.fetchall()]
    cursor.execute(f"PRAGMA table_info({table})")
    return [col[1] for col in cursor.fetchall()]


def create_tables():
    conn = create_connection()
    cursor = conn.cursor()

    if is_postgres():
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id SERIAL PRIMARY KEY,
                email TEXT UNIQUE NOT NULL,
                name TEXT,
                roll_number TEXT,
                enrollment_number TEXT,
                department TEXT,
                academic_year TEXT,
                current_year TEXT,
                is_admin INTEGER DEFAULT 0
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS presets (
                id SERIAL PRIMARY KEY,
                academic_year TEXT NOT NULL,
                course TEXT NOT NULL,
                department TEXT,
                year TEXT NOT NULL,
                division TEXT NOT NULL,
                semester TEXT NOT NULL
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS subjects (
                id SERIAL PRIMARY KEY,
                preset_id INTEGER NOT NULL REFERENCES presets(id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                code TEXT,
                credits INTEGER NOT NULL
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS components (
                id SERIAL PRIMARY KEY,
                subject_id INTEGER NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                max_marks INTEGER NOT NULL
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS student_marks (
                id SERIAL PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                component_id INTEGER NOT NULL REFERENCES components(id) ON DELETE CASCADE,
                marks_obtained DOUBLE PRECISION NOT NULL,
                UNIQUE(user_id, component_id)
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS subject_results (
                id SERIAL PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                subject_id INTEGER NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
                total_obtained_marks DOUBLE PRECISION NOT NULL,
                total_max_marks DOUBLE PRECISION NOT NULL,
                percentage DOUBLE PRECISION NOT NULL,
                grade TEXT NOT NULL,
                grade_point DOUBLE PRECISION NOT NULL,
                UNIQUE(user_id, subject_id)
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS cgpa (
                id SERIAL PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                cgpa DOUBLE PRECISION NOT NULL,
                UNIQUE(user_id)
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS grading_rules (
                id SERIAL PRIMARY KEY,
                min_percentage DOUBLE PRECISION NOT NULL,
                max_percentage DOUBLE PRECISION NOT NULL,
                grade TEXT NOT NULL,
                grade_point DOUBLE PRECISION NOT NULL
            )
        """)
    else:
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT UNIQUE NOT NULL,
                name TEXT,
                roll_number TEXT,
                enrollment_number TEXT,
                department TEXT,
                academic_year TEXT,
                current_year TEXT,
                is_admin INTEGER DEFAULT 0
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS presets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                academic_year TEXT NOT NULL,
                course TEXT NOT NULL,
                department TEXT,
                year TEXT NOT NULL,
                division TEXT NOT NULL,
                semester TEXT NOT NULL
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS subjects (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                preset_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                code TEXT,
                credits INTEGER NOT NULL,
                FOREIGN KEY (preset_id) REFERENCES presets (id)
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS components (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                subject_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                max_marks INTEGER NOT NULL,
                FOREIGN KEY (subject_id) REFERENCES subjects (id)
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS student_marks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                component_id INTEGER NOT NULL,
                marks_obtained REAL NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users (id),
                FOREIGN KEY (component_id) REFERENCES components (id),
                UNIQUE(user_id, component_id)
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS subject_results (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                subject_id INTEGER NOT NULL,
                total_obtained_marks REAL NOT NULL,
                total_max_marks REAL NOT NULL,
                percentage REAL NOT NULL,
                grade TEXT NOT NULL,
                grade_point REAL NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users (id),
                FOREIGN KEY (subject_id) REFERENCES subjects (id),
                UNIQUE(user_id, subject_id)
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS cgpa (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                cgpa REAL NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users (id),
                UNIQUE(user_id)
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS grading_rules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                min_percentage REAL NOT NULL,
                max_percentage REAL NOT NULL,
                grade TEXT NOT NULL,
                grade_point REAL NOT NULL
            )
        """)

    # Insert default grading rules (matching official university system)
    cursor.execute("SELECT COUNT(*) FROM grading_rules")
    if cursor.fetchone()[0] == 0:
        default_rules = [
            (90.0, 100.0, 'O', 10),
            (80.0, 89.99, 'A+', 9),
            (70.0, 79.99, 'A', 8),
            (60.0, 69.99, 'B+', 7),
            (50.0, 59.99, 'B', 6),
            (40.0, 49.99, 'C', 5),
            (0.0, 39.99, 'F', 0),
        ]
        cursor.executemany(
            "INSERT INTO grading_rules (min_percentage, max_percentage, grade, grade_point) VALUES (?, ?, ?, ?)",
            default_rules,
        )

    conn.commit()
    conn.close()


def restore_from_sqlite_file(sqlite_file_path):
    """Validate and restore database contents from an uploaded SQLite .db file."""
    src_conn = sqlite3.connect(sqlite_file_path)
    src_cur = src_conn.cursor()
    src_tables = {
        r[0]
        for r in src_cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
    }
    required = {'users', 'presets', 'subjects', 'components', 'grading_rules'}
    missing = required - src_tables
    if missing:
        src_conn.close()
        raise ValueError(f"Invalid database file. Missing tables: {', '.join(sorted(missing))}")

    if not is_postgres():
        src_conn.close()
        target_path = get_db_path()
        os.makedirs(os.path.dirname(target_path) or '.', exist_ok=True)
        tmp_target = target_path + '.restore_tmp'
        shutil.copy2(sqlite_file_path, tmp_target)
        os.replace(tmp_target, target_path)
        return

    # PostgreSQL restore: copy all tables in dependency order and reset sequences
    table_order = [
        'users',
        'presets',
        'subjects',
        'components',
        'student_marks',
        'subject_results',
        'cgpa',
        'grading_rules',
    ]

    dest_conn = create_connection()
    dest_cur = dest_conn.cursor()
    try:
        dest_cur.execute(
            "TRUNCATE TABLE cgpa, subject_results, student_marks, components, subjects, presets, users, grading_rules RESTART IDENTITY CASCADE"
        )
        for table in table_order:
            if table not in src_tables:
                continue
            src_cols = [c[1] for c in src_cur.execute(f"PRAGMA table_info({table})").fetchall()]
            dest_cols = get_table_columns(dest_conn, table)
            common_cols = [c for c in src_cols if c in dest_cols]
            if not common_cols:
                continue
            rows = src_cur.execute(f"SELECT {', '.join(common_cols)} FROM {table}").fetchall()
            if rows:
                placeholders = ', '.join(['?'] * len(common_cols))
                dest_cur.executemany(
                    f"INSERT INTO {table} ({', '.join(common_cols)}) VALUES ({placeholders})",
                    rows,
                )
            if 'id' in common_cols:
                dest_cur.execute(
                    f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), COALESCE((SELECT MAX(id) FROM {table}), 1), true)"
                )
        dest_conn.commit()
    except Exception:
        dest_conn.rollback()
        raise
    finally:
        src_conn.close()
        dest_conn.close()


def export_to_sqlite_file(target_sqlite_path):
    """Export current database (SQLite or PostgreSQL) to a downloadable SQLite .db file."""
    if not is_postgres():
        shutil.copy2(get_db_path(), target_sqlite_path)
        return

    if os.path.exists(target_sqlite_path):
        os.remove(target_sqlite_path)

    # Create schema in temp SQLite file
    out_conn = sqlite3.connect(target_sqlite_path)
    out_cur = out_conn.cursor()
    out_cur.executescript("""
        CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT UNIQUE NOT NULL, name TEXT, roll_number TEXT, enrollment_number TEXT, department TEXT, academic_year TEXT, current_year TEXT, is_admin INTEGER DEFAULT 0);
        CREATE TABLE presets (id INTEGER PRIMARY KEY AUTOINCREMENT, academic_year TEXT NOT NULL, course TEXT NOT NULL, department TEXT, year TEXT NOT NULL, division TEXT NOT NULL, semester TEXT NOT NULL);
        CREATE TABLE subjects (id INTEGER PRIMARY KEY AUTOINCREMENT, preset_id INTEGER NOT NULL, name TEXT NOT NULL, code TEXT, credits INTEGER NOT NULL);
        CREATE TABLE components (id INTEGER PRIMARY KEY AUTOINCREMENT, subject_id INTEGER NOT NULL, name TEXT NOT NULL, max_marks INTEGER NOT NULL);
        CREATE TABLE student_marks (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, component_id INTEGER NOT NULL, marks_obtained REAL NOT NULL, UNIQUE(user_id, component_id));
        CREATE TABLE subject_results (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, subject_id INTEGER NOT NULL, total_obtained_marks REAL NOT NULL, total_max_marks REAL NOT NULL, percentage REAL NOT NULL, grade TEXT NOT NULL, grade_point REAL NOT NULL, UNIQUE(user_id, subject_id));
        CREATE TABLE cgpa (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, cgpa REAL NOT NULL, UNIQUE(user_id));
        CREATE TABLE grading_rules (id INTEGER PRIMARY KEY AUTOINCREMENT, min_percentage REAL NOT NULL, max_percentage REAL NOT NULL, grade TEXT NOT NULL, grade_point REAL NOT NULL);
    """)

    pg_conn = create_connection()
    pg_cur = pg_conn.cursor()
    try:
        for table in ['users', 'presets', 'subjects', 'components', 'student_marks', 'subject_results', 'cgpa', 'grading_rules']:
            cols = get_table_columns(pg_conn, table)
            pg_cur.execute(f"SELECT {', '.join(cols)} FROM {table}")
            rows = pg_cur.fetchall()
            if rows:
                placeholders = ', '.join(['?'] * len(cols))
                out_cur.executemany(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({placeholders})", rows)
        out_conn.commit()
    finally:
        pg_conn.close()
        out_conn.close()


if __name__ == '__main__':
    create_tables()
