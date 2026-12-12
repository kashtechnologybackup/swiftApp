"""Public community feed for funny AI prompts."""

import sqlite3

from flask import flash, g, redirect, render_template, request, url_for

from .db import get_db
from .routes_tools import tool_slug
from .security import admin_required
from .prompt_categories import PROMPT_CATEGORIES
from .tools_catalog import TOOLS

def register_feed_routes(app):
    tools_by_slug = {tool_slug(tool): tool for tool in TOOLS}

    def is_premium_user(user):
        return (
            (user["subscription_plan"] or "").casefold() == "premium"
            and (user["subscription_status"] or "").casefold() in {"active", "trialing"}
        )

    def project_prompt_count(database, folder_id):
        return database.execute(
            """SELECT (SELECT COUNT(*) FROM saved_community_prompts WHERE folder_id = ?)
                      + (SELECT COUNT(*) FROM project_prompts WHERE folder_id = ?)""",
            (folder_id, folder_id),
        ).fetchone()[0]

    def project_prompt_limit(user):
        return 100 if is_premium_user(user) else 10

    def next_project_prompt_order(database, folder_id):
        return database.execute(
            """SELECT COALESCE(MAX(sort_order), -1) + 1 FROM (
                   SELECT sort_order FROM saved_community_prompts WHERE folder_id = ?
                   UNION ALL
                   SELECT sort_order FROM project_prompts WHERE folder_id = ?
               )""",
            (folder_id, folder_id),
        ).fetchone()[0]

    @app.route("/feed", methods=["GET", "POST"])
    def feed():
        database = get_db()
        if request.method == "POST":
            if g.user is None:
                flash("Sign in to post a prompt.", "error")
                return redirect(url_for("login"))
            if request.files:
                flash("Pictures aren’t supported in Feed posts. You can post text prompts and choose an AI tool.", "error")
                return redirect(url_for("feed"))
            prompt_text = request.form.get("prompt_text", "").strip()
            selected_tool = request.form.get("tool_slug", "").strip()
            selected_category = request.form.get("category", "").strip()
            if not 1 <= len(prompt_text) <= 1500:
                flash("Prompts must be between 1 and 1,500 characters.", "error")
            elif selected_category not in PROMPT_CATEGORIES:
                flash("Choose a prompt category.", "error")
            elif selected_tool and selected_tool not in tools_by_slug:
                flash("Choose an AI tool from the list or select Any tool.", "error")
            else:
                title = prompt_text.splitlines()[0].strip()[:80] or "Community prompt"
                if is_premium_user(g.user):
                    database.execute(
                        "INSERT INTO community_prompts (user_id, tool_slug, category, title, prompt_text) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (g.user["id"], selected_tool or None, selected_category, title, prompt_text),
                    )
                else:
                    database.execute("BEGIN IMMEDIATE")
                    daily_posts = database.execute(
                        """SELECT COUNT(*) FROM community_prompts
                           WHERE user_id = ? AND created_at >= datetime('now', 'start of day')
                             AND created_at < datetime('now', 'start of day', '+1 day')""",
                        (g.user["id"],),
                    ).fetchone()[0]
                    if daily_posts >= 1:
                        database.rollback()
                        flash("Basic accounts can post one Feed prompt each day. Upgrade to Premium for unlimited posts.", "error")
                        return redirect(url_for("feed"))
                    database.execute(
                        "INSERT INTO community_prompts (user_id, tool_slug, category, title, prompt_text) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (g.user["id"], selected_tool or None, selected_category, title, prompt_text),
                    )
                database.commit()
                flash("Your prompt is live in the community feed.", "success")
                return redirect(url_for("feed"))

        current_user_id = g.user["id"] if g.user else -1
        daily_post_count = 0
        is_premium = bool(g.user and is_premium_user(g.user))
        if g.user is not None and not is_premium:
            daily_post_count = database.execute(
                """SELECT COUNT(*) FROM community_prompts
                   WHERE user_id = ? AND created_at >= datetime('now', 'start of day')
                     AND created_at < datetime('now', 'start of day', '+1 day')""",
                (g.user["id"],),
            ).fetchone()[0]
        sort_by = "top" if request.args.get("sort") == "top" else "recent"
        selected_category = request.args.get("category", "")
        if selected_category not in PROMPT_CATEGORIES:
            selected_category = ""
        order_by = (
            "rating_count DESC, average_rating DESC, community_prompts.created_at DESC"
            if sort_by == "top" else
            "community_prompts.created_at DESC, community_prompts.id DESC"
        )
        posts_query = """SELECT community_prompts.id, community_prompts.user_id,
                      community_prompts.tool_slug, community_prompts.title,
                      community_prompts.category, community_prompts.prompt_text,
                      community_prompts.created_at, community_prompts.is_demo,
                      users.username AS author, users.avatar_id AS author_avatar,
                      (SELECT ROUND(AVG(rating), 1) FROM community_prompt_ratings
                       WHERE prompt_id = community_prompts.id) AS average_rating,
                      (SELECT COUNT(*) FROM community_prompt_ratings
                       WHERE prompt_id = community_prompts.id) AS rating_count,
                      (SELECT COUNT(*) FROM community_prompt_ratings
                       WHERE prompt_id = community_prompts.id AND is_demo = 1) AS demo_rating_count,
                      (SELECT rating FROM community_prompt_ratings
                       WHERE prompt_id = community_prompts.id AND user_id = ?) AS user_rating
               FROM community_prompts JOIN users ON users.id = community_prompts.user_id"""
        posts_params = [current_user_id]
        if selected_category:
            posts_query += " WHERE community_prompts.category = ?"
            posts_params.append(selected_category)
        posts_query += " ORDER BY " + order_by + " LIMIT 100"
        posts = database.execute(posts_query, posts_params).fetchall()
        folders = database.execute(
            "SELECT id, name, is_public, category FROM prompt_folders WHERE user_id = ? ORDER BY sort_order, name COLLATE NOCASE",
            (current_user_id,),
        ).fetchall() if g.user else []
        return render_template(
            "community_feed.html", posts=posts,
            tools=[{**tool, "slug": tool_slug(tool)} for tool in TOOLS],
            tools_by_slug=tools_by_slug, folders=folders, sort_by=sort_by,
            prompt_categories=PROMPT_CATEGORIES, selected_category=selected_category,
            is_premium=is_premium, daily_post_count=daily_post_count,
        )

    @app.get("/projects")
    def public_projects():
        selected_category = request.args.get("category", "")
        if selected_category not in PROMPT_CATEGORIES:
            selected_category = ""
        database = get_db()
        query = """SELECT f.id, f.name, f.category, f.created_at,
                          u.username AS author, u.avatar_id AS author_avatar, u.is_demo AS author_is_demo,
                          s.sort_order, p.id AS prompt_id, p.title, p.prompt_text, p.tool_slug, p.category AS prompt_category
                   FROM prompt_folders AS f
                   JOIN users AS u ON u.id = f.user_id
                   LEFT JOIN saved_community_prompts AS s ON s.folder_id = f.id
                   LEFT JOIN community_prompts AS p ON p.id = s.prompt_id
                   WHERE f.is_public = 1"""
        params = []
        if selected_category:
            query += " AND f.category = ?"
            params.append(selected_category)
        query += " ORDER BY f.created_at DESC, f.id DESC, s.saved_at DESC"
        project_rows = database.execute(query, params).fetchall()
        grouped_projects = {}
        for row in project_rows:
            project = grouped_projects.setdefault(row["id"], {
                "id": row["id"], "name": row["name"], "category": row["category"],
                "created_at": row["created_at"], "author": row["author"],
                "author_avatar": row["author_avatar"],
                "author_is_demo": row["author_is_demo"], "prompts": [],
            })
            if row["prompt_id"]:
                project["prompts"].append({
                    "id": row["prompt_id"], "title": row["title"],
                    "prompt_text": row["prompt_text"], "tool_slug": row["tool_slug"],
                    "category": row["prompt_category"], "is_owner_prompt": False,
                    "sort_order": row["sort_order"],
                })
        own_prompt_query = """SELECT f.id AS folder_id, pp.id, pp.title, pp.prompt_text,
                                     pp.tool_slug, f.category, pp.sort_order
                              FROM prompt_folders AS f
                              JOIN project_prompts AS pp ON pp.folder_id = f.id
                              WHERE f.is_public = 1"""
        own_prompt_params = []
        if selected_category:
            own_prompt_query += " AND f.category = ?"
            own_prompt_params.append(selected_category)
        own_prompt_query += " ORDER BY pp.updated_at DESC, pp.id DESC"
        for row in database.execute(own_prompt_query, own_prompt_params).fetchall():
            if row["folder_id"] in grouped_projects:
                grouped_projects[row["folder_id"]]["prompts"].append({
                    "id": row["id"], "title": row["title"],
                    "prompt_text": row["prompt_text"], "tool_slug": row["tool_slug"],
                    "category": row["category"], "is_owner_prompt": True,
                    "sort_order": row["sort_order"],
                })
        for project in grouped_projects.values():
            project["prompts"].sort(key=lambda item: (item["sort_order"], item["is_owner_prompt"]))
        return render_template(
            "public_projects.html", projects=list(grouped_projects.values()),
            prompt_categories=PROMPT_CATEGORIES, selected_category=selected_category,
            tools_by_slug=tools_by_slug,
        )

    @app.post("/feed/<int:post_id>/rate")
    def rate_feed_post(post_id):
        if g.user is None:
            flash("Sign in to rate community prompts.", "error")
            return redirect(url_for("login"))
        rating_value = request.form.get("rating", "")
        database = get_db()
        post = database.execute(
            "SELECT id, user_id FROM community_prompts WHERE id = ?", (post_id,)
        ).fetchone()
        if post is None:
            flash("That prompt could not be found.", "error")
        elif post["user_id"] == g.user["id"]:
            flash("You can’t rate your own prompt.", "error")
        elif rating_value not in {"1", "2", "3", "4", "5"}:
            flash("Choose a rating from 1 to 5 stars.", "error")
        else:
            database.execute(
                """INSERT INTO community_prompt_ratings (prompt_id, user_id, rating, is_demo)
                   VALUES (?, ?, ?, 0)
                   ON CONFLICT(prompt_id, user_id) DO UPDATE SET
                     rating = excluded.rating, created_at = CURRENT_TIMESTAMP""",
                (post_id, g.user["id"], int(rating_value)),
            )
            database.commit()
            flash("Your rating was saved.", "success")
        return redirect(url_for("feed") + f"#prompt-{post_id}")

    @app.post("/feed/<int:post_id>/save")
    def save_feed_post(post_id):
        if g.user is None:
            flash("Sign in to save prompts to your folders.", "error")
            return redirect(url_for("login"))
        folder_id = request.form.get("folder_id", "")
        database = get_db()
        if not folder_id.isdigit():
            flash("Choose a folder before saving this prompt.", "error")
        else:
            database.execute("BEGIN IMMEDIATE")
            folder = database.execute(
                "SELECT id FROM prompt_folders WHERE id = ? AND user_id = ?",
                (int(folder_id), g.user["id"]),
            ).fetchone()
            post = database.execute(
                "SELECT id FROM community_prompts WHERE id = ?", (post_id,)
            ).fetchone()
            if folder is None:
                database.rollback()
                flash("That folder could not be found.", "error")
            elif post is None:
                database.rollback()
                flash("That prompt could not be found.", "error")
            else:
                already_saved = database.execute(
                    "SELECT 1 FROM saved_community_prompts WHERE folder_id = ? AND prompt_id = ?",
                    (int(folder_id), post_id),
                ).fetchone()
                limit = project_prompt_limit(g.user)
                if not already_saved and project_prompt_count(database, int(folder_id)) >= limit:
                    database.rollback()
                    message = (
                        "Premium projects can contain up to 100 prompts."
                        if is_premium_user(g.user)
                        else "Basic projects can contain up to 10 prompts. Upgrade to Premium for up to 100."
                    )
                    flash(message, "error")
                    return redirect(url_for("saved_prompts", folder=int(folder_id)))
                if not already_saved:
                    sort_order = next_project_prompt_order(database, int(folder_id))
                    database.execute(
                        "INSERT OR IGNORE INTO saved_community_prompts (folder_id, prompt_id, sort_order) VALUES (?, ?, ?)",
                        (int(folder_id), post_id, sort_order),
                    )
                database.commit()
                flash("Prompt saved to your folder.", "success")
        return redirect(url_for("feed") + f"#prompt-{post_id}")

    @app.get("/saved-prompts")
    def saved_prompts():
        if g.user is None:
            flash("Sign in to save and organize prompts.", "error")
            return redirect(url_for("login"))
        database = get_db()
        folders = database.execute(
            """SELECT f.id, f.name, f.is_public, f.category,
                      COUNT(s.id) + (SELECT COUNT(*) FROM project_prompts AS pp WHERE pp.folder_id = f.id) AS prompt_count
               FROM prompt_folders AS f
               LEFT JOIN saved_community_prompts AS s ON s.folder_id = f.id
               WHERE f.user_id = ? GROUP BY f.id
               ORDER BY f.sort_order, f.name COLLATE NOCASE""",
            (g.user["id"],),
        ).fetchall()
        is_premium = is_premium_user(g.user)
        folder_limit = None if is_premium else 1
        selected_id = request.args.get("folder", "")
        selected_folder = None
        if selected_id.isdigit():
            selected_folder = database.execute(
                "SELECT id, name, is_public, category FROM prompt_folders WHERE id = ? AND user_id = ?",
                (int(selected_id), g.user["id"]),
            ).fetchone()
        query = """SELECT s.id AS saved_id, s.folder_id, s.saved_at,
                          s.sort_order,
                          f.name AS folder_name,
                          p.id AS prompt_id, p.title, p.prompt_text, p.tool_slug, p.category,
                          p.created_at, p.is_demo, u.username AS author, u.avatar_id AS author_avatar
                   FROM saved_community_prompts AS s
                   JOIN community_prompts AS p ON p.id = s.prompt_id
                   JOIN users AS u ON u.id = p.user_id
                   JOIN prompt_folders AS f ON f.id = s.folder_id
                   WHERE f.user_id = ?"""
        params = [g.user["id"]]
        if selected_folder:
            query += " AND f.id = ?"
            params.append(selected_folder["id"])
        query += " ORDER BY f.sort_order, f.name COLLATE NOCASE, s.saved_at DESC, s.id DESC"
        saved = database.execute(query, params).fetchall()
        custom_prompts = []
        editing_project_prompt = None
        if selected_folder:
            custom_prompts = database.execute(
                "SELECT * FROM project_prompts WHERE folder_id = ? ORDER BY sort_order, id",
                (selected_folder["id"],),
            ).fetchall()
            edit_prompt_id = request.args.get("edit_project_prompt", "")
            if edit_prompt_id.isdigit():
                editing_project_prompt = database.execute(
                    "SELECT * FROM project_prompts WHERE id = ? AND folder_id = ?",
                    (int(edit_prompt_id), selected_folder["id"]),
                ).fetchone()
        project_items = []
        if selected_folder:
            project_items = [
                {**dict(row), "item_kind": "feed", "item_id": row["prompt_id"]}
                for row in saved
            ]
            project_items.extend(
                {
                    **dict(row), "prompt_id": row["id"],
                    "item_kind": "owner", "item_id": row["id"],
                    "category": selected_folder["category"],
                }
                for row in custom_prompts
            )
            project_items.sort(key=lambda item: (item["sort_order"], item["item_kind"], item["item_id"]))
        return render_template(
            "saved_prompts.html", folders=folders, saved=saved,
            selected_folder=selected_folder, tools_by_slug=tools_by_slug,
            custom_prompts=custom_prompts, editing_project_prompt=editing_project_prompt,
            project_items=project_items,
            selected_project_prompt_count=len(project_items),
            project_prompt_limit=project_prompt_limit(g.user),
            folder_limit=folder_limit, is_premium=is_premium,
            prompt_categories=PROMPT_CATEGORIES,
        )

    @app.post("/saved-prompts/folders")
    def create_prompt_folder():
        if g.user is None:
            return redirect(url_for("login"))
        name = request.form.get("name", "").strip()
        if not 1 <= len(name) <= 50:
            flash("Folder names must be between 1 and 50 characters.", "error")
        else:
            is_premium = (
                (g.user["subscription_plan"] or "").casefold() == "premium"
                and (g.user["subscription_status"] or "").casefold() in {"active", "trialing"}
            )
            folder_limit = None if is_premium else 1
            database = get_db()
            try:
                database.execute("BEGIN IMMEDIATE")
                folder_count = database.execute(
                    "SELECT COUNT(*) FROM prompt_folders WHERE user_id = ?",
                    (g.user["id"],),
                ).fetchone()[0]
                if folder_limit is not None and folder_count >= folder_limit:
                    database.rollback()
                    flash(
                        f"Basic accounts can have up to {folder_limit} project folder. Upgrade to Premium for unlimited projects.",
                        "error",
                    )
                    return redirect(url_for("saved_prompts"))
                next_order = database.execute(
                    "SELECT COALESCE(MAX(sort_order), -1) + 1 FROM prompt_folders WHERE user_id = ?",
                    (g.user["id"],),
                ).fetchone()[0]
                database.execute(
                    "INSERT INTO prompt_folders (user_id, name, is_public, category, sort_order) VALUES (?, ?, ?, ?, ?)",
                    (g.user["id"], name, 1 if request.form.get("is_public") == "1" else 0,
                     request.form.get("category", "Other") if request.form.get("category", "Other") in PROMPT_CATEGORIES else "Other",
                     next_order),
                )
                database.commit()
                flash("Prompt folder created.", "success")
            except sqlite3.IntegrityError:
                database.rollback()
                flash("You already have a folder with that name.", "error")
        return redirect(url_for("saved_prompts"))

    @app.post("/saved-prompts/folders/<int:folder_id>/prompts")
    def save_project_prompt(folder_id):
        if g.user is None:
            return redirect(url_for("login"))
        database = get_db()
        owned_folder = database.execute(
            "SELECT id FROM prompt_folders WHERE id = ? AND user_id = ?",
            (folder_id, g.user["id"]),
        ).fetchone()
        if owned_folder is None:
            flash("That project could not be found.", "error")
            return redirect(url_for("saved_prompts"))
        title = request.form.get("title", "").strip()
        prompt_text = request.form.get("prompt_text", "").strip()
        selected_tool = request.form.get("tool_slug", "").strip()
        prompt_id = request.form.get("project_prompt_id", "").strip()
        if not 1 <= len(title) <= 80:
            flash("Prompt titles must be between 1 and 80 characters.", "error")
        elif not 1 <= len(prompt_text) <= 1500:
            flash("Prompts must be between 1 and 1,500 characters.", "error")
        elif selected_tool and selected_tool not in tools_by_slug:
            flash("Choose an AI tool from the list or select no tool.", "error")
        elif prompt_id and not prompt_id.isdigit():
            flash("That project prompt could not be found.", "error")
        elif prompt_id:
            updated = database.execute(
                """UPDATE project_prompts SET title = ?, prompt_text = ?, tool_slug = ?,
                          updated_at = CURRENT_TIMESTAMP
                   WHERE id = ? AND folder_id = ?""",
                (title, prompt_text, selected_tool or None, int(prompt_id), folder_id),
            ).rowcount
            database.commit()
            flash("Your project prompt was updated." if updated else "That project prompt could not be found.", "success" if updated else "error")
        else:
            limit = project_prompt_limit(g.user)
            database.execute("BEGIN IMMEDIATE")
            owned_folder = database.execute(
                "SELECT id FROM prompt_folders WHERE id = ? AND user_id = ?",
                (folder_id, g.user["id"]),
            ).fetchone()
            if owned_folder is None:
                database.rollback()
                flash("That project could not be found.", "error")
                return redirect(url_for("saved_prompts"))
            if project_prompt_count(database, folder_id) >= limit:
                database.rollback()
                message = (
                    "Premium projects can contain up to 100 prompts."
                    if is_premium_user(g.user)
                    else "Basic projects can contain up to 10 prompts. Upgrade to Premium for up to 100."
                )
                flash(message, "error")
                return redirect(url_for("saved_prompts", folder=folder_id))
            sort_order = next_project_prompt_order(database, folder_id)
            database.execute(
                "INSERT INTO project_prompts (folder_id, title, prompt_text, tool_slug, sort_order) VALUES (?, ?, ?, ?, ?)",
                (folder_id, title, prompt_text, selected_tool or None, sort_order),
            )
            database.commit()
            flash("Your prompt was added to the project.", "success")
        return redirect(url_for("saved_prompts", folder=folder_id))

    @app.post("/saved-prompts/folders/<int:folder_id>/prompts/<int:prompt_id>/delete")
    def delete_project_prompt(folder_id, prompt_id):
        if g.user is None:
            return redirect(url_for("login"))
        deleted = get_db().execute(
            """DELETE FROM project_prompts WHERE id = ? AND folder_id = ?
               AND EXISTS (SELECT 1 FROM prompt_folders WHERE id = ? AND user_id = ?)""",
            (prompt_id, folder_id, folder_id, g.user["id"]),
        ).rowcount
        get_db().commit()
        flash("Project prompt deleted." if deleted else "That project prompt could not be found.", "success" if deleted else "error")
        return redirect(url_for("saved_prompts", folder=folder_id))

    @app.post("/saved-prompts/folders/<int:folder_id>/items/<item_kind>/<int:item_id>/move")
    def move_project_prompt(folder_id, item_kind, item_id):
        if g.user is None:
            return redirect(url_for("login"))
        if item_kind not in {"feed", "owner"}:
            flash("That project step could not be reordered.", "error")
            return redirect(url_for("saved_prompts", folder=folder_id))
        database = get_db()
        owned = database.execute(
            "SELECT id FROM prompt_folders WHERE id = ? AND user_id = ?",
            (folder_id, g.user["id"]),
        ).fetchone()
        if owned is None:
            flash("That project could not be found.", "error")
            return redirect(url_for("saved_prompts"))
        database.execute("BEGIN IMMEDIATE")
        ordered = database.execute(
            """SELECT 'feed' AS item_kind, prompt_id AS item_id, sort_order
               FROM saved_community_prompts WHERE folder_id = ?
               UNION ALL
               SELECT 'owner' AS item_kind, id AS item_id, sort_order
               FROM project_prompts WHERE folder_id = ?
               ORDER BY sort_order, item_kind, item_id""",
            (folder_id, folder_id),
        ).fetchall()
        keys = [(row["item_kind"], row["item_id"]) for row in ordered]
        current = (item_kind, item_id)
        if current not in keys:
            database.rollback()
            flash("That project step could not be found.", "error")
            return redirect(url_for("saved_prompts", folder=folder_id))
        direction = request.form.get("direction")
        offset = -1 if direction == "up" else 1 if direction == "down" else 0
        index = keys.index(current)
        neighbor = index + offset
        if offset and 0 <= neighbor < len(keys):
            keys[index], keys[neighbor] = keys[neighbor], keys[index]
            for order, (kind, key) in enumerate(keys):
                table, id_column = (
                    ("saved_community_prompts", "prompt_id")
                    if kind == "feed" else ("project_prompts", "id")
                )
                database.execute(
                    f"UPDATE {table} SET sort_order = ? WHERE folder_id = ? AND {id_column} = ?",
                    (order, folder_id, key),
                )
            database.commit()
            flash("Project step order updated.", "success")
        else:
            database.rollback()
        return redirect(url_for("saved_prompts", folder=folder_id))

    @app.post("/saved-prompts/folders/<int:folder_id>/delete")
    def delete_prompt_folder(folder_id):
        if g.user is None:
            return redirect(url_for("login"))
        deleted = get_db().execute(
            "DELETE FROM prompt_folders WHERE id = ? AND user_id = ?",
            (folder_id, g.user["id"]),
        ).rowcount
        get_db().commit()
        flash("Folder and its saved prompts deleted." if deleted else "That folder could not be found.", "success" if deleted else "error")
        return redirect(url_for("saved_prompts"))

    @app.post("/saved-prompts/folders/<int:folder_id>/visibility")
    def set_prompt_folder_visibility(folder_id):
        if g.user is None:
            return redirect(url_for("login"))
        name = request.form.get("name", "").strip()
        is_public = 1 if request.form.get("is_public") == "1" else 0
        category = request.form.get("category", "Other")
        database = get_db()
        if not 1 <= len(name) <= 50:
            flash("Project names must be between 1 and 50 characters.", "error")
        elif category not in PROMPT_CATEGORIES:
            flash("Choose a project category from the list.", "error")
        else:
            try:
                updated = database.execute(
                    "UPDATE prompt_folders SET name = ?, is_public = ?, category = ? WHERE id = ? AND user_id = ?",
                    (name, is_public, category, folder_id, g.user["id"]),
                ).rowcount
                database.commit()
                flash("Project saved and published." if is_public else "Project saved and kept private.", "success" if updated else "error")
            except sqlite3.IntegrityError:
                database.rollback()
                flash("You already have a project with that name.", "error")
        return redirect(url_for("saved_prompts"))

    @app.post("/saved-prompts/folders/<int:folder_id>/move")
    def move_prompt_folder(folder_id):
        if g.user is None:
            return redirect(url_for("login"))
        direction = request.form.get("direction")
        database = get_db()
        database.execute("BEGIN IMMEDIATE")
        ordered = database.execute(
            "SELECT id FROM prompt_folders WHERE user_id = ? ORDER BY sort_order, name COLLATE NOCASE, id",
            (g.user["id"],),
        ).fetchall()
        ids = [row["id"] for row in ordered]
        if direction not in {"up", "down"} or folder_id not in ids:
            database.rollback()
            flash("That project could not be reordered.", "error")
        else:
            current = ids.index(folder_id)
            neighbor = current - 1 if direction == "up" else current + 1
            if 0 <= neighbor < len(ids):
                ids[current], ids[neighbor] = ids[neighbor], ids[current]
                for order, item_id in enumerate(ids):
                    database.execute(
                        "UPDATE prompt_folders SET sort_order = ? WHERE id = ? AND user_id = ?",
                        (order, item_id, g.user["id"]),
                    )
                database.commit()
                flash("Project order updated.", "success")
            else:
                database.rollback()
        return redirect(url_for("saved_prompts", folder=folder_id))

    @app.post("/saved-prompts/folders/<int:folder_id>/remove/<int:post_id>")
    def remove_saved_feed_post(folder_id, post_id):
        if g.user is None:
            return redirect(url_for("login"))
        database = get_db()
        database.execute(
            """DELETE FROM saved_community_prompts
               WHERE folder_id = ? AND prompt_id = ?
                 AND EXISTS (SELECT 1 FROM prompt_folders WHERE id = ? AND user_id = ?)""",
            (folder_id, post_id, folder_id, g.user["id"]),
        )
        database.commit()
        return redirect(url_for("saved_prompts", folder=folder_id))

    @app.post("/feed/<int:post_id>/delete")
    def delete_feed_post(post_id):
        if g.user is None:
            return redirect(url_for("login"))
        database = get_db()
        deleted = database.execute(
            "DELETE FROM community_prompts WHERE id = ? AND user_id = ?",
            (post_id, g.user["id"]),
        ).rowcount
        database.commit()
        flash("Your prompt was removed." if deleted else "That prompt could not be found.", "success" if deleted else "error")
        return redirect(url_for("feed"))

    @app.post("/admin/community-prompts/<int:post_id>/delete")
    @admin_required
    def admin_delete_feed_post(post_id):
        database = get_db()
        deleted = database.execute(
            "DELETE FROM community_prompts WHERE id = ?", (post_id,)
        ).rowcount
        database.commit()
        flash("Community prompt removed." if deleted else "That prompt could not be found.", "success" if deleted else "error")
        return redirect(url_for("admin_dashboard"))
