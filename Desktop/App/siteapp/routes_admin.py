"""Admin authentication and dashboard routes."""

from flask import flash, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash

from .db import get_db
from .security import admin_required


def register_admin_routes(app):
    @app.route("/admin", methods=["GET", "POST"])
    def admin_login():
        if session.get("is_admin"):
            return redirect(url_for("admin_dashboard"))
        password_hash = app.config["ADMIN_PASSWORD_HASH"]
        configured = bool(password_hash)
        if request.method == "POST":
            password = request.form.get("password", "")
            if not configured:
                flash("Admin login is not configured. Set ADMIN_PASSWORD_HASH and restart the app.", "error")
            elif check_password_hash(
                password_hash, password if len(password) <= 128 else "invalid-password-input"
            ):
                session.clear()
                session["is_admin"] = True
                return redirect(url_for("admin_dashboard"))
            else:
                flash("Unable to sign in with those credentials.", "error")
        return render_template("admin_login.html", configured=configured)

    @app.get("/admin/dashboard")
    @admin_required
    def admin_dashboard():
        database = get_db()
        people = database.execute(
            """SELECT id, username AS name, created_at, last_seen_at,
                      CASE WHEN last_seen_at >= datetime('now', '-5 minutes')
                           THEN 1 ELSE 0 END AS is_active
               FROM users WHERE is_demo = 0
               ORDER BY is_active DESC, username COLLATE NOCASE"""
        ).fetchall()
        active_user_count = sum(person["is_active"] for person in people)
        tool_requests = database.execute(
            """SELECT tool_requests.id, tool_requests.tool_name, tool_requests.website,
                      tool_requests.category, tool_requests.reason, tool_requests.status,
                      tool_requests.created_at, users.username AS requester
               FROM tool_requests JOIN users ON users.id = tool_requests.user_id
               ORDER BY CASE tool_requests.status WHEN 'pending' THEN 0 ELSE 1 END,
                        tool_requests.created_at DESC"""
        ).fetchall()
        community_prompts = database.execute(
            """SELECT community_prompts.id, community_prompts.title,
                      community_prompts.category, community_prompts.is_demo,
                      community_prompts.prompt_text, community_prompts.tool_slug,
                      community_prompts.created_at, users.username AS author
               FROM community_prompts JOIN users ON users.id = community_prompts.user_id
               ORDER BY community_prompts.created_at DESC, community_prompts.id DESC
               LIMIT 100"""
        ).fetchall()
        help_threads = []
        for row in database.execute(
            """SELECT help_conversations.id, help_conversations.updated_at,
                      users.username AS requester
               FROM help_conversations JOIN users ON users.id = help_conversations.user_id
               ORDER BY help_conversations.updated_at DESC"""
        ).fetchall():
            thread = dict(row)
            thread["messages"] = database.execute(
                "SELECT sender, body, created_at FROM help_messages "
                "WHERE conversation_id = ? ORDER BY id",
                (thread["id"],),
            ).fetchall()
            help_threads.append(thread)
        return render_template(
            "admin_dashboard.html", people=people, tool_requests=tool_requests,
            help_threads=help_threads, community_prompts=community_prompts,
            active_user_count=active_user_count,
        )

    @app.post("/admin/tool-requests/<int:request_id>/review")
    @admin_required
    def admin_review_tool_request(request_id):
        database = get_db()
        suggestion = database.execute(
            "SELECT id FROM tool_requests WHERE id = ?", (request_id,)
        ).fetchone()
        if suggestion is None:
            flash("That tool request no longer exists.", "error")
        else:
            database.execute(
                "UPDATE tool_requests SET status = 'reviewed' WHERE id = ?",
                (request_id,),
            )
            database.commit()
            flash("Tool request marked as reviewed.", "success")
        return redirect(url_for("admin_dashboard"))

    @app.post("/admin/users/<int:user_id>/delete")
    @admin_required
    def admin_delete_user(user_id):
        database = get_db()
        user = database.execute(
            "SELECT username FROM users WHERE id = ?", (user_id,)
        ).fetchone()
        if user is None:
            flash("That account no longer exists.", "error")
        else:
            database.execute("BEGIN IMMEDIATE")
            database.execute("DELETE FROM magic_link_tokens WHERE user_id = ?", (user_id,))
            database.execute("DELETE FROM users WHERE id = ?", (user_id,))
            database.commit()
            flash(f"Deleted the {user['username']} account.", "success")
        return redirect(url_for("admin_dashboard"))

    @app.post("/admin/logout")
    @admin_required
    def admin_logout():
        session.clear()
        return redirect(url_for("admin_login"))
