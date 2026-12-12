"""SQLite connection and schema management."""

import sqlite3
import os
from pathlib import Path

from flask import current_app, g


def get_db():
    if "db" not in g:
        instance_path = Path(current_app.instance_path)
        instance_path.mkdir(parents=True, exist_ok=True, mode=0o700)
        database_path = instance_path / current_app.config["DATABASE"]
        g.db = sqlite3.connect(database_path, timeout=10)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA busy_timeout = 10000")
        g.db.execute("PRAGMA foreign_keys = ON")
        g.db.execute("PRAGMA secure_delete = ON")
        if os.name == "posix":
            try:
                os.chmod(instance_path, 0o700)
                os.chmod(database_path, 0o600)
            except OSError as error:
                current_app.logger.warning("Could not restrict SQLite file permissions: %s", error)
    return g.db


def close_db(_error=None):
    database = g.pop("db", None)
    if database is not None:
        database.close()


def init_db():
    database = get_db()
    database.execute("PRAGMA journal_mode = WAL")
    database.execute(
        """CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL COLLATE NOCASE UNIQUE,
            password_hash TEXT NOT NULL,
            session_version INTEGER NOT NULL DEFAULT 0,
            subscription_plan TEXT NOT NULL DEFAULT 'free',
            subscription_status TEXT NOT NULL DEFAULT 'active',
            email TEXT,
            email_verified INTEGER NOT NULL DEFAULT 0,
            avatar_id TEXT NOT NULL DEFAULT 'spark',
            is_demo INTEGER NOT NULL DEFAULT 0,
            last_seen_at TIMESTAMP,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )"""
    )
    attempt_tables = (
        "user_login_attempts", "registration_attempts", "magic_link_attempts",
    )
    for table in attempt_tables:
        database.execute(
            f"CREATE TABLE IF NOT EXISTS {table} (ip_key TEXT NOT NULL, attempted_at REAL NOT NULL)"
        )
        database.execute(
            f"CREATE INDEX IF NOT EXISTS idx_{table}_time ON {table} (ip_key, attempted_at)"
        )

    user_columns = {row["name"] for row in database.execute("PRAGMA table_info(users)")}
    migrations = {
        "session_version": "INTEGER NOT NULL DEFAULT 0",
        "subscription_plan": "TEXT NOT NULL DEFAULT 'free'",
        "subscription_status": "TEXT NOT NULL DEFAULT 'active'",
        "email": "TEXT",
        "email_verified": "INTEGER NOT NULL DEFAULT 0",
        "email_verification_expires_at": "REAL",
        "avatar_id": "TEXT NOT NULL DEFAULT 'spark'",
        "is_demo": "INTEGER NOT NULL DEFAULT 0",
        "last_seen_at": "TIMESTAMP",
        "stripe_customer_id": "TEXT",
        "stripe_subscription_id": "TEXT",
    }
    for column, definition in migrations.items():
        if column not in user_columns:
            database.execute(f"ALTER TABLE users ADD COLUMN {column} {definition}")
            if column == "email_verification_expires_at":
                database.execute(
                    """UPDATE users SET email_verification_expires_at =
                         CAST(strftime('%s', created_at) AS REAL) + 86400
                       WHERE email_verified = 0 AND is_demo = 0"""
                )
    database.execute(
        "CREATE INDEX IF NOT EXISTS idx_users_unverified_expiry "
        "ON users (email_verified, email_verification_expires_at)"
    )

    database.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_stripe_customer ON users(stripe_customer_id) WHERE stripe_customer_id IS NOT NULL")
    database.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_stripe_subscription ON users(stripe_subscription_id) WHERE stripe_subscription_id IS NOT NULL")
    database.execute(
        "CREATE TABLE IF NOT EXISTS stripe_webhook_events (event_id TEXT PRIMARY KEY, processed_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP)"
    )

    database.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_email_unique "
        "ON users(email COLLATE NOCASE) WHERE email IS NOT NULL AND email != ''"
    )
    database.execute(
        """CREATE TABLE IF NOT EXISTS magic_link_tokens (
            token_hash TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            purpose TEXT NOT NULL CHECK (purpose IN ('login', 'verify_email')),
            expires_at REAL NOT NULL,
            consumed_at REAL
        )"""
    )
    database.execute(
        """CREATE TABLE IF NOT EXISTS tool_comments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tool_slug TEXT NOT NULL,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            parent_id INTEGER REFERENCES tool_comments(id) ON DELETE CASCADE,
            body TEXT NOT NULL CHECK (length(body) BETWEEN 1 AND 1000),
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )"""
    )
    comment_columns = {row["name"] for row in database.execute("PRAGMA table_info(tool_comments)")}
    if "parent_id" not in comment_columns:
        database.execute(
            "ALTER TABLE tool_comments ADD COLUMN parent_id "
            "INTEGER REFERENCES tool_comments(id) ON DELETE CASCADE"
        )
    database.execute(
        "CREATE INDEX IF NOT EXISTS idx_tool_comments_tool_time "
        "ON tool_comments (tool_slug, created_at DESC, id DESC)"
    )
    database.execute(
        "CREATE INDEX IF NOT EXISTS idx_tool_comments_parent "
        "ON tool_comments (parent_id)"
    )
    database.execute(
        "CREATE INDEX IF NOT EXISTS idx_tool_comments_user_time "
        "ON tool_comments (user_id, created_at)"
    )
    database.execute(
        """CREATE TABLE IF NOT EXISTS tool_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            tool_name TEXT NOT NULL,
            website TEXT NOT NULL,
            category TEXT NOT NULL,
            reason TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'reviewed')),
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )"""
    )
    database.execute(
        "CREATE INDEX IF NOT EXISTS idx_tool_requests_status_time "
        "ON tool_requests (status, created_at DESC)"
    )
    database.execute(
        """CREATE TABLE IF NOT EXISTS help_conversations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )"""
    )
    database.execute(
        """CREATE TABLE IF NOT EXISTS help_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id INTEGER NOT NULL REFERENCES help_conversations(id) ON DELETE CASCADE,
            sender TEXT NOT NULL CHECK (sender IN ('user', 'assistant')),
            body TEXT NOT NULL CHECK (length(body) BETWEEN 1 AND 4000),
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )"""
    )
    database.execute(
        "CREATE INDEX IF NOT EXISTS idx_help_messages_conversation "
        "ON help_messages (conversation_id, id)"
    )
    database.execute(
        """CREATE TABLE IF NOT EXISTS user_tool_notes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            tool_slug TEXT NOT NULL,
            title TEXT NOT NULL CHECK (length(title) BETWEEN 1 AND 120),
            body TEXT NOT NULL CHECK (length(body) BETWEEN 1 AND 10000),
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )"""
    )
    database.execute(
        "CREATE INDEX IF NOT EXISTS idx_user_tool_notes_owner "
        "ON user_tool_notes (user_id, tool_slug, updated_at DESC)"
    )
    database.execute(
        """CREATE TABLE IF NOT EXISTS user_tool_prompts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            tool_slug TEXT NOT NULL,
            title TEXT NOT NULL CHECK (length(title) BETWEEN 1 AND 120),
            prompt_text TEXT NOT NULL CHECK (length(prompt_text) BETWEEN 1 AND 5000),
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )"""
    )
    database.execute(
        "CREATE INDEX IF NOT EXISTS idx_user_tool_prompts_owner "
        "ON user_tool_prompts (user_id, tool_slug, updated_at DESC)"
    )
    database.execute(
        """CREATE TABLE IF NOT EXISTS community_prompts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            tool_slug TEXT,
            category TEXT NOT NULL DEFAULT 'Other',
            image_filename TEXT,
            is_demo INTEGER NOT NULL DEFAULT 0,
            title TEXT NOT NULL CHECK (length(title) BETWEEN 1 AND 80),
            prompt_text TEXT NOT NULL CHECK (length(prompt_text) BETWEEN 1 AND 1500),
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )"""
    )
    community_prompt_columns = {
        row["name"] for row in database.execute("PRAGMA table_info(community_prompts)")
    }
    if "image_filename" not in community_prompt_columns:
        database.execute("ALTER TABLE community_prompts ADD COLUMN image_filename TEXT")
    if "is_demo" not in community_prompt_columns:
        database.execute("ALTER TABLE community_prompts ADD COLUMN is_demo INTEGER NOT NULL DEFAULT 0")
    if "category" not in community_prompt_columns:
        database.execute("ALTER TABLE community_prompts ADD COLUMN category TEXT NOT NULL DEFAULT 'Other'")
    database.execute(
        "CREATE INDEX IF NOT EXISTS idx_community_prompts_feed "
        "ON community_prompts (created_at DESC, id DESC)"
    )
    database.execute(
        "CREATE INDEX IF NOT EXISTS idx_community_prompts_category_feed "
        "ON community_prompts (category, created_at DESC, id DESC)"
    )
    database.execute(
        """CREATE TABLE IF NOT EXISTS community_prompt_ratings (
            prompt_id INTEGER NOT NULL REFERENCES community_prompts(id) ON DELETE CASCADE,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            rating INTEGER NOT NULL CHECK (rating BETWEEN 1 AND 5),
            is_demo INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (prompt_id, user_id)
        )"""
    )
    rating_columns = {
        row["name"] for row in database.execute("PRAGMA table_info(community_prompt_ratings)")
    }
    if "is_demo" not in rating_columns:
        database.execute(
            "ALTER TABLE community_prompt_ratings ADD COLUMN is_demo INTEGER NOT NULL DEFAULT 0"
        )
    database.execute(
        "CREATE INDEX IF NOT EXISTS idx_prompt_ratings_prompt "
        "ON community_prompt_ratings (prompt_id, rating)"
    )
    database.execute(
        """CREATE TABLE IF NOT EXISTS prompt_folders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            name TEXT NOT NULL CHECK (length(name) BETWEEN 1 AND 50),
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (user_id, name COLLATE NOCASE)
        )"""
    )
    prompt_folder_columns = {
        row["name"] for row in database.execute("PRAGMA table_info(prompt_folders)")
    }
    if "is_public" not in prompt_folder_columns:
        database.execute(
            "ALTER TABLE prompt_folders ADD COLUMN is_public INTEGER NOT NULL DEFAULT 0"
        )
    if "category" not in prompt_folder_columns:
        database.execute(
            "ALTER TABLE prompt_folders ADD COLUMN category TEXT NOT NULL DEFAULT 'Other'"
        )
    if "sort_order" not in prompt_folder_columns:
        database.execute(
            "ALTER TABLE prompt_folders ADD COLUMN sort_order INTEGER NOT NULL DEFAULT 0"
        )
        existing_folders = database.execute(
            "SELECT id, user_id FROM prompt_folders ORDER BY user_id, created_at, id"
        ).fetchall()
        next_order = {}
        for folder in existing_folders:
            order = next_order.get(folder["user_id"], 0)
            database.execute(
                "UPDATE prompt_folders SET sort_order = ? WHERE id = ?",
                (order, folder["id"]),
            )
            next_order[folder["user_id"]] = order + 1
    database.execute(
        "CREATE INDEX IF NOT EXISTS idx_prompt_folders_owner "
        "ON prompt_folders (user_id, name COLLATE NOCASE)"
    )
    database.execute(
        "CREATE INDEX IF NOT EXISTS idx_prompt_folders_order "
        "ON prompt_folders (user_id, sort_order, name COLLATE NOCASE)"
    )
    database.execute(
        """CREATE TABLE IF NOT EXISTS saved_community_prompts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            folder_id INTEGER NOT NULL REFERENCES prompt_folders(id) ON DELETE CASCADE,
            prompt_id INTEGER NOT NULL REFERENCES community_prompts(id) ON DELETE CASCADE,
            saved_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (folder_id, prompt_id)
        )"""
    )
    database.execute(
        "CREATE INDEX IF NOT EXISTS idx_saved_community_prompts_folder "
        "ON saved_community_prompts (folder_id, saved_at DESC)"
    )
    saved_prompt_columns = {
        row["name"] for row in database.execute("PRAGMA table_info(saved_community_prompts)")
    }
    if "sort_order" not in saved_prompt_columns:
        database.execute(
            "ALTER TABLE saved_community_prompts ADD COLUMN sort_order INTEGER NOT NULL DEFAULT 0"
        )
        reorder_project_items = True
    else:
        reorder_project_items = False
    database.execute(
        "CREATE INDEX IF NOT EXISTS idx_saved_community_prompts_order "
        "ON saved_community_prompts (folder_id, sort_order, prompt_id)"
    )
    database.execute(
        """CREATE TABLE IF NOT EXISTS project_prompts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            folder_id INTEGER NOT NULL REFERENCES prompt_folders(id) ON DELETE CASCADE,
            title TEXT NOT NULL CHECK (length(title) BETWEEN 1 AND 80),
            prompt_text TEXT NOT NULL CHECK (length(prompt_text) BETWEEN 1 AND 1500),
            tool_slug TEXT,
            sort_order INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )"""
    )
    project_prompt_columns = {
        row["name"] for row in database.execute("PRAGMA table_info(project_prompts)")
    }
    if "sort_order" not in project_prompt_columns:
        database.execute(
            "ALTER TABLE project_prompts ADD COLUMN sort_order INTEGER NOT NULL DEFAULT 0"
        )
        reorder_project_items = True
    if reorder_project_items:
        folder_ids = database.execute(
            "SELECT id FROM prompt_folders ORDER BY id"
        ).fetchall()
        for folder_row in folder_ids:
            folder_id = folder_row["id"]
            items = database.execute(
                """SELECT 'feed' AS item_type, prompt_id AS item_id, saved_at AS item_date
                   FROM saved_community_prompts WHERE folder_id = ?
                   UNION ALL
                   SELECT 'owner' AS item_type, id AS item_id, created_at AS item_date
                   FROM project_prompts WHERE folder_id = ?
                   ORDER BY item_date, item_type, item_id""",
                (folder_id, folder_id),
            ).fetchall()
            for order, item in enumerate(items):
                table, key = (
                    ("saved_community_prompts", "prompt_id")
                    if item["item_type"] == "feed"
                    else ("project_prompts", "id")
                )
                database.execute(
                    f"UPDATE {table} SET sort_order = ? WHERE folder_id = ? AND {key} = ?",
                    (order, folder_id, item["item_id"]),
                )
    database.execute(
        "CREATE INDEX IF NOT EXISTS idx_project_prompts_folder "
        "ON project_prompts (folder_id, updated_at DESC, id DESC)"
    )
    database.execute(
        "CREATE INDEX IF NOT EXISTS idx_project_prompts_order "
        "ON project_prompts (folder_id, sort_order, id)"
    )
    database.execute(
        """CREATE TABLE IF NOT EXISTS user_profiles (
            user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            bio TEXT NOT NULL DEFAULT '',
            prompt1_title TEXT NOT NULL DEFAULT '', prompt1_text TEXT NOT NULL DEFAULT '',
            prompt2_title TEXT NOT NULL DEFAULT '', prompt2_text TEXT NOT NULL DEFAULT '',
            prompt3_title TEXT NOT NULL DEFAULT '', prompt3_text TEXT NOT NULL DEFAULT '',
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )"""
    )
    # Remove the old guestbook table while retaining the accounts database.
    database.execute("DROP TABLE IF EXISTS notes")
    # Movie-specific saved items are not part of the AI tools app.
    database.execute("DROP TABLE IF EXISTS favorites")
    database.commit()
