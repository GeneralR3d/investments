# Personal Investment Portfolio Tracker

A Streamlit web app that aggregates holdings from Tiger Brokers, MooMoo (Futu), CDP (SGX), bank accounts, and crypto into a single SGD-denominated net worth dashboard.

## Features

- **Overview** — net worth chart, CAGR, growth projections, and monthly contribution calculator
- **Equities** — live positions from Tiger Brokers, MooMoo, and CDP
- **Cash** — bank accounts and MooMoo Money Market Fund
- **Crypto** — manually-priced crypto holdings
- **History** — daily snapshots with breakdown by broker

---

## Prerequisites

| Tool | Version | Notes |
|------|---------|-------|
| Python | 3.10+ | |
| [uv](https://docs.astral.sh/uv/) | any | dependency + venv manager |
| [Futu OpenD](https://openapi.futunn.com/futu-api-doc/en/intro/intro.html) | latest | required for MooMoo data |
| Tiger Brokers account | — | requires API access enabled |
| Google Cloud project | — | for OAuth login |

---

## Installation

### 1. Clone and install dependencies

```bash
git clone <repo-url>
cd investments
uv sync
```

`uv sync` reads `pyproject.toml` and installs all dependencies into `.venv` automatically. No need to manually activate the venv — `uv run` handles it.

---

### 2. Set up the Tiger Brokers properties file

Tiger Brokers authentication uses a private key + account config stored in a `.properties` file at the **project root**.

The file must be named exactly: `tiger_openapi_config.properties`

```properties
# tiger_openapi_config.properties
private_key_pk1=<your_pkcs1_private_key>
private_key_pk8=<your_pkcs8_private_key>
tiger_id=<your_tiger_developer_id>
account=<your_tiger_account_number>
license=TBSG
env=PROD
```

**How to get these values:**

1. Log in to the [Tiger Brokers Developer Platform](https://developer.tigertrade.com)
2. Navigate to **Developer** > **API** and create an application
3. Generate your RSA key pair — the platform gives you both PKCS#1 and PKCS#8 formats
4. Copy your **Tiger ID** (numeric developer ID) and **Account Number** from the platform
5. Set `license=TBSG` for Singapore accounts; use `TBUS` for US accounts
6. Set `env=PROD` for live trading; use `PAPER` for paper trading

> The private key values are long single-line strings — paste them as-is without line breaks.

Also update the hardcoded `ACCOUNT` constant in `tiger_client.py:9` to match your account number:
```python
ACCOUNT = "your_account_number_here"
```

---

### 3. Set up Futu OpenD (for MooMoo)

MooMoo data is fetched via Futu's local OpenD gateway process. The app connects to it at `127.0.0.1:11111`.

1. Download **Futu OpenD** from the [Futu OpenAPI page](https://openapi.futunn.com/futu-api-doc/en/intro/intro.html)
2. Install and launch OpenD
3. Log in with your MooMoo credentials inside OpenD
4. Leave OpenD running in the background whenever you use the app

> MooMoo snapshot capture and live holdings refresh will fail with a connection error if OpenD is not running.

---

### 4. Set up Google OAuth

The app is protected by Google login. Only the email address you configure in `secrets.toml` will be allowed in.

1. Go to [Google Cloud Console](https://console.cloud.google.com)
2. Create a new project (or use an existing one)
3. Navigate to **APIs & Services** > **Credentials**
4. Click **Create Credentials** > **OAuth 2.0 Client IDs**
5. Set application type to **Web application**
6. Add `http://localhost:8501/oauth2callback` to **Authorised redirect URIs**
7. Copy the **Client ID** and **Client Secret**

---

### 5. Configure secrets

Copy the example secrets file and fill in your values:

```bash
cp .streamlit/secrets.toml.example .streamlit/secrets.toml
```

Then edit `.streamlit/secrets.toml`:

```toml
[auth]
redirect_uri = "http://localhost:8501/oauth2callback"
cookie_secret = ""        # generate: python -c 'import secrets; print(secrets.token_hex(32))'
client_id = ""            # from Google Cloud Console
client_secret = ""        # from Google Cloud Console
server_metadata_url = "https://accounts.google.com/.well-known/openid-configuration"
allowed_email = ""        # your Gmail address; leave empty to allow any Google account
```

Generate a secure `cookie_secret`:
```bash
python -c 'import secrets; print(secrets.token_hex(32))'
```

> Never commit `secrets.toml` to version control. It is already in `.gitignore`.

---

### 6. Initialize the database

The SQLite database (`portfolio.db`) is created and migrated **automatically** when the app first starts. There is nothing to run manually. `database.py:init_db()` runs `CREATE TABLE IF NOT EXISTS` for every table on each startup, so it is safe to run multiple times.

Tables created:
- `snapshots` — one row per broker per capture
- `positions` — individual holdings per snapshot
- `bank_accounts` — current bank balances (replaced on each save)
- `bank_account_snapshots` — daily bank totals (upserted)
- `cdp_holdings` — SGX CDP positions
- `crypto_holdings` — crypto with manual SGD prices

If you are restoring from a backup, just place `portfolio.db` in the project root before starting.

---

## Running the app

```bash
make
```

This runs `uv run streamlit run app.py`. The app opens at `http://localhost:8501`.

Other commands:
```bash
make clean    # remove __pycache__ and .pytest_cache
```

---

## First-time usage

1. Start Futu OpenD and log in
2. Run `make` and open `http://localhost:8501`
3. Sign in with your Google account
4. Go to the **Cash** tab and add your bank accounts
5. Go to the **Equities** tab — your CDP holdings can be added there
6. Go to the **Crypto** tab and add any crypto holdings with manual SGD prices
7. Click **Capture Snapshot** in the left sidebar to record today's data from all brokers
8. Repeat the snapshot capture daily (or as needed) to build up history for CAGR calculations

> CAGR is only computed once you have at least 30 days of snapshot history.

---

## Project structure

```
investments/
├── app.py                          # Streamlit UI
├── analytics.py                    # CAGR, projections, contribution math
├── database.py                     # SQLite schema + queries
├── tiger_client.py                 # Tiger Brokers API client
├── moomoo_client.py                # MooMoo (Futu) API client
├── tiger_openapi_config.properties # Tiger credentials (NOT committed)
├── portfolio.db                    # SQLite database (auto-created)
├── pyproject.toml                  # Dependencies (managed with uv)
├── Makefile                        # make / make clean
└── .streamlit/
    ├── secrets.toml                # Auth secrets (NOT committed)
    └── secrets.toml.example        # Template — copy and fill in
```

---

## Currency notes

- All broker amounts are stored in their **native currency** (USD, SGD, HKD)
- **SGD is the display and aggregation currency** throughout the UI
- USDSGD rate comes from Tiger Brokers at snapshot time and is reused for all conversions in the UI (`get_last_usdsgd_rate()`)
- MooMoo MMF (`fund_assets`) is reported in HKD internally but displayed in USD equivalent and classified as **cash** (not equities)
- MooMoo FX rates come from `open.er-api.com` with hardcoded fallbacks (USDSGD=1.35, HKDSGD=0.173)

---

## Troubleshooting

**"No real NORMAL accounts found via MooMoo OpenAPI"**
Futu OpenD is not running or not logged in. Start OpenD, log in, and try again.

**Tiger snapshot fails with authentication error**
Check that `tiger_openapi_config.properties` exists in the project root and that the `tiger_id`, `account`, and private keys are correct.

**App shows blank / no data after first login**
You need to capture at least one snapshot. Click **Capture Snapshot** in the sidebar.

**Google login redirect fails**
Ensure `redirect_uri` in `secrets.toml` exactly matches the URI you registered in Google Cloud Console (including `http://` vs `https://` and the port number).

**CAGR shows as N/A**
CAGR requires at least 30 days of snapshot history. Keep capturing daily.
