"""Stripe Checkout, customer portal, and signed subscription webhooks."""

import stripe
from flask import abort, flash, g, redirect, render_template, request, url_for

from .db import get_db


def register_billing_routes(app):
    def stripe_client():
        secret = app.config.get("STRIPE_SECRET_KEY")
        if not secret:
            return None
        stripe.api_key = secret
        return stripe

    def base_url():
        value = (app.config.get("PUBLIC_BASE_URL") or "").rstrip("/")
        if not value.startswith(("https://", "http://127.0.0.1", "http://localhost")):
            raise ValueError("PUBLIC_BASE_URL must be an HTTPS URL (HTTP is allowed for localhost).")
        return value

    @app.post("/subscription/checkout")
    def stripe_checkout():
        if g.user is None:
            return redirect(url_for("login"))
        if not g.user["email_verified"]:
            flash("Verify your email address before starting a Premium subscription.", "error")
            return redirect(url_for("settings"))
        if (g.user["subscription_plan"] or "").casefold() == "premium" and (
            g.user["subscription_status"] or "").casefold() in {"active", "trialing"}:
            return redirect(url_for("subscription"))

        client = stripe_client()
        price_id = app.config.get("STRIPE_PREMIUM_PRICE_ID")
        if client is None or not price_id:
            flash("Premium checkout is not configured yet. Add the Stripe secret key and monthly Premium price ID to the app configuration.", "error")
            return redirect(url_for("subscription"))
        try:
            origin = base_url()
            configured_price = client.Price.retrieve(price_id)
            recurring = configured_price.get("recurring") or {}
            if not (
                configured_price.get("active")
                and configured_price.get("currency") == "usd"
                and configured_price.get("unit_amount") == 500
                and recurring.get("interval") == "month"
                and recurring.get("interval_count", 1) == 1
            ):
                flash("The configured Stripe price must be an active $5 USD monthly price.", "error")
                return redirect(url_for("subscription"))
            user = get_db().execute(
                "SELECT id, stripe_customer_id FROM users WHERE id = ?", (g.user["id"],)
            ).fetchone()
            params = {
                "mode": "subscription",
                "line_items": [{"price": price_id, "quantity": 1}],
                "success_url": origin + url_for("subscription") + "?checkout=success&session_id={CHECKOUT_SESSION_ID}",
                "cancel_url": origin + url_for("subscription") + "?checkout=cancelled",
                "client_reference_id": str(user["id"]),
                "metadata": {"user_id": str(user["id"])},
                "subscription_data": {"metadata": {"user_id": str(user["id"])}},
            }
            if user["stripe_customer_id"]:
                params["customer"] = user["stripe_customer_id"]
            elif g.user["email"]:
                params["customer_email"] = g.user["email"]
            checkout = client.checkout.Session.create(**params)
            return render_template("checkout_redirect.html", checkout_url=checkout.url)
        except (stripe.StripeError, ValueError) as exc:
            app.logger.warning("Stripe checkout could not be created: %s", exc)
            flash("Checkout could not be started. Check the Stripe configuration and try again.", "error")
            return redirect(url_for("subscription"))

    @app.post("/subscription/portal")
    def stripe_portal():
        if g.user is None:
            return redirect(url_for("login"))
        user = get_db().execute(
            "SELECT stripe_customer_id FROM users WHERE id = ?", (g.user["id"],)
        ).fetchone()
        client = stripe_client()
        if client is None or not user["stripe_customer_id"]:
            flash("No Stripe billing profile is connected to this account yet.", "error")
            return redirect(url_for("subscription"))
        try:
            portal = client.billing_portal.Session.create(
                customer=user["stripe_customer_id"],
                return_url=base_url() + url_for("subscription"),
            )
            return redirect(portal.url, code=303)
        except (stripe.StripeError, ValueError) as exc:
            app.logger.warning("Stripe billing portal could not be created: %s", exc)
            flash("Billing management could not be opened. Check the Stripe configuration and try again.", "error")
            return redirect(url_for("subscription"))

    @app.post("/subscription/refresh")
    def stripe_refresh_subscription():
        if g.user is None:
            return redirect(url_for("login"))
        client = stripe_client()
        email = (g.user["email"] or "").strip()
        if client is None or not email:
            flash("Stripe status can’t be refreshed until billing and your account email are configured.", "error")
            return redirect(url_for("subscription"))
        try:
            customers = client.Customer.list(email=email, limit=100)
            for customer in customers.auto_paging_iter():
                subscriptions = client.Subscription.list(
                    customer=customer.get("id"), status="all", limit=100
                )
                for subscription in subscriptions.auto_paging_iter():
                    metadata = subscription.get("metadata") or {}
                    if (
                        metadata.get("user_id") == str(g.user["id"])
                        and subscription.get("status") in {"active", "trialing"}
                    ):
                        customer_id = subscription.get("customer") or customer.get("id")
                        if isinstance(customer_id, dict):
                            customer_id = customer_id.get("id")
                        database = get_db()
                        database.execute("BEGIN IMMEDIATE")
                        database.execute(
                            "UPDATE users SET stripe_customer_id = ?, stripe_subscription_id = ?, "
                            "subscription_plan = 'premium', subscription_status = ? WHERE id = ?",
                            (customer_id, subscription.get("id"), subscription.get("status"), g.user["id"]),
                        )
                        database.commit()
                        flash("Stripe confirmed your subscription. Premium is active.", "success")
                        return redirect(url_for("subscription"))
        except stripe.StripeError as exc:
            app.logger.warning("Could not refresh Stripe subscription status: %s", exc)
            flash("Stripe status couldn’t be refreshed. Check the Flask log for the Stripe error.", "error")
            return redirect(url_for("subscription"))
        flash("No active subscription for this account was found in the current Stripe mode. No new charge was made.", "error")
        return redirect(url_for("subscription"))

    @app.post("/subscription/cancel")
    def stripe_cancel_membership():
        if g.user is None:
            return redirect(url_for("login"))
        if not (
            (g.user["subscription_plan"] or "").casefold() == "premium"
            and (g.user["subscription_status"] or "").casefold() in {"active", "trialing"}
        ):
            flash("There is no active Premium membership to cancel.", "error")
            return redirect(url_for("subscription"))
        user = get_db().execute(
            "SELECT stripe_customer_id, stripe_subscription_id FROM users WHERE id = ?",
            (g.user["id"],),
        ).fetchone()
        client = stripe_client()
        if client is None or not user["stripe_customer_id"] or not user["stripe_subscription_id"]:
            flash("This account has no Stripe subscription connected to cancel.", "error")
            return redirect(url_for("subscription"))
        try:
            portal = client.billing_portal.Session.create(
                customer=user["stripe_customer_id"],
                return_url=base_url() + url_for("subscription"),
                flow_data={
                    "type": "subscription_cancel",
                    "subscription_cancel": {"subscription": user["stripe_subscription_id"]},
                },
            )
            return redirect(portal.url, code=303)
        except (stripe.StripeError, ValueError) as exc:
            app.logger.warning("Stripe cancellation portal could not be opened: %s", exc)
            flash("Cancellation could not be opened. Check that subscription cancellation is enabled in Stripe’s customer portal settings, then try again.", "error")
            return redirect(url_for("subscription"))

    @app.post("/stripe/webhook")
    def stripe_webhook():
        secret = app.config.get("STRIPE_WEBHOOK_SECRET")
        if not secret:
            abort(503)
        payload = request.get_data(cache=False)
        signature = request.headers.get("Stripe-Signature", "")
        try:
            event = stripe.Webhook.construct_event(payload, signature, secret)
        except (ValueError, stripe.SignatureVerificationError):
            abort(400)

        event_id = event["id"]
        data = event["data"]["object"]
        event_type = event["type"]
        if event_type not in {
            "checkout.session.completed",
            "customer.subscription.created",
            "customer.subscription.updated",
            "customer.subscription.deleted",
        }:
            return "", 200

        if event_type == "checkout.session.completed":
            subscription_id = data.get("subscription")
            if not subscription_id:
                return "", 200
            try:
                subscription = stripe_client().Subscription.retrieve(subscription_id)
            except stripe.StripeError:
                app.logger.exception("Could not retrieve subscription from checkout webhook")
                abort(503)
        else:
            subscription = data

        metadata = subscription.get("metadata") or data.get("metadata") or {}
        user_id = metadata.get("user_id")
        customer_id = subscription.get("customer") or data.get("customer")
        if isinstance(customer_id, dict):
            customer_id = customer_id.get("id")
        subscription_id = subscription.get("id") or data.get("subscription")
        database = get_db()
        if user_id and str(user_id).isdigit():
            user = database.execute("SELECT id FROM users WHERE id = ?", (int(user_id),)).fetchone()
        else:
            user = None
        if user is None and (subscription_id or customer_id):
            user = database.execute(
                "SELECT id FROM users WHERE stripe_subscription_id = ? OR stripe_customer_id = ?",
                (subscription_id, customer_id),
            ).fetchone()
        if user is None:
            app.logger.warning("Stripe event %s did not match an account", event_id)
            return "", 200

        status = subscription.get("status", "")
        active = event_type != "customer.subscription.deleted" and status in {"active", "trialing"}
        try:
            database.execute("BEGIN IMMEDIATE")
            inserted = database.execute(
                "INSERT OR IGNORE INTO stripe_webhook_events (event_id) VALUES (?)", (event_id,)
            ).rowcount
            if inserted:
                database.execute(
                    "UPDATE users SET stripe_customer_id = COALESCE(?, stripe_customer_id), "
                    "stripe_subscription_id = ?, subscription_plan = ?, subscription_status = ? WHERE id = ?",
                    (customer_id, None if event_type == "customer.subscription.deleted" else subscription_id,
                     "premium" if active else "free", status or "canceled", user["id"]),
                )
            database.commit()
        except Exception:
            database.rollback()
            raise
        return "", 200
