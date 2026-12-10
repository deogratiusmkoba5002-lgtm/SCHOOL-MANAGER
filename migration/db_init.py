import os
from core.db import get_db
from core.security import hash_password

# ── INIT DB ───────────────────────────────────────────────────
def _safe(cur, sql):
    cur.execute("SAVEPOINT sp_safe")
    try:
        cur.execute(sql)
        cur.execute("RELEASE SAVEPOINT sp_safe")
    except Exception as e:
        cur.execute("ROLLBACK TO SAVEPOINT sp_safe")
        print(f"Migration note: {e}")

def init_db():
    con = get_db(); cur = con.cursor()
    cur.execute("SELECT pg_advisory_lock(7272741)")
    cur.execute("""
    CREATE TABLE IF NOT EXISTS schools (
        id            SERIAL PRIMARY KEY,
        school_name   TEXT NOT NULL,
        registered_at TIMESTAMP DEFAULT NOW()
    );
    CREATE TABLE IF NOT EXISTS users (
        id                   SERIAL,
        username             TEXT NOT NULL,
        password             TEXT NOT NULL,
        role                 TEXT NOT NULL DEFAULT 'teacher',
        school_id            INTEGER NOT NULL DEFAULT 1,
        is_class_teacher     INTEGER DEFAULT 0,
        class_id             INTEGER DEFAULT NULL,
        stream_id            INTEGER DEFAULT NULL,
        must_change_password INTEGER DEFAULT 0,
        student_id           INTEGER DEFAULT NULL,
        PRIMARY KEY(username, school_id)
    );
    CREATE TABLE IF NOT EXISTS classes (
        id         SERIAL PRIMARY KEY,
        school_id  INTEGER NOT NULL DEFAULT 1,
        class_name TEXT NOT NULL,
        UNIQUE(school_id, class_name)
    );
    CREATE TABLE IF NOT EXISTS streams (
        id          SERIAL PRIMARY KEY,
        school_id   INTEGER NOT NULL DEFAULT 1,
        class_id    INTEGER NOT NULL,
        stream_name TEXT NOT NULL,
        UNIQUE(class_id, stream_name)
    );
    CREATE TABLE IF NOT EXISTS students (
        id           SERIAL PRIMARY KEY,
        school_id    INTEGER NOT NULL DEFAULT 1,
        name         TEXT NOT NULL,
        class_id     INTEGER NOT NULL,
        stream_id    INTEGER DEFAULT NULL,
        phone_number TEXT DEFAULT NULL
    );
    CREATE TABLE IF NOT EXISTS subject_assignments (
        id        SERIAL PRIMARY KEY,
        school_id INTEGER NOT NULL DEFAULT 1,
        username  TEXT NOT NULL,
        subject   TEXT NOT NULL,
        class_id  INTEGER NOT NULL,
        stream_id INTEGER DEFAULT NULL,
        UNIQUE(school_id, username, subject, class_id, stream_id)
    );
    CREATE TABLE IF NOT EXISTS terms (
        id          SERIAL PRIMARY KEY,
        school_id   INTEGER NOT NULL DEFAULT 1,
        label       TEXT NOT NULL,
        ca_count    INTEGER NOT NULL DEFAULT 2,
        ca_weight   INTEGER NOT NULL DEFAULT 30,
        exam_weight INTEGER NOT NULL DEFAULT 70,
        status      TEXT NOT NULL DEFAULT 'open'
    );
    CREATE TABLE IF NOT EXISTS ca_scores (
        id         SERIAL PRIMARY KEY,
        school_id  INTEGER NOT NULL DEFAULT 1,
        student_id INTEGER NOT NULL,
        subject    TEXT NOT NULL,
        ca_name    TEXT NOT NULL,
        score      REAL NOT NULL,
        entered_by TEXT,
        term_id    INTEGER NOT NULL,
        UNIQUE(school_id, student_id, subject, ca_name, term_id)
    );
    CREATE TABLE IF NOT EXISTS exam_scores (
        id         SERIAL PRIMARY KEY,
        school_id  INTEGER NOT NULL DEFAULT 1,
        student_id INTEGER NOT NULL,
        subject    TEXT NOT NULL,
        score      REAL NOT NULL,
        entered_by TEXT,
        term_id    INTEGER NOT NULL,
        UNIQUE(school_id, student_id, subject, term_id)
    );
    CREATE TABLE IF NOT EXISTS remarks (
        school_id            INTEGER NOT NULL DEFAULT 1,
        student_id           INTEGER NOT NULL,
        term_id              INTEGER NOT NULL,
        class_teacher_remark TEXT DEFAULT '',
        head_remark          TEXT DEFAULT '',
        PRIMARY KEY(school_id, student_id, term_id)
    );
    CREATE TABLE IF NOT EXISTS school_config (
        school_id INTEGER NOT NULL DEFAULT 1,
        key       TEXT NOT NULL,
        value     TEXT NOT NULL DEFAULT '',
        PRIMARY KEY(school_id, key)
    );
    CREATE TABLE IF NOT EXISTS school_subjects (
        id           SERIAL PRIMARY KEY,
        school_id    INTEGER NOT NULL DEFAULT 1,
        name         TEXT NOT NULL,
        abbreviation TEXT NOT NULL,
        sort_order   INTEGER DEFAULT 0,
        UNIQUE(school_id, name)
    );
    CREATE TABLE IF NOT EXISTS grade_config (
        id         SERIAL PRIMARY KEY,
        school_id  INTEGER NOT NULL DEFAULT 1,
        min_score  REAL NOT NULL,
        max_score  REAL NOT NULL,
        grade      TEXT NOT NULL,
        sort_order INTEGER DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS announcements (
        id             SERIAL PRIMARY KEY,
        school_id      INTEGER NOT NULL DEFAULT 1,
        title          TEXT NOT NULL,
        body           TEXT NOT NULL,
        target_classes TEXT NOT NULL DEFAULT 'all',
        posted_by      TEXT NOT NULL,
        posted_at      TIMESTAMP DEFAULT NOW()
    );
    CREATE TABLE IF NOT EXISTS announcement_reads (
        announcement_id INTEGER NOT NULL,
        student_id      INTEGER NOT NULL,
        read_at         TIMESTAMP DEFAULT NOW(),
        PRIMARY KEY(announcement_id, student_id)
    );
    CREATE TABLE IF NOT EXISTS results_published (
        school_id INTEGER NOT NULL DEFAULT 1,
        term_id   INTEGER NOT NULL,
        published INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(school_id, term_id)
    );
    CREATE TABLE IF NOT EXISTS superadmins (
        username TEXT PRIMARY KEY,
        password TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS platform_announcements (
        id        SERIAL PRIMARY KEY,
        title     TEXT NOT NULL,
        body      TEXT NOT NULL,
        target    TEXT NOT NULL DEFAULT 'all',
        posted_at TIMESTAMP DEFAULT NOW()
    );
    CREATE TABLE IF NOT EXISTS platform_announcement_reads (
        announcement_id INTEGER NOT NULL,
        school_id       INTEGER NOT NULL,
        read_at         TIMESTAMP DEFAULT NOW(),
        PRIMARY KEY(announcement_id, school_id)
    );
    CREATE TABLE IF NOT EXISTS platform_payment_config (
        id             INTEGER PRIMARY KEY DEFAULT 1,
        business_name  TEXT NOT NULL DEFAULT 'DrDemic',
        payment_number TEXT NOT NULL DEFAULT '',
        networks       TEXT NOT NULL DEFAULT 'M-Pesa,Airtel Money,Mixx,HaloPesa',
        updated_at     TIMESTAMP DEFAULT NOW()
    );
    CREATE TABLE IF NOT EXISTS payment_requests (
        id              SERIAL PRIMARY KEY,
        school_id       INTEGER NOT NULL,
        plan            TEXT NOT NULL,
        claimed_amount  REAL NOT NULL,
        transaction_id  TEXT NOT NULL,
        phone_used      TEXT NOT NULL,
        payment_date    DATE NOT NULL,
        note            TEXT DEFAULT '',
        status          TEXT NOT NULL DEFAULT 'pending',
        submitted_by    TEXT,
        submitted_at    TIMESTAMP DEFAULT NOW(),
        decided_by      TEXT,
        decided_at      TIMESTAMP,
        decision_note   TEXT DEFAULT ''
    );
    CREATE TABLE IF NOT EXISTS necta_grades (
    id SERIAL PRIMARY KEY,
    level TEXT NOT NULL,
    min_score REAL NOT NULL,
    max_score REAL NOT NULL,
    grade TEXT NOT NULL,
    points INTEGER NOT NULL,
    sort_order INTEGER DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS necta_divisions (
        id SERIAL PRIMARY KEY,
        level TEXT NOT NULL,
        min_points INTEGER NOT NULL,
        max_points INTEGER NOT NULL,
        division TEXT NOT NULL,
        sort_order INTEGER DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS term_tests (
        id         SERIAL PRIMARY KEY,
        school_id  INTEGER NOT NULL,
        term_id    INTEGER NOT NULL,
        label      TEXT NOT NULL,
        all_classes INTEGER NOT NULL DEFAULT 1,
        created_at TIMESTAMP DEFAULT NOW()
    );
    CREATE TABLE IF NOT EXISTS test_classes (
        test_id  INTEGER NOT NULL,
        class_id INTEGER NOT NULL,
        PRIMARY KEY(test_id, class_id)
    );
    CREATE TABLE IF NOT EXISTS test_scores (
        id         SERIAL PRIMARY KEY,
        school_id  INTEGER NOT NULL,
        student_id INTEGER NOT NULL,
        subject    TEXT NOT NULL,
        test_id    INTEGER NOT NULL,
        score      REAL NOT NULL,
        entered_by TEXT,
        term_id    INTEGER NOT NULL,
        UNIQUE(school_id, student_id, subject, test_id, term_id)
    );
    CREATE TABLE IF NOT EXISTS published_assessments (
        school_id  INTEGER NOT NULL,
        term_id    INTEGER NOT NULL,
        assess_key TEXT NOT NULL,
        published  INTEGER DEFAULT 0,
        PRIMARY KEY(school_id, term_id, assess_key)
    );
    CREATE TABLE IF NOT EXISTS login_attempts (
        id          SERIAL PRIMARY KEY,
        identifier  TEXT NOT NULL,
        attempted_at TIMESTAMP DEFAULT NOW() 
    );
    CREATE TABLE IF NOT EXISTS import_credential_batches (
        id         SERIAL PRIMARY KEY,
        school_id  INTEGER NOT NULL,
        token      TEXT NOT NULL UNIQUE,
        data       JSONB NOT NULL,
        created_at TIMESTAMP DEFAULT NOW()
    );
        CREATE TABLE IF NOT EXISTS student_access (
        school_id  INTEGER NOT NULL,
        student_id INTEGER NOT NULL,
        plan       TEXT NOT NULL DEFAULT '',
        expires_at TIMESTAMP NOT NULL,
        updated_at TIMESTAMP DEFAULT NOW(),
        PRIMARY KEY(school_id, student_id)
    );
    CREATE TABLE IF NOT EXISTS student_payments (
        id              SERIAL PRIMARY KEY,
        school_id       INTEGER NOT NULL,
        student_id      INTEGER NOT NULL,
        plan            TEXT NOT NULL,
        duration_days   INTEGER NOT NULL,
        amount          INTEGER NOT NULL,
        currency        TEXT NOT NULL DEFAULT 'TZS',
        reference       TEXT UNIQUE,
        idempotency_key TEXT,
        phone           TEXT,
        status          TEXT NOT NULL DEFAULT 'pending',
        method          TEXT,
        initiated_by    TEXT,
        initiated_role  TEXT,
        failure_reason  TEXT,
        applied         INTEGER NOT NULL DEFAULT 0,
        created_at      TIMESTAMP DEFAULT NOW(),
        paid_at         TIMESTAMP,
        expires_at      TIMESTAMP
    );
    """)

     # ── STAR SYSTEM ──────────────────────────────────────────
    cur.execute("""
    CREATE TABLE IF NOT EXISTS star_referral_tokens (
        id         SERIAL PRIMARY KEY,
        school_id  INTEGER NOT NULL UNIQUE,
        token      TEXT NOT NULL UNIQUE,
        revoked    INTEGER NOT NULL DEFAULT 0,
        created_at TIMESTAMP DEFAULT NOW()
    );
    CREATE TABLE IF NOT EXISTS star_referral_relationships (
        id                   SERIAL PRIMARY KEY,
        referring_school_id  INTEGER NOT NULL,
        referred_school_id   INTEGER NOT NULL UNIQUE,
        created_at           TIMESTAMP DEFAULT NOW()
    );
    CREATE TABLE IF NOT EXISTS star_cycles (
        id                       SERIAL PRIMARY KEY,
        school_id                INTEGER NOT NULL,
        cycle_number             INTEGER NOT NULL,
        status                   TEXT NOT NULL DEFAULT 'IN_PROGRESS',
        qualifying_parent_count  INTEGER NOT NULL DEFAULT 0,
        started_at               TIMESTAMP DEFAULT NOW(),
        completed_at             TIMESTAMP,
        created_at               TIMESTAMP DEFAULT NOW(),
        updated_at               TIMESTAMP DEFAULT NOW(),
        UNIQUE(school_id, cycle_number),
        CHECK (status IN ('IN_PROGRESS','PENDING_VERIFICATION','COMPLETED','REJECTED'))
    );
    CREATE TABLE IF NOT EXISTS star_qualifying_parents (
        id                SERIAL PRIMARY KEY,
        cycle_id          INTEGER NOT NULL REFERENCES star_cycles(id),
        school_id         INTEGER NOT NULL,
        student_id        INTEGER NOT NULL,
        payment_reference TEXT NOT NULL,
        qualified_at      TIMESTAMP DEFAULT NOW(),
        UNIQUE(cycle_id, student_id)
    );
    CREATE TABLE IF NOT EXISTS star_transactions (
        id             SERIAL PRIMARY KEY,
        school_id      INTEGER NOT NULL,
        type           TEXT NOT NULL,
        stars          INTEGER NOT NULL,
        amount         INTEGER NOT NULL,
        reference_type TEXT,
        reference_id   INTEGER,
        description    TEXT DEFAULT '',
        status         TEXT NOT NULL DEFAULT 'PENDING',
        created_at     TIMESTAMP DEFAULT NOW(),
        CHECK (type IN ('CYCLE_REWARD','REFERRAL_REWARD','WITHDRAWAL','REVERSAL','ADJUSTMENT')),
        CHECK (status IN ('PENDING','AVAILABLE','WITHDRAWAL_REQUESTED','PROCESSING','WITHDRAWN','FAILED','ON_HOLD','REVERSED'))
    );
    CREATE TABLE IF NOT EXISTS star_payout_accounts (
        id                 SERIAL PRIMARY KEY,
        school_id          INTEGER NOT NULL,
        provider           TEXT NOT NULL DEFAULT 'snippe',
        account_identifier TEXT NOT NULL,
        verified           INTEGER NOT NULL DEFAULT 0,
        created_at         TIMESTAMP DEFAULT NOW(),
        updated_at         TIMESTAMP DEFAULT NOW()
    );
    CREATE TABLE IF NOT EXISTS star_withdrawals (
        id                SERIAL PRIMARY KEY,
        school_id         INTEGER NOT NULL,
        stars             INTEGER NOT NULL,
        amount            INTEGER NOT NULL,
        status            TEXT NOT NULL DEFAULT 'REQUESTED',
        payout_account_id INTEGER REFERENCES star_payout_accounts(id),
        idempotency_key   TEXT NOT NULL UNIQUE,
        requested_at      TIMESTAMP DEFAULT NOW(),
        decided_at        TIMESTAMP,
        decided_by        TEXT,
        note              TEXT DEFAULT '',
        CHECK (status IN ('REQUESTED','PROCESSING','WITHDRAWN','FAILED','REJECTED'))
    );
    CREATE TABLE IF NOT EXISTS star_audit_logs (
        id              SERIAL PRIMARY KEY,
        school_id       INTEGER,
        actor_username  TEXT,
        event           TEXT NOT NULL,
        reference_id    INTEGER,
        old_state       TEXT,
        new_state       TEXT,
        ip_address      TEXT,
        user_agent      TEXT,
        created_at      TIMESTAMP DEFAULT NOW()
    );
    CREATE INDEX IF NOT EXISTS idx_star_cycles_school ON star_cycles(school_id);
    CREATE INDEX IF NOT EXISTS idx_star_transactions_school ON star_transactions(school_id);
    CREATE INDEX IF NOT EXISTS idx_star_withdrawals_school ON star_withdrawals(school_id);
    CREATE INDEX IF NOT EXISTS idx_star_qualifying_parents_school ON star_qualifying_parents(school_id);
    """)


    # ── RATE LIMITING & NOTIFICATIONS ───────────────────────
    cur.execute("""
    CREATE TABLE IF NOT EXISTS rate_limit_events (
        id         SERIAL PRIMARY KEY,
        scope      TEXT NOT NULL,
        identifier TEXT NOT NULL,
        created_at TIMESTAMP DEFAULT NOW()
    );
    CREATE INDEX IF NOT EXISTS idx_rate_limit_scope_id ON rate_limit_events(scope, identifier, created_at);

    CREATE TABLE IF NOT EXISTS star_notifications (
        id           SERIAL PRIMARY KEY,
        school_id    INTEGER NOT NULL,
        event        TEXT NOT NULL,
        title        TEXT NOT NULL,
        body         TEXT NOT NULL DEFAULT '',
        reference_id INTEGER,
        is_read      INTEGER NOT NULL DEFAULT 0,
        created_at   TIMESTAMP DEFAULT NOW()
    );
    CREATE INDEX IF NOT EXISTS idx_star_notifications_school ON star_notifications(school_id, is_read);
    """)

    # ── ERROR MONITORING ────────────────────────────────────
    cur.execute("""
    CREATE TABLE IF NOT EXISTS error_events (
        id             SERIAL PRIMARY KEY,
        event_id       TEXT NOT NULL UNIQUE,
        kind           TEXT NOT NULL DEFAULT 'exception',
        severity       TEXT NOT NULL DEFAULT 'ERROR',
        created_at     TIMESTAMP NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc'),
        exception_type TEXT,
        message        TEXT,
        http_status    INTEGER,
        method         TEXT,
        path           TEXT,
        endpoint       TEXT,
        blueprint      TEXT,
        operation      TEXT,
        school_id      INTEGER,
        username       TEXT,
        role           TEXT,
        traceback      TEXT,
        context        JSONB,
        fingerprint    TEXT,
        status         TEXT NOT NULL DEFAULT 'new',
        admin_notes    TEXT DEFAULT ''
    );
    CREATE INDEX IF NOT EXISTS idx_error_events_created ON error_events(created_at DESC);
    CREATE INDEX IF NOT EXISTS idx_error_events_sev_status ON error_events(severity, status);
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS error_groups (
        id                     SERIAL PRIMARY KEY,
        fingerprint            TEXT NOT NULL UNIQUE,
        severity               TEXT NOT NULL,
        kind                   TEXT NOT NULL DEFAULT 'exception',
        exception_type         TEXT,
        endpoint               TEXT,
        operation              TEXT,
        sample_message         TEXT,
        occurrence_count       INTEGER NOT NULL DEFAULT 1,
        first_seen             TIMESTAMP NOT NULL,
        last_seen              TIMESTAMP NOT NULL,
        last_event_id          TEXT,
        last_school_id         INTEGER,
        status                 TEXT NOT NULL DEFAULT 'new',
        admin_notes            TEXT DEFAULT '',
        last_alert_at          TIMESTAMP,
        suppressed_since_alert INTEGER NOT NULL DEFAULT 0
    );
    CREATE INDEX IF NOT EXISTS idx_error_groups_last_seen ON error_groups(last_seen DESC);
    CREATE INDEX IF NOT EXISTS idx_error_groups_status ON error_groups(status, severity);
    CREATE INDEX IF NOT EXISTS idx_error_events_fingerprint ON error_events(fingerprint);
    CREATE TABLE IF NOT EXISTS error_alerts (
        id        SERIAL PRIMARY KEY,
        group_id  INTEGER NOT NULL,
        sent_at   TIMESTAMP NOT NULL,
        delivered BOOLEAN,
        error     TEXT
    );
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS student_restrictions (
        school_id     INTEGER NOT NULL,
        student_id    INTEGER NOT NULL,
        reason        TEXT NOT NULL DEFAULT '',
        restricted_by TEXT,
        restricted_at TIMESTAMP DEFAULT NOW(),
        PRIMARY KEY(school_id, student_id)
    );
    """)


    # Migrations - add missing columns to existing tables
    migrations = [
        "ALTER TABLE schools ADD COLUMN IF NOT EXISTS registered_at TIMESTAMP DEFAULT NOW()",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS school_id INTEGER DEFAULT 1",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS is_class_teacher INTEGER DEFAULT 0",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS class_id INTEGER DEFAULT NULL",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS stream_id INTEGER DEFAULT NULL",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS must_change_password INTEGER DEFAULT 0",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS student_id INTEGER DEFAULT NULL",
        "ALTER TABLE classes ADD COLUMN IF NOT EXISTS school_id INTEGER DEFAULT 1",
        "ALTER TABLE streams ADD COLUMN IF NOT EXISTS school_id INTEGER DEFAULT 1",
        "ALTER TABLE students ADD COLUMN IF NOT EXISTS school_id INTEGER DEFAULT 1",
        "ALTER TABLE students ADD COLUMN IF NOT EXISTS stream_id INTEGER DEFAULT NULL",
        "ALTER TABLE students ADD COLUMN IF NOT EXISTS phone_number TEXT DEFAULT NULL",
        "ALTER TABLE subject_assignments ADD COLUMN IF NOT EXISTS school_id INTEGER DEFAULT 1",
        "ALTER TABLE terms ADD COLUMN IF NOT EXISTS school_id INTEGER DEFAULT 1",
        "ALTER TABLE ca_scores ADD COLUMN IF NOT EXISTS school_id INTEGER DEFAULT 1",
        "ALTER TABLE exam_scores ADD COLUMN IF NOT EXISTS school_id INTEGER DEFAULT 1",
        "ALTER TABLE remarks ADD COLUMN IF NOT EXISTS school_id INTEGER DEFAULT 1",
        "ALTER TABLE school_config ADD COLUMN IF NOT EXISTS school_id INTEGER DEFAULT 1",
        "ALTER TABLE school_subjects ADD COLUMN IF NOT EXISTS school_id INTEGER DEFAULT 1",
        "ALTER TABLE grade_config ADD COLUMN IF NOT EXISTS school_id INTEGER DEFAULT 1",
        "ALTER TABLE announcements ADD COLUMN IF NOT EXISTS school_id INTEGER DEFAULT 1",
        "ALTER TABLE results_published ADD COLUMN IF NOT EXISTS school_id INTEGER DEFAULT 1",
        "ALTER TABLE schools ADD COLUMN IF NOT EXISTS subscription_exempt INTEGER DEFAULT 0",
        "ALTER TABLE schools ADD COLUMN IF NOT EXISTS subscription_status TEXT DEFAULT 'inactive'",
        "ALTER TABLE schools ADD COLUMN IF NOT EXISTS subscription_plan TEXT DEFAULT ''",
        "ALTER TABLE schools ADD COLUMN IF NOT EXISTS subscription_expires_at TIMESTAMP",
        "ALTER TABLE schools ADD COLUMN IF NOT EXISTS grading_system TEXT DEFAULT 'o_level'",
        "ALTER TABLE schools ADD COLUMN IF NOT EXISTS division_source TEXT DEFAULT 'school'",
        "ALTER TABLE school_subjects ADD COLUMN IF NOT EXISTS is_principal INTEGER DEFAULT 0",
        "ALTER TABLE grade_config ADD COLUMN IF NOT EXISTS points INTEGER",
        "ALTER TABLE school_subjects ADD COLUMN IF NOT EXISTS is_noncredit INTEGER DEFAULT 0",
        "ALTER TABLE students ADD COLUMN IF NOT EXISTS school_student_no INTEGER",
        "ALTER TABLE term_tests ADD COLUMN IF NOT EXISTS all_classes INTEGER NOT NULL DEFAULT 1",
        "ALTER TABLE students ADD COLUMN IF NOT EXISTS flag_reason TEXT DEFAULT NULL",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS token_version INTEGER DEFAULT 0",
        "ALTER TABLE schools ADD COLUMN IF NOT EXISTS terms_accepted_at TIMESTAMP",
        "ALTER TABLE schools ADD COLUMN IF NOT EXISTS terms_accepted_by TEXT",
        "ALTER TABLE schools ADD COLUMN IF NOT EXISTS verification_status TEXT DEFAULT 'approved'",
        "ALTER TABLE schools ADD COLUMN IF NOT EXISTS necta_code TEXT",
        "ALTER TABLE schools ADD COLUMN IF NOT EXISTS rejection_reason TEXT",
        "ALTER TABLE schools ADD COLUMN IF NOT EXISTS rejected_at TIMESTAMP",
        "ALTER TABLE schools ADD COLUMN IF NOT EXISTS approved_notice_pending INTEGER DEFAULT 0",
        "ALTER TABLE star_withdrawals ADD COLUMN IF NOT EXISTS payout_reference TEXT",
        "ALTER TABLE published_assessments ADD COLUMN IF NOT EXISTS published_at TIMESTAMP",
        "ALTER TABLE results_published ADD COLUMN IF NOT EXISTS published_at TIMESTAMP",
    ]
    
    for m in migrations:
        _safe(cur, m)

    # Seed school_id=1 for all existing data
    try:
        cur.execute("INSERT INTO schools(id,school_name) VALUES(1,'Default School') ON CONFLICT DO NOTHING")
    except: pass

    seeds = [
        "UPDATE users SET school_id=1 WHERE school_id IS NULL",
        "UPDATE classes SET school_id=1 WHERE school_id IS NULL",
        "UPDATE streams SET school_id=1 WHERE school_id IS NULL",
        "UPDATE students SET school_id=1 WHERE school_id IS NULL",
        "UPDATE subject_assignments SET school_id=1 WHERE school_id IS NULL",
        "UPDATE terms SET school_id=1 WHERE school_id IS NULL",
        "UPDATE ca_scores SET school_id=1 WHERE school_id IS NULL",
        "UPDATE exam_scores SET school_id=1 WHERE school_id IS NULL",
        "UPDATE remarks SET school_id=1 WHERE school_id IS NULL",
        "UPDATE school_config SET school_id=1 WHERE school_id IS NULL",
        "UPDATE school_subjects SET school_id=1 WHERE school_id IS NULL",
        "UPDATE grade_config SET school_id=1 WHERE school_id IS NULL",
        "UPDATE announcements SET school_id=1 WHERE school_id IS NULL",
        "UPDATE results_published SET school_id=1 WHERE school_id IS NULL",
        "INSERT INTO school_config(school_id,key,value) VALUES(1,'school_name','School Name') ON CONFLICT DO NOTHING",
        "INSERT INTO school_config(school_id,key,value) VALUES(1,'registration_complete','0') ON CONFLICT DO NOTHING",
        "INSERT INTO school_config(school_id,key,value) VALUES(1,'phone','') ON CONFLICT DO NOTHING",
        "INSERT INTO school_config(school_id,key,value) VALUES(1,'email','') ON CONFLICT DO NOTHING",
        "INSERT INTO school_config(school_id,key,value) VALUES(1,'motto','') ON CONFLICT DO NOTHING",
        "INSERT INTO school_config(school_id,key,value) VALUES(1,'logo_path','') ON CONFLICT DO NOTHING",
        "INSERT INTO school_config(school_id,key,value) VALUES(1,'admin_phone','') ON CONFLICT DO NOTHING",
    ]
    for s in seeds:
        _safe(cur, s)

    # Repair announcements from before the target-classes default-selection
    # fix — these were saved with an empty target_classes and were invisible
    # to every parent, regardless of what class they were meant for.
    try:
        cur.execute("UPDATE announcements SET target_classes='all' WHERE target_classes IS NULL OR TRIM(target_classes)=''")
    except Exception as e:
        print(f"announcement target_classes repair note: {e}")

# Subscription grandfathering — runs exactly once, on the very next deploy.
# Every school that exists at that moment (your demo schools included) gets
# exempt=1 forever. Any school registered after this point gets exempt=0
# by column default and must subscribe.
    try:
        cur.execute("CREATE TABLE IF NOT EXISTS _subscription_migration (id INTEGER PRIMARY KEY, applied INTEGER DEFAULT 0)")
        cur.execute("INSERT INTO _subscription_migration(id,applied) VALUES(1,0) ON CONFLICT(id) DO NOTHING")
        cur.execute("SELECT applied FROM _subscription_migration WHERE id=1")
        if cur.fetchone()[0] == 0:
            cur.execute("UPDATE schools SET subscription_exempt=1")
            cur.execute("UPDATE _subscription_migration SET applied=1 WHERE id=1")
            print("Subscription migration: grandfathered all existing schools.")
    except Exception as e:
        print(f"Subscription migration note: {e}")

    try:
        cur.execute("SELECT COUNT(*) FROM necta_grades")
        if cur.fetchone()[0] == 0:
            o_level = [(80,100,'A',1),(70,79,'B',2),(60,69,'C',3),(50,59,'D',4),(0,49,'F',5)]
            a_level = [(80,100,'A',1),(70,79,'B',2),(60,69,'C',3),(50,59,'D',4),
                    (40,49,'E',5),(35,39,'S',6),(0,34,'F',7)]
            for i,(lo,hi,g,p) in enumerate(o_level):
                cur.execute("INSERT INTO necta_grades(level,min_score,max_score,grade,points,sort_order) VALUES('o_level',%s,%s,%s,%s,%s)",(lo,hi,g,p,i))
            for i,(lo,hi,g,p) in enumerate(a_level):
                cur.execute("INSERT INTO necta_grades(level,min_score,max_score,grade,points,sort_order) VALUES('a_level',%s,%s,%s,%s,%s)",(lo,hi,g,p,i))
            o_div = [(7,17,'I'),(18,21,'II'),(22,25,'III'),(26,33,'IV'),(34,50,'0')]
            a_div = [(3,9,'I'),(10,12,'II'),(13,17,'III'),(18,19,'IV'),(20,21,'0')]
            for i,(lo,hi,d) in enumerate(o_div):
                cur.execute("INSERT INTO necta_divisions(level,min_points,max_points,division,sort_order) VALUES('o_level',%s,%s,%s,%s)",(lo,hi,d,i))
            for i,(lo,hi,d) in enumerate(a_div):
                cur.execute("INSERT INTO necta_divisions(level,min_points,max_points,division,sort_order) VALUES('a_level',%s,%s,%s,%s)",(lo,hi,d,i))
    except Exception as e:
        print(f"necta seed note: {e}")
    try:
        cur.execute("""UPDATE students s
                       SET school_student_no = sub.rn
                       FROM (SELECT id, ROW_NUMBER() OVER (PARTITION BY school_id ORDER BY id) AS rn
                             FROM students WHERE school_student_no IS NULL) sub
                       WHERE s.id = sub.id""")
    except Exception as e:
        print(f"school_student_no backfill note: {e}")
    try:
        cur.execute("ALTER TABLE schools ADD COLUMN IF NOT EXISTS reg_code TEXT")
        cur.execute("SELECT id FROM schools WHERE reg_code IS NULL OR reg_code=''")
        for (missing_id,) in cur.fetchall():
            cur.execute("UPDATE schools SET reg_code=%s WHERE id=%s", (f"school-{missing_id}", missing_id))
        cur.execute("SELECT 1 FROM pg_indexes WHERE indexname='idx_schools_reg_code_ci'")
        if not cur.fetchone():
            cur.execute("CREATE UNIQUE INDEX idx_schools_reg_code_ci ON schools (LOWER(reg_code))")
    except Exception as e:
        print(f"reg_code migration note: {e}")

    try:
        cur.execute("INSERT INTO platform_payment_config(id) VALUES(1) ON CONFLICT DO NOTHING")
        # Partial unique index: blocks reuse of a transaction ID that's currently
        # pending or already funded an approval, but frees it up again if a
        # request is rejected or cancelled — so a school that mistyped some
        # OTHER field can resubmit with the same (real) transaction ID.
        cur.execute("CREATE INDEX IF NOT EXISTS idx_login_attempts_identifier ON login_attempts(identifier, attempted_at)")
        cur.execute("SELECT 1 FROM pg_indexes WHERE indexname='idx_payment_requests_txn_ci'")
        if not cur.fetchone():
            cur.execute("""CREATE UNIQUE INDEX idx_payment_requests_txn_ci
                           ON payment_requests (LOWER(transaction_id))
                           WHERE status IN ('pending','approved')""")
    except Exception as e:
        print(f"payment_requests migration note: {e}")
   
    # Superadmin from env
    sa_user = os.environ.get("SUPERADMIN_USERNAME","")
    sa_pass = os.environ.get("SUPERADMIN_PASSWORD","")
    if sa_user and sa_pass:
        try:
            cur.execute("SELECT username FROM superadmins WHERE username=%s", (sa_user,))
            if not cur.fetchone():
                cur.execute("INSERT INTO superadmins(username,password) VALUES(%s,%s)",
                            (sa_user, hash_password(sa_pass)))
                print(f"Superadmin '{sa_user}' created.")
        except Exception as e: print(f"Superadmin note: {e}")

    # Migration safety net: older deployments may have a `users` table created
    # before PRIMARY KEY(username, school_id) was added. Several routes rely on
    # ON CONFLICT(username, school_id), which requires a real unique constraint
    # on exactly that pair — without it, every such insert fails with
    # "no unique or exclusion constraint matching the ON CONFLICT specification".
    try:
        cur.execute("""
            SELECT 1 FROM pg_constraint
            WHERE conrelid = 'users'::regclass
              AND contype IN ('p','u')
              AND conkey = (
                  SELECT array_agg(attnum ORDER BY attnum)
                  FROM pg_attribute
                  WHERE attrelid = 'users'::regclass
                    AND attname IN ('username','school_id')
              )
        """)
        if not cur.fetchone():
            cur.execute("ALTER TABLE users ADD CONSTRAINT users_username_school_id_key UNIQUE (username, school_id)")
            print("Migration: added missing UNIQUE(username, school_id) constraint on users.")
    except Exception as e:
        print(f"Users unique-constraint check note: {e}")

    # Performance: these columns are filtered/joined on every students/marks/import
    # request. Without indexes, schools with thousands of students (e.g. bulk Excel
    # imports) see full table scans on every lookup — this gets slower as the school grows.
    try:
        cur.execute("CREATE INDEX IF NOT EXISTS idx_students_school ON students(school_id)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_students_school_phone ON students(school_id, phone_number)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_students_class ON students(class_id)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_students_stream ON students(stream_id)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_classes_school ON classes(school_id)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_streams_class ON streams(class_id)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_users_school_role ON users(school_id, role)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_exam_scores_student ON exam_scores(school_id, student_id)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_ca_scores_student ON ca_scores(school_id, student_id)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_student_payments_student ON student_payments(school_id, student_id)")
    except Exception as e:
        print(f"Index creation note: {e}")

    # Whole-class assignments have stream_id NULL, and Postgres treats NULLs as
    # distinct in UNIQUE, so duplicates slipped through. Remove existing dupes
    # (keep the oldest), then enforce uniqueness with NULL treated as 0.
    try:
        cur.execute("SAVEPOINT sp_assign_unique")
        cur.execute("""DELETE FROM subject_assignments a USING subject_assignments b
                       WHERE a.id > b.id AND a.school_id=b.school_id AND a.username=b.username
                         AND a.subject=b.subject AND a.class_id=b.class_id
                         AND COALESCE(a.stream_id,0)=COALESCE(b.stream_id,0)""")
        cur.execute("""CREATE UNIQUE INDEX IF NOT EXISTS idx_subject_assignments_unique
                       ON subject_assignments (school_id, username, subject, class_id, COALESCE(stream_id,0))""")
        cur.execute("RELEASE SAVEPOINT sp_assign_unique")
    except Exception as e:
        cur.execute("ROLLBACK TO SAVEPOINT sp_assign_unique")
        print(f"assignment unique-index note: {e}")
    # One payment can qualify a parent exactly once, ever. Without this, the same paid
    # parents re-qualify in every new cycle and mint free stars.
    try:
        cur.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_star_qp_payment_ref ON star_qualifying_parents(payment_reference)")
    except Exception as e:
        print(f"star payment-reference index note: {e}")
    # ── DRDEMIC MINI ─────────────────────────────────────────
    cur.execute("""
    CREATE TABLE IF NOT EXISTS mini_users (
        id SERIAL PRIMARY KEY,
        username TEXT NOT NULL,
        password TEXT NOT NULL,
        role TEXT NOT NULL DEFAULT 'owner',
        must_change_password INTEGER NOT NULL DEFAULT 0,
        token_version INTEGER NOT NULL DEFAULT 0,
        created_at TIMESTAMP DEFAULT NOW(),
        CHECK (role IN ('owner','parent'))
    );
    CREATE UNIQUE INDEX IF NOT EXISTS idx_mini_users_username ON mini_users (LOWER(username));
    CREATE TABLE IF NOT EXISTS mini_sheets (
        id SERIAL PRIMARY KEY,
        owner_id INTEGER NOT NULL REFERENCES mini_users(id),
        share_key TEXT NOT NULL UNIQUE,
        school_name TEXT NOT NULL DEFAULT '',
        exam_name TEXT NOT NULL DEFAULT '',
        sheet_type TEXT NOT NULL DEFAULT 'marks',
        grade_rules JSONB NOT NULL,
        data JSONB NOT NULL,
        logo_data TEXT,
        logo_mime TEXT,
        version INTEGER NOT NULL DEFAULT 1,
        published INTEGER NOT NULL DEFAULT 0,
        published_at TIMESTAMP,
        created_at TIMESTAMP DEFAULT NOW(),
        updated_at TIMESTAMP DEFAULT NOW()
    );
    CREATE INDEX IF NOT EXISTS idx_mini_sheets_owner ON mini_sheets(owner_id);
    CREATE TABLE IF NOT EXISTS mini_history (
        id SERIAL PRIMARY KEY,
        sheet_id INTEGER NOT NULL REFERENCES mini_sheets(id) ON DELETE CASCADE,
        editor TEXT,
        changed_at TIMESTAMP DEFAULT NOW(),
        changes JSONB NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_mini_history_sheet ON mini_history(sheet_id, id DESC);
    CREATE TABLE IF NOT EXISTS mini_recipients (
        sheet_id INTEGER NOT NULL REFERENCES mini_sheets(id) ON DELETE CASCADE,
        phone TEXT NOT NULL,
        PRIMARY KEY(sheet_id, phone)
    );
    CREATE INDEX IF NOT EXISTS idx_mini_recipients_phone ON mini_recipients(phone);
    ALTER TABLE mini_sheets ADD COLUMN IF NOT EXISTS class_name TEXT NOT NULL DEFAULT '';
    ALTER TABLE mini_users ADD COLUMN IF NOT EXISTS phone TEXT;
    ALTER TABLE mini_sheets ADD COLUMN IF NOT EXISTS pub_token TEXT;
    CREATE UNIQUE INDEX IF NOT EXISTS idx_mini_sheets_pub_token ON mini_sheets(pub_token);
    CREATE TABLE IF NOT EXISTS mini_students (
        id SERIAL PRIMARY KEY,
        owner_id INTEGER NOT NULL REFERENCES mini_users(id) ON DELETE CASCADE,
        name_norm TEXT NOT NULL,
        name TEXT NOT NULL,
        phone TEXT NOT NULL DEFAULT '',
        parent_user_id INTEGER REFERENCES mini_users(id) ON DELETE SET NULL,
        UNIQUE(owner_id, name_norm)
    );
    CREATE INDEX IF NOT EXISTS idx_mini_students_parent ON mini_students(parent_user_id);
    CREATE TABLE IF NOT EXISTS mini_restrictions (
        sheet_id INTEGER NOT NULL REFERENCES mini_sheets(id) ON DELETE CASCADE,
        name_norm TEXT NOT NULL,
        reason TEXT NOT NULL DEFAULT '',
        PRIMARY KEY(sheet_id, name_norm)
    );
    CREATE TABLE IF NOT EXISTS mini_announcements (
        id SERIAL PRIMARY KEY,
        sheet_id INTEGER NOT NULL REFERENCES mini_sheets(id) ON DELETE CASCADE,
        owner_id INTEGER NOT NULL,
        title TEXT NOT NULL,
        body TEXT NOT NULL,
        posted_at TIMESTAMP DEFAULT NOW()
    );
    CREATE INDEX IF NOT EXISTS idx_mini_ann_owner ON mini_announcements(owner_id, id DESC);
    ALTER TABLE mini_sheets ADD COLUMN IF NOT EXISTS grandfathered INTEGER NOT NULL DEFAULT 0;
    CREATE TABLE IF NOT EXISTS _mini_gf_migration (id INTEGER PRIMARY KEY, applied INTEGER DEFAULT 0);
    INSERT INTO _mini_gf_migration(id,applied) VALUES(1,0) ON CONFLICT(id) DO NOTHING;
    CREATE TABLE IF NOT EXISTS mini_access (
        user_id    INTEGER PRIMARY KEY REFERENCES mini_users(id) ON DELETE CASCADE,
        plan       TEXT NOT NULL DEFAULT '',
        expires_at TIMESTAMP NOT NULL,
        updated_at TIMESTAMP DEFAULT NOW()
    );
    CREATE TABLE IF NOT EXISTS mini_payments (
        id              SERIAL PRIMARY KEY,
        user_id         INTEGER NOT NULL REFERENCES mini_users(id) ON DELETE CASCADE,
        plan            TEXT NOT NULL,
        duration_days   INTEGER NOT NULL,
        amount          INTEGER NOT NULL,
        reference       TEXT UNIQUE,
        idempotency_key TEXT,
        phone           TEXT,
        status          TEXT NOT NULL DEFAULT 'pending',
        failure_reason  TEXT,
        applied         INTEGER NOT NULL DEFAULT 0,
        created_at      TIMESTAMP DEFAULT NOW(),
        paid_at         TIMESTAMP,
        expires_at      TIMESTAMP
    );
    CREATE INDEX IF NOT EXISTS idx_mini_payments_user ON mini_payments(user_id);
    CREATE TABLE IF NOT EXISTS mini_sheet_access (
        user_id  INTEGER NOT NULL REFERENCES mini_users(id) ON DELETE CASCADE,
        sheet_id INTEGER NOT NULL REFERENCES mini_sheets(id) ON DELETE CASCADE,
        added_at TIMESTAMP DEFAULT NOW(),
        PRIMARY KEY(user_id, sheet_id)
    );
    """)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS mini_agents (
        id                   SERIAL PRIMARY KEY,
        username             TEXT NOT NULL,
        password             TEXT NOT NULL,
        full_name            TEXT NOT NULL,
        phone                TEXT NOT NULL,
        status               TEXT NOT NULL DEFAULT 'new',
        ref_token            TEXT UNIQUE,
        token_version        INTEGER NOT NULL DEFAULT 0,
        requested_at         TIMESTAMP,
        decided_at           TIMESTAMP,
        decided_by           TEXT,
        decision_note        TEXT DEFAULT '',
        created_at           TIMESTAMP DEFAULT NOW(),
        CHECK (status IN ('new','requested','approved','rejected','suspended'))
    );
    CREATE UNIQUE INDEX IF NOT EXISTS idx_mini_agents_username ON mini_agents (LOWER(username));
    CREATE UNIQUE INDEX IF NOT EXISTS idx_mini_agents_phone ON mini_agents (phone);
    CREATE TABLE IF NOT EXISTS mini_agent_referrals (
        owner_id   INTEGER PRIMARY KEY REFERENCES mini_users(id) ON DELETE CASCADE,
        agent_id   INTEGER NOT NULL REFERENCES mini_agents(id),
        created_at TIMESTAMP DEFAULT NOW()
    );
    CREATE INDEX IF NOT EXISTS idx_mini_agent_ref_agent ON mini_agent_referrals(agent_id);
    CREATE TABLE IF NOT EXISTS mini_agent_qualifying (
        id             SERIAL PRIMARY KEY,
        owner_id       INTEGER NOT NULL REFERENCES mini_agent_referrals(owner_id) ON DELETE CASCADE,
        agent_id       INTEGER NOT NULL,
        parent_user_id INTEGER NOT NULL UNIQUE,
        payment_id     INTEGER NOT NULL UNIQUE,
        payer_phone    TEXT NOT NULL,
        qualified_at   TIMESTAMP DEFAULT NOW(),
        UNIQUE(owner_id, payer_phone)
    );
    CREATE TABLE IF NOT EXISTS mini_agent_rewards (
        id         SERIAL PRIMARY KEY,
        agent_id   INTEGER NOT NULL REFERENCES mini_agents(id),
        owner_id   INTEGER NOT NULL UNIQUE,
        amount     INTEGER NOT NULL,
        status     TEXT NOT NULL DEFAULT 'PENDING',
        created_at TIMESTAMP DEFAULT NOW(),
        decided_at TIMESTAMP,
        decided_by TEXT,
        note       TEXT DEFAULT '',
        CHECK (status IN ('PENDING','PAID','REJECTED'))
    );
    """)
    for _m in (
        "ALTER TABLE mini_agent_rewards ADD COLUMN IF NOT EXISTS payout_reference TEXT",
        "ALTER TABLE mini_agent_rewards ADD COLUMN IF NOT EXISTS payout_started_at TIMESTAMP",
        "ALTER TABLE mini_agent_rewards DROP CONSTRAINT IF EXISTS mini_agent_rewards_status_check",
        "ALTER TABLE mini_agent_rewards ADD CONSTRAINT mini_agent_rewards_status_check "
        "CHECK (status IN ('PENDING','PROCESSING','PAID','FAILED','REJECTED'))",
    ):
        try:
            cur.execute("SAVEPOINT sp_agent_mig")
            cur.execute(_m)
            cur.execute("RELEASE SAVEPOINT sp_agent_mig")
        except Exception as e:
            cur.execute("ROLLBACK TO SAVEPOINT sp_agent_mig")
            print(f"agent rewards migration note: {e}")
    cur.execute("""
    CREATE TABLE IF NOT EXISTS mini_student_access (
        owner_id   INTEGER NOT NULL REFERENCES mini_users(id) ON DELETE CASCADE,
        name_norm  TEXT NOT NULL,
        plan       TEXT NOT NULL DEFAULT '',
        expires_at TIMESTAMP NOT NULL,
        updated_at TIMESTAMP DEFAULT NOW(),
        PRIMARY KEY(owner_id, name_norm)
    );
    CREATE TABLE IF NOT EXISTS mini_student_payments (
        id              SERIAL PRIMARY KEY,
        owner_id        INTEGER NOT NULL REFERENCES mini_users(id) ON DELETE CASCADE,
        name_norm       TEXT NOT NULL,
        plan            TEXT NOT NULL,
        duration_days   INTEGER NOT NULL,
        amount          INTEGER NOT NULL,
        reference       TEXT UNIQUE,
        idempotency_key TEXT,
        phone           TEXT,
        status          TEXT NOT NULL DEFAULT 'pending',
        failure_reason  TEXT,
        applied         INTEGER NOT NULL DEFAULT 0,
        created_at      TIMESTAMP DEFAULT NOW(),
        paid_at         TIMESTAMP,
        expires_at      TIMESTAMP
    );
    CREATE INDEX IF NOT EXISTS idx_mini_student_pay_owner ON mini_student_payments(owner_id, name_norm);
    """)
    # ── DRDEMIC TUITION ──────────────────────────────────────
    cur.execute("""
    CREATE TABLE IF NOT EXISTS tuition_users (
        id SERIAL PRIMARY KEY,
        username TEXT NOT NULL,
        password TEXT NOT NULL,
        role TEXT NOT NULL,
        full_name TEXT NOT NULL DEFAULT '',
        phone TEXT NOT NULL DEFAULT '',
        must_change_password INTEGER NOT NULL DEFAULT 0,
        token_version INTEGER NOT NULL DEFAULT 0,
        created_at TIMESTAMP DEFAULT NOW(),
        CHECK (role IN ('teacher','student'))
    );
    CREATE UNIQUE INDEX IF NOT EXISTS idx_tuition_users_username ON tuition_users (LOWER(username));
    CREATE TABLE IF NOT EXISTS tuition_courses (
        id SERIAL PRIMARY KEY,
        teacher_id INTEGER NOT NULL REFERENCES tuition_users(id) ON DELETE CASCADE,
        subject TEXT NOT NULL,
        title TEXT NOT NULL DEFAULT '',
        price_tzs INTEGER NOT NULL DEFAULT 0,
        access_days INTEGER NOT NULL DEFAULT 30,
        max_students INTEGER NOT NULL DEFAULT 15,
        created_at TIMESTAMP DEFAULT NOW()
    );
    CREATE TABLE IF NOT EXISTS tuition_enrollments (
        course_id INTEGER NOT NULL REFERENCES tuition_courses(id) ON DELETE CASCADE,
        student_id INTEGER NOT NULL REFERENCES tuition_users(id) ON DELETE CASCADE,
        created_at TIMESTAMP DEFAULT NOW(),
        PRIMARY KEY(course_id, student_id)
    );
    CREATE TABLE IF NOT EXISTS tuition_sessions (
        id SERIAL PRIMARY KEY,
        course_id INTEGER NOT NULL REFERENCES tuition_courses(id) ON DELETE CASCADE,
        title TEXT NOT NULL,
        scheduled_at TIMESTAMP NOT NULL,
        video_file TEXT,
        video_size BIGINT,
        video_seconds INTEGER,
        status TEXT NOT NULL DEFAULT 'scheduled',
        teacher_available INTEGER NOT NULL DEFAULT 0,
        started_at TIMESTAMP,
        ended_at TIMESTAMP,
        created_at TIMESTAMP DEFAULT NOW(),
        CHECK (status IN ('scheduled','active','ended'))
    );
    CREATE INDEX IF NOT EXISTS idx_tuition_sessions_course ON tuition_sessions(course_id, scheduled_at);
    CREATE TABLE IF NOT EXISTS tuition_messages (
        id SERIAL PRIMARY KEY,
        session_id INTEGER NOT NULL REFERENCES tuition_sessions(id) ON DELETE CASCADE,
        student_id INTEGER NOT NULL,
        sender_role TEXT NOT NULL,
        body TEXT NOT NULL DEFAULT '',
        video_ts INTEGER,
        image_file TEXT,
        is_read INTEGER NOT NULL DEFAULT 0,
        created_at TIMESTAMP DEFAULT NOW()
    );
    CREATE INDEX IF NOT EXISTS idx_tuition_msgs ON tuition_messages(session_id, student_id, id);
    CREATE TABLE IF NOT EXISTS tuition_assignments (
        id SERIAL PRIMARY KEY,
        course_id INTEGER NOT NULL REFERENCES tuition_courses(id) ON DELETE CASCADE,
        title TEXT NOT NULL,
        instructions TEXT NOT NULL DEFAULT '',
        due_at TIMESTAMP,
        max_score INTEGER NOT NULL DEFAULT 100,
        file_path TEXT,
        file_name TEXT,
        created_at TIMESTAMP DEFAULT NOW()
    );
    CREATE TABLE IF NOT EXISTS tuition_submissions (
        id SERIAL PRIMARY KEY,
        assignment_id INTEGER NOT NULL REFERENCES tuition_assignments(id) ON DELETE CASCADE,
        student_id INTEGER NOT NULL REFERENCES tuition_users(id) ON DELETE CASCADE,
        body TEXT NOT NULL DEFAULT '',
        file_path TEXT,
        file_name TEXT,
        submitted_at TIMESTAMP DEFAULT NOW(),
        score REAL,
        feedback TEXT NOT NULL DEFAULT '',
        marked_at TIMESTAMP,
        UNIQUE(assignment_id, student_id)
    );
    CREATE TABLE IF NOT EXISTS tuition_access (
        student_id INTEGER NOT NULL REFERENCES tuition_users(id) ON DELETE CASCADE,
        course_id INTEGER NOT NULL REFERENCES tuition_courses(id) ON DELETE CASCADE,
        expires_at TIMESTAMP NOT NULL,
        updated_at TIMESTAMP DEFAULT NOW(),
        PRIMARY KEY(student_id, course_id)
    );
    CREATE TABLE IF NOT EXISTS tuition_payments (
        id SERIAL PRIMARY KEY,
        student_id INTEGER NOT NULL REFERENCES tuition_users(id) ON DELETE CASCADE,
        course_id INTEGER NOT NULL REFERENCES tuition_courses(id) ON DELETE CASCADE,
        amount INTEGER NOT NULL,
        fee_tzs INTEGER NOT NULL DEFAULT 0,
        duration_days INTEGER NOT NULL,
        reference TEXT UNIQUE,
        idempotency_key TEXT,
        phone TEXT,
        status TEXT NOT NULL DEFAULT 'pending',
        failure_reason TEXT,
        applied INTEGER NOT NULL DEFAULT 0,
        created_at TIMESTAMP DEFAULT NOW(),
        paid_at TIMESTAMP,
        expires_at TIMESTAMP
    );
    CREATE INDEX IF NOT EXISTS idx_tuition_payments_student ON tuition_payments(student_id, course_id);
    """)
    for _m in (
        """CREATE TABLE IF NOT EXISTS tuition_programs (
            id SERIAL PRIMARY KEY,
            teacher_id INTEGER NOT NULL REFERENCES tuition_users(id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            fee_tzs INTEGER NOT NULL DEFAULT 0,
            advance_tzs INTEGER NOT NULL DEFAULT 0,
            installments INTEGER NOT NULL DEFAULT 1,
            max_students INTEGER NOT NULL DEFAULT 100,
            status TEXT NOT NULL DEFAULT 'open',
            timetable TEXT NOT NULL DEFAULT '',
            join_token TEXT UNIQUE,
            created_at TIMESTAMP DEFAULT NOW()
        )""",
        "ALTER TABLE tuition_courses ADD COLUMN IF NOT EXISTS program_id INTEGER REFERENCES tuition_programs(id) ON DELETE SET NULL",
        "ALTER TABLE tuition_programs ADD COLUMN IF NOT EXISTS subjects JSONB NOT NULL DEFAULT '[]'::jsonb",
        "ALTER TABLE tuition_assignments ADD COLUMN IF NOT EXISTS kind TEXT NOT NULL DEFAULT 'assignment'",
        "ALTER TABLE tuition_users ADD COLUMN IF NOT EXISTS mini_user_id INTEGER",
        """CREATE TABLE IF NOT EXISTS tuition_applications (
            id SERIAL PRIMARY KEY,
            program_id INTEGER NOT NULL REFERENCES tuition_programs(id) ON DELETE CASCADE,
            student_id INTEGER NOT NULL REFERENCES tuition_users(id) ON DELETE CASCADE,
            full_name TEXT NOT NULL,
            phone TEXT NOT NULL DEFAULT '',
            subjects TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'applied',
            created_at TIMESTAMP DEFAULT NOW(),
            registered_at TIMESTAMP,
            UNIQUE(program_id, student_id)
        )""",
        """CREATE TABLE IF NOT EXISTS tuition_program_payments (
            id SERIAL PRIMARY KEY,
            program_id INTEGER NOT NULL REFERENCES tuition_programs(id) ON DELETE CASCADE,
            student_id INTEGER NOT NULL REFERENCES tuition_users(id) ON DELETE CASCADE,
            amount INTEGER NOT NULL,
            fee_tzs INTEGER NOT NULL DEFAULT 0,
            kind TEXT NOT NULL DEFAULT 'installment',
            reference TEXT UNIQUE,
            idempotency_key TEXT,
            phone TEXT,
            status TEXT NOT NULL DEFAULT 'pending',
            failure_reason TEXT,
            applied INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMP DEFAULT NOW(),
            paid_at TIMESTAMP
        )""",
        """CREATE TABLE IF NOT EXISTS tuition_notes (
            id SERIAL PRIMARY KEY,
            course_id INTEGER REFERENCES tuition_courses(id) ON DELETE CASCADE,
            program_id INTEGER REFERENCES tuition_programs(id) ON DELETE CASCADE,
            title TEXT NOT NULL,
            body TEXT NOT NULL DEFAULT '',
            file_path TEXT,
            file_name TEXT,
            created_at TIMESTAMP DEFAULT NOW()
        )""",
        "ALTER TABLE tuition_courses ADD COLUMN IF NOT EXISTS charge_mode TEXT NOT NULL DEFAULT 'course'",
        "ALTER TABLE tuition_courses ADD COLUMN IF NOT EXISTS join_token TEXT",
        "UPDATE tuition_courses SET join_token = md5(random()::text || id::text) WHERE join_token IS NULL",
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_tuition_courses_token ON tuition_courses(join_token)",
        "ALTER TABLE tuition_sessions ADD COLUMN IF NOT EXISTS teacher_last_seen TIMESTAMP",
        "ALTER TABLE tuition_sessions ADD COLUMN IF NOT EXISTS price_tzs INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE tuition_sessions ADD COLUMN IF NOT EXISTS share_token TEXT",
        "UPDATE tuition_sessions SET share_token = md5(random()::text || id::text) WHERE share_token IS NULL",
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_tuition_sessions_token ON tuition_sessions(share_token)",
        "ALTER TABLE tuition_payments ADD COLUMN IF NOT EXISTS session_id INTEGER REFERENCES tuition_sessions(id) ON DELETE CASCADE",
        """CREATE TABLE IF NOT EXISTS tuition_session_access (
            student_id INTEGER NOT NULL REFERENCES tuition_users(id) ON DELETE CASCADE,
            session_id INTEGER NOT NULL REFERENCES tuition_sessions(id) ON DELETE CASCADE,
            expires_at TIMESTAMP NOT NULL,
            updated_at TIMESTAMP DEFAULT NOW(),
            PRIMARY KEY(student_id, session_id)
        )""",
        "ALTER TABLE tuition_users ALTER COLUMN role DROP NOT NULL",
        "ALTER TABLE tuition_users ADD COLUMN IF NOT EXISTS google_sub TEXT",
        "ALTER TABLE tuition_users ADD COLUMN IF NOT EXISTS email TEXT DEFAULT ''",
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_tuition_users_google ON tuition_users(google_sub)",    
        """CREATE TABLE IF NOT EXISTS tuition_ratings (
            teacher_id INTEGER NOT NULL REFERENCES tuition_users(id) ON DELETE CASCADE,
            student_id INTEGER NOT NULL REFERENCES tuition_users(id) ON DELETE CASCADE,
            stars      INTEGER NOT NULL CHECK (stars BETWEEN 1 AND 5),
            comment    TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMP DEFAULT NOW(),
            updated_at TIMESTAMP DEFAULT NOW(),
            PRIMARY KEY(teacher_id, student_id)
        )""",
        "CREATE INDEX IF NOT EXISTS idx_tuition_sessions_sched ON tuition_sessions(scheduled_at)",
        "ALTER TABLE tuition_programs ADD COLUMN IF NOT EXISTS duration_days INTEGER NOT NULL DEFAULT 90",
        "ALTER TABLE tuition_programs ADD COLUMN IF NOT EXISTS trial_days INTEGER NOT NULL DEFAULT 7",
        "ALTER TABLE tuition_applications ADD COLUMN IF NOT EXISTS access_until TIMESTAMP",
        # already-registered students get a trial week instead of being locked out on deploy
        "UPDATE tuition_applications SET access_until=(NOW() AT TIME ZONE 'utc')+INTERVAL '7 days' WHERE status='registered' AND access_until IS NULL",
            "ALTER TABLE tuition_sessions ADD COLUMN IF NOT EXISTS kind TEXT NOT NULL DEFAULT 'video'",
        """CREATE TABLE IF NOT EXISTS tuition_questions (
            id SERIAL PRIMARY KEY,
            session_id INTEGER NOT NULL REFERENCES tuition_sessions(id) ON DELETE CASCADE,
            position INTEGER NOT NULL DEFAULT 1,
            body TEXT NOT NULL DEFAULT '',
            image_file TEXT,
            other_feedback TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMP DEFAULT NOW()
        )""",
        "CREATE INDEX IF NOT EXISTS idx_tuition_questions_session ON tuition_questions(session_id, position)",
        """CREATE TABLE IF NOT EXISTS tuition_answer_rules (
            id SERIAL PRIMARY KEY,
            question_id INTEGER NOT NULL REFERENCES tuition_questions(id) ON DELETE CASCADE,
            answer TEXT NOT NULL,
            is_correct INTEGER NOT NULL DEFAULT 0,
            feedback TEXT NOT NULL DEFAULT ''
        )""",
        """CREATE TABLE IF NOT EXISTS tuition_attempts (
            id SERIAL PRIMARY KEY,
            question_id INTEGER NOT NULL REFERENCES tuition_questions(id) ON DELETE CASCADE,
            student_id INTEGER NOT NULL REFERENCES tuition_users(id) ON DELETE CASCADE,
            answer TEXT NOT NULL,
            is_correct INTEGER NOT NULL DEFAULT 0,
            feedback TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMP DEFAULT NOW()
        )""",
        "CREATE INDEX IF NOT EXISTS idx_tuition_attempts_q ON tuition_attempts(question_id, student_id)",
        "ALTER TABLE tuition_messages ADD COLUMN IF NOT EXISTS question_id INTEGER REFERENCES tuition_questions(id) ON DELETE SET NULL",
        "ALTER TABLE tuition_courses ADD COLUMN IF NOT EXISTS prog_subject TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE tuition_notes ADD COLUMN IF NOT EXISTS subject TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE tuition_submissions ADD COLUMN IF NOT EXISTS annotations JSONB",
    ):
        cur.execute(_m)
    # Mini: every sheet already published when the subscription lock ships stays free forever. Runs once.
    cur.execute("SELECT applied FROM _mini_gf_migration WHERE id=1")
    if cur.fetchone()[0] == 0:
        cur.execute("UPDATE mini_sheets SET grandfathered=1 WHERE published=1")
        cur.execute("UPDATE _mini_gf_migration SET applied=1 WHERE id=1")
        print("Mini migration: grandfathered already-published sheets.")
    con.commit(); cur.close(); con.close()
    print("DB ready (multi-tenant).")

   