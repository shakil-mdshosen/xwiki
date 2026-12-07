# xwiki

Cross-wiki activity of selected accounts, for Wikimedia functionaries.

xwiki follows Wikimedia's global [RecentChanges stream](https://stream.wikimedia.org/?doc), records every edit, page creation and log action by the accounts you track on any wiki, and shows them in one filterable feed behind Wikimedia sign-in.

- **Activity feed** grouped by day, with diff, history, log and contributions links, byte changes and relative times
- **Filters** by account, wiki, type, date range and text in titles or edit summaries
- **Stream health** indicator, so you can see at a glance whether events are being recorded
- **Three roles**: super admin, admin and viewer (see [Roles](#roles))
- **Admin pages** to manage tracked accounts (names are checked against global accounts) and who can sign in
- Light and dark themes, works on phones, and loads nothing from outside Toolforge

## How it works

| Part | What it does |
|---|---|
| `consumer.py` | Continuous job. Reads the RecentChanges stream, stores events by tracked accounts, saves its stream position every few seconds so it resumes after a restart, and writes a heartbeat. |
| `app.py` | Flask web app. Wikimedia OAuth 2.0 sign-in, access list with super admin, admin and viewer roles, the feed and admin pages. |
| `db.py` | MariaDB (ToolsDB) access. Creates the database and tables on start-up. |

## Deploy on Toolforge

The tool runs on the [Toolforge Build Service](https://wikitech.wikimedia.org/wiki/Help:Toolforge/Build_Service): Toolforge builds an image from this repository, and the `Procfile` defines the `web` and `consumer` processes. ToolsDB credentials are provided automatically, and the database `<credential user>__xwiki` is created on first start.

### 1. Register an OAuth 2.0 client

On Meta-Wiki, open [Special:OAuthConsumerRegistration/propose/oauth2](https://meta.wikimedia.org/wiki/Special:OAuthConsumerRegistration/propose/oauth2) and register a client with:

- **Callback URL:** `https://xwiki.toolforge.org/oauth/callback`
- **Applicable grants:** *User identity verification only*
- Leave *This consumer is for use only by …* unticked.

Keep the client ID and secret for the next step.

### 2. Set configuration

```bash
ssh login.toolforge.org
become xwiki
toolforge envvars create FLASK_SECRET_KEY "$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
toolforge envvars create OAUTH_CLIENT_ID        # paste the client ID when prompted
toolforge envvars create OAUTH_CLIENT_SECRET    # paste the secret when prompted
toolforge envvars create XWIKI_SUPERADMINS MdsShakil # comma-separated super admins
```

### 3. Build and start

If an older version is running, stop it first: `toolforge webservice stop` and `toolforge jobs delete xwiki-rc-consumer`.

```bash
toolforge build start https://github.com/shakil-mdshosen/xwiki
toolforge webservice buildservice start --mount=none
toolforge jobs run consumer --image tool-xwiki/tool-xwiki:latest --command consumer --continuous --mount=none
```

Open https://xwiki.toolforge.org, sign in, and add accounts under **Tracked users**. The status pill on the Activity page turns green once the consumer is writing heartbeats.

### Updating

```bash
toolforge build start https://github.com/shakil-mdshosen/xwiki
toolforge webservice restart
toolforge jobs restart consumer
```

### Checking on it

```bash
toolforge jobs logs consumer -f
toolforge webservice logs -f
curl https://xwiki.toolforge.org/healthz   # {"state": "live", ...}
```

## Roles

| | Viewer | Admin | Super admin |
|---|:-:|:-:|:-:|
| See the activity feed | ✓ | ✓ | ✓ |
| Add and remove tracked accounts | | ✓ | ✓ |
| Add and remove viewers | | ✓ | ✓ |
| Add, remove, promote and demote admins | | | ✓ |
| Ask for an account to be tracked, or for the admin role | ✓ | | |
| Review access and tracking requests | | ✓ | ✓ |
| Review admin-role requests | | | ✓ |

Anyone who signs in without access can send an access request with a reason. Reviewers find waiting requests under **Review requests** in the account menu, which shows a count when something is waiting. Username fields suggest matching Wikimedia global accounts as you type, with locked accounts marked.

Super admins come only from `XWIKI_SUPERADMINS`, so they can't be removed or demoted from the web. Nobody can change their own access.

## Configuration

| Variable | Required | Purpose |
|---|---|---|
| `FLASK_SECRET_KEY` | yes | Signs sessions. Must be fixed and shared by all web workers. |
| `OAUTH_CLIENT_ID`, `OAUTH_CLIENT_SECRET` | yes | Meta-Wiki OAuth 2.0 client. |
| `XWIKI_SUPERADMINS` | yes | Comma-separated super admins. They add everyone else from the **Access** page. |
| `OAUTH_REDIRECT_URI` | no | Overrides the callback URL if it differs from `https://<host>/oauth/callback`. |
| `TOOLSDB_DATABASE` | no | Defaults to `<TOOL_TOOLSDB_USER>__xwiki`. |
| `USER_AGENT` | no | Sent to Wikimedia APIs. |

## Local development

Needs a local MariaDB (10.5 or newer) with a user that can create the database.

```bash
pip install -r requirements.txt
export TOOLSDB_HOST=127.0.0.1 TOOL_TOOLSDB_USER=xwiki TOOL_TOOLSDB_PASSWORD=secret TOOLSDB_DATABASE=xwiki
export XWIKI_DEV=1 XWIKI_SUPERADMINS=YourName
python consumer.py   # in one terminal
python app.py        # in another
```

With `XWIKI_DEV=1`, sign in without OAuth at `http://127.0.0.1:8000/dev-login?user=YourName`. Never set it in production.

## Notes

- Events are recorded from the moment an account is tracked; there is no automatic backfill.
- Usernames are case-sensitive after the first letter, so the tracked-users form checks each name against global accounts on Meta-Wiki.
- `categorize` events (category membership changes) are skipped as noise.
