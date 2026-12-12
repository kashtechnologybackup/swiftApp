# PromptedAI

A mobile-friendly directory for discovering AI tools, with user accounts and a protected admin area. The directory supports search and category filters and links to each provider’s website. It does not call an AI model API or require an AI API key.

Each tool has a public comments page. Signed-in users can post comments; comments are stored in SQLite and shown to all visitors.

The public **Feed** at `/feed` lets signed-in users post funny prompts, optionally tagged to a directory tool. Feed posts are public; authors can remove their own posts and admins can remove any post from the dashboard.

Community prompts have categories, can be filtered by category, and can be rated from one to five stars by other signed-in users. The homepage highlights the highest-rated prompts. Signed-in users can create private prompt folders at `/saved-prompts` and save any community prompt into them from the Feed. Basic accounts can create one folder; active Premium accounts can create five.

Signed-in users can suggest AI tools through the **Suggest a tool** form. Free accounts get one suggestion; Premium subscribers can send unlimited suggestions. Requests and subscription state are stored alongside accounts in SQLite. Stripe Checkout handles the $5 USD/month subscription; signed Stripe webhooks activate or remove Premium access.

## Run locally

```sh
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

Visit <http://127.0.0.1:5001>. Set `PORT` to use another port, for example `PORT=5002 python app.py`.

## Code layout

- `app.py` starts the application.
- `siteapp/__init__.py` configures Flask and connects the pieces.
- `siteapp/db.py` manages the SQLite account database.
- `siteapp/security.py` contains CSRF, rate-limit, and admin-access helpers.
- `siteapp/mailer.py` sends verification and sign-in emails.
- `siteapp/routes_auth.py` handles registration, password login, and magic links.
- `siteapp/routes_site.py` handles the landing page, account, and settings.
- `siteapp/routes_admin.py` handles admin sign-in and user management.
- `siteapp/routes_tools.py` serves the AI directory API.
- `siteapp/routes_billing.py` handles Stripe Checkout, billing portal, and signed webhooks.
- `siteapp/tools_catalog.py` contains the curated AI tool listings.
- `templates/` and `static/` contain the HTML pages, styles, and directory behavior.

## Accounts and administration

Users can register, sign in, update account settings, and manage their subscription page. Passwords are stored as Werkzeug password hashes. Email verification and magic-link login require SMTP configuration. The admin dashboard can list and delete user accounts.

## Email verification and magic links

For low-volume testing with a personal Gmail account, enable Google 2-Step Verification, create an App Password, then copy `.env.example` to `.env` and use `smtp.gmail.com`, port `587`, your Gmail address for both `SMTP_USERNAME` and `SMTP_FROM`, and the App Password for `SMTP_PASSWORD`. Do not use your normal Google password. Google documents App Password setup [here](https://support.google.com/mail/answer/185833?hl=en). Personal Gmail has sending limits, so use an authenticated custom domain with a transactional provider for a public production app. For another SMTP provider, use its host, port, login, password, and verified sender address. For SMTP over STARTTLS, use port `587` and `SMTP_USE_SSL=0`; for implicit TLS, use port `465` and `SMTP_USE_SSL=1`. Set `PUBLIC_BASE_URL` to the exact address where the app is reachable; use your public HTTPS URL after deployment. The app reads `.env` when starting, and shell environment variables override values in that file. Restart Flask after editing it.

New accounts receive an email verification link and must verify within 24 hours or the account is deleted. Expired unverified accounts are cleaned up during site activity, at most once per minute per app worker. Once verified, users can request passwordless sign-in from **Email me a link** on the login page. Each link expires after 15 minutes and can be used once. Email addresses must be verified before magic-link sign-in or Premium checkout is available. A local URL such as `http://127.0.0.1:5001` only works when the user opens the link on the same computer running Flask.

For local development only, set `MAGIC_LINK_CONSOLE=1` while `PUBLIC_BASE_URL` uses `localhost` or `127.0.0.1` to print one-time links in the Flask console. This is disabled for non-local URLs and must stay off in production because console output contains login tokens.

For deployment, set a long, persistent random `SECRET_KEY`, set `PUBLIC_BASE_URL` to the public HTTPS origin, and keep `.env` private. HTTPS automatically enables secure session cookies; session cookies are HTTP-only and use `SameSite=Lax`.

## Google AdSense

The site includes the AdSense Auto ads script on the homepage, Feed, and tool discussion pages when `ADSENSE_CLIENT_ID` is set. Add and get approval for the deployed public website in AdSense, enable Auto ads, then put the account ID in `.env` as `ADSENSE_CLIENT_ID=ca-pub-1234567890123456`. The site exposes the matching `ads.txt` line at `/ads.txt`. AdSense code and Auto ads setup are described in [Google's guide](https://support.google.com/adsense/answer/9274019?hl=en-GB); ads won't appear on localhost or until AdSense marks the site ready. The AdSense pages use a nonce-based Content Security Policy so Google's ad scripts can load.

The account portal includes a public profile page with a bio and up to three featured AI prompts, plus recent public Feed posts. The Feed has a Projects tab where users can browse published prompt collections by prompt category. Project owners can add, edit, delete, and reorder their own prompts alongside saved Feed prompts, categorize projects, and publish them from Saved Prompts; existing folders stay private unless the owner opts in. Basic accounts can have one project with up to 10 prompts and post once per day; Premium includes unlimited projects and Feed posts, with up to 100 prompts per project. Email, password, and billing information are never shown on public profiles.

To configure admin access, generate a password hash in the activated virtual environment. The command prompts for the password without echoing it:

```sh
python -c 'from getpass import getpass; from werkzeug.security import generate_password_hash; print(generate_password_hash(getpass()))'
```

Set the generated hash and a secret key in the same terminal before starting Flask:

```sh
export ADMIN_PASSWORD_HASH='paste-the-generated-hash-here'
export SECRET_KEY='paste-a-random-secret-key-here'
python app.py
```

Open <http://127.0.0.1:5001/admin> and sign in using the original password. Admin sign-in has no failed-attempt limit; user sign-in and registration attempts are throttled.

The SQLite database remains at `instance/guestbook.sqlite3` to preserve existing accounts. On startup the app removes the old guestbook notes and movie favorites tables. SQLite is included with Python.

## Help chat

Signed-in users can open **Help** from the homepage or account page. Conversations are saved in the same SQLite database and shown in the admin dashboard. To enable AI replies, configure an OpenAI API key in the server environment with `OPENAI_API_KEY`; optionally set `OPENAI_MODEL` to a model available to your API account. Without the key, the user’s message is still saved for admin review and the chat explains that AI replies are not configured. Chat history is sent to OpenAI to generate configured AI replies, so tell users about this data flow. API usage may incur charges on the OpenAI account.

Signed-in users on any plan can use the private tool planner at `/planner`, with separate **Notes** and **Saved prompts** tabs. Notes and prompts are organized under the selected directory tool and stored per account; users can create, edit, and delete their own entries. In the Saved prompts tab, click a prompt card to copy its text, then open the selected tool and paste it.

For deployment, use private `ADMIN_PASSWORD_HASH` and `SECRET_KEY` values, enable `SESSION_COOKIE_SECURE=1` behind HTTPS, and use persistent storage for the `instance/` directory. Do not expose Flask's built-in development server directly to the internet.

## Stripe Premium billing

In Stripe, create a **Premium** product with a recurring price of **$5 USD monthly**. Use that recurring Price ID (it starts with `price_`) as `STRIPE_PREMIUM_PRICE_ID`. Keep Stripe in test mode until you are ready to accept real charges. Enable subscription cancellation in Stripe’s Customer Portal settings for the app’s **Cancel membership** button to open Stripe’s cancellation confirmation flow.

Set these environment variables before starting the app:

```sh
export STRIPE_SECRET_KEY='sk_test_...'
export STRIPE_PREMIUM_PRICE_ID='price_...'
export STRIPE_WEBHOOK_SECRET='whsec_...'
export PUBLIC_BASE_URL='https://your-domain.example'
```

In Stripe Workbench, add a webhook endpoint at `https://your-domain.example/stripe/webhook` and subscribe it to `checkout.session.completed`, `customer.subscription.created`, `customer.subscription.updated`, and `customer.subscription.deleted`. Copy its signing secret into `STRIPE_WEBHOOK_SECRET`. For local development, Stripe CLI can forward those events to `http://127.0.0.1:5001/stripe/webhook`. Configure the Stripe customer portal in Stripe Dashboard if subscribers should manage or cancel their plans. Never put secret keys in source code or commit them.
