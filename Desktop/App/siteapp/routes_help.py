"""Signed-in help chat, with conversations visible in the admin dashboard."""

import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from flask import flash, g, redirect, render_template, request, url_for

from .db import get_db


def _assistant_reply(app, conversation_id):
    api_key = app.config.get("OPENAI_API_KEY")
    if not api_key:
        return "Thanks for reaching out. AI chat is not configured yet, but your message was saved for the site administrator to review."

    rows = get_db().execute(
        "SELECT sender, body FROM help_messages WHERE conversation_id = ? ORDER BY id DESC LIMIT 12",
        (conversation_id,),
    ).fetchall()
    history = [
        {"role": row["sender"], "content": row["body"][-1500:]}
        for row in reversed(rows)
    ]
    payload = {
        "model": app.config.get("OPENAI_MODEL", "gpt-6.2-astra"),
        "store": False,
        "instructions": (
            "You are the helpful support assistant for PromptedAI. Help people use the AI tool directory, "
            "accounts, comments, tool suggestions, and subscriptions. Be clear and concise. "
            "Do not ask for passwords, payment card numbers, or secret keys. Do not claim you changed an account "
            "or contacted a person. Tell users that their chat is shared with the site administrator for support."
        ),
        "input": history,
        "max_output_tokens": 450,
    }
    outbound = Request(
        "https://api.openai.com/v1/responses",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": "Bearer " + api_key,
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urlopen(outbound, timeout=35) as response:
            result = json.loads(response.read(1_000_000).decode("utf-8"))
        text_parts = [
            part.get("text", "")
            for item in result.get("output", [])
            if item.get("type") == "message"
            for part in item.get("content", [])
            if part.get("type") == "output_text"
        ]
        answer = "\n".join(part for part in text_parts if part).strip()
        return answer[:4000] or "I couldn't form a reply just now. Your message is saved for the administrator."
    except (HTTPError, URLError, TimeoutError, json.JSONDecodeError, UnicodeDecodeError):
        app.logger.warning("Help chat AI request failed for conversation %s", conversation_id)
        return "I’m having trouble replying right now. Your message was saved for the site administrator to review."


def register_help_routes(app):
    @app.route("/help", methods=["GET", "POST"])
    def help_chat():
        if g.user is None:
            flash("Sign in to contact support.", "error")
            return redirect(url_for("login"))

        database = get_db()
        conversation = database.execute(
            "SELECT id FROM help_conversations WHERE user_id = ?", (g.user["id"],)
        ).fetchone()
        if request.method == "POST":
            body = request.form.get("body", "").strip()
            if not body or len(body) > 4000:
                flash("Messages must be between 1 and 4,000 characters.", "error")
                return redirect(url_for("help_chat"))
            if conversation and database.execute(
                """SELECT COUNT(*) FROM help_messages
                   WHERE conversation_id = ? AND sender = 'user'
                     AND created_at >= datetime('now', '-15 minutes')""",
                (conversation["id"],),
            ).fetchone()[0] >= 15:
                flash("You’ve sent several messages recently. Please wait a little before sending another.", "error")
                return redirect(url_for("help_chat"))
            database.execute(
                "INSERT OR IGNORE INTO help_conversations (user_id) VALUES (?)", (g.user["id"],)
            )
            conversation = database.execute(
                "SELECT id FROM help_conversations WHERE user_id = ?", (g.user["id"],)
            ).fetchone()
            database.execute(
                "INSERT INTO help_messages (conversation_id, sender, body) VALUES (?, 'user', ?)",
                (conversation["id"], body),
            )
            database.execute(
                "UPDATE help_conversations SET updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (conversation["id"],),
            )
            database.commit()

            answer = _assistant_reply(app, conversation["id"])
            database.execute(
                "INSERT INTO help_messages (conversation_id, sender, body) VALUES (?, 'assistant', ?)",
                (conversation["id"], answer),
            )
            database.execute(
                "UPDATE help_conversations SET updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (conversation["id"],),
            )
            database.commit()
            return redirect(url_for("help_chat"))

        messages = []
        if conversation:
            messages = database.execute(
                "SELECT sender, body, created_at FROM help_messages "
                "WHERE conversation_id = ? ORDER BY id",
                (conversation["id"],),
            ).fetchall()
        return render_template("help_chat.html", messages=messages)
