# taiwan-stock-flow

**English** | [繁體中文](README.zh-TW.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue.svg)

A daily tracker for Taiwan stock market positioning data. It collects who is buying and selling (institutional investors, margin traders, short sellers, futures traders, large shareholders) for the whole market and for your own watchlist, stores the history in SQLite, and produces two reports:

- an **Excel workbook** for people to read
- a **normalized JSON file** for an AI model to interpret, with explicit data-quality labels

All market data comes from official public sources (TWSE, TAIFEX, TDCC, MOPS, FRED). No paid data feed is needed.

> **Language note:** console messages, Excel headers, and the notes inside the JSON are in Traditional Chinese. JSON keys and database columns are in English.

## Contents

- [Features](#features)
- [Installation](#installation)
- [Usage](#usage)
- [Scheduling](#scheduling)
- [Backfilling history](#backfilling-history)
- [Output](#output)
- [Data sources](#data-sources)
- [Configuration](#configuration)
- [Extending](#extending)
- [Terminology](#terminology)
- [Disclaimer](#disclaimer)
- [License](#license)

## Features

**Data collection**

- Institutional net buying/selling, margin and short balances, securities-lending short sales, futures open interest, daily prices, P/E and P/B
- Monthly revenue, income statement, and balance sheet figures. Margins and EPS are given both for the single quarter and year to date
- Weekly shareholder distribution (share held by holders of more than 1,000 lots), the VIX index, and investor conference dates
- Market turnover in two versions: the TWSE total (`volume_yi`), and the figure the media usually quotes (`volume_yi_core`), which excludes odd-lot, after-hours fixed-price, and block trades

**Reliability**

- Safe to re-run: writes are upserts, so running the same day twice never creates duplicates
- One failing source does not stop the run. The reason is recorded in `data_quality.unavailable`
- Automatic catch-up: margin and securities-lending data are published after about 21:00 Taiwan time, so an evening run usually misses them. The next run looks back over the previous 10 trading days and fills any gap. After a longer outage it goes back to the last stored record, up to 60 trading days
- Trading calendar built from the official TWSE holiday schedule plus Taipei City typhoon closures

**Data quality comes first**

- Missing data is reported as missing. It is never replaced with zero or an estimate
- `data_quality.stale` lists how many *trading* days each late source is behind
- When margin or securities-lending data falls more than 5 trading days behind, its values are withheld and the source is listed under `unavailable`, so old numbers cannot pass for current ones
- `revision` marks each JSON file as `draft` (evening run) or `final` (re-run on a later day)

**Built-in signals**

- Consecutive days of proprietary-dealer net buying or selling
- Consecutive months of year-over-year revenue growth or decline
- Consecutive weeks of rising or falling large-holder share
- P/E percentile within the history you have collected
- Stop-decline check: today's close and intraday low are both above the previous trading day's

The revenue and large-holder streaks return `null` with a reason until 6 periods of history exist. The P/E percentile carries a warning note until it has 60 daily samples.

## Installation

Requires **Python 3.10 or later**.

```bash
git clone https://github.com/ohpargsohp/taiwan-stock-flow.git
cd taiwan-stock-flow

python -m venv venv
venv\Scripts\activate        # Windows
source venv/bin/activate     # macOS / Linux

pip install -r requirements.txt
```

### Create your watchlist (required)

`main.py` will not start without this file. It is git-ignored, so your list stays private.

```bash
copy watchlist.example.py watchlist.py  # Windows
cp watchlist.example.py watchlist.py    # macOS / Linux
```

Then list the stocks you want to follow as `{ticker: name}`:

```python
WATCHLIST = {
    "2330": "台積電",
    "0050": "元大台灣50",
}
```

Only stocks listed on the TWSE main board are fully supported. Financial statements cover general industries only, not banks, insurers, or securities firms. ETFs have no revenue, earnings, or investor conferences, so those fields stay empty.

### Set up email and VIX (optional)

Create a `.env` file in the project root. It is also git-ignored.

```env
SENDER_EMAIL=you@gmail.com
SENDER_APP_PASSWORD=xxxx-xxxx-xxxx-xxxx
EMAIL_TO=receiver@example.com
FRED_API_KEY=your_fred_api_key
```

| Variable | Purpose |
| --- | --- |
| `SENDER_EMAIL`, `SENDER_APP_PASSWORD`, `EMAIL_TO` | Emails the reports through Gmail. All three are needed. Use a Gmail [app password](https://myaccount.google.com/apppasswords), which requires 2-Step Verification, not your login password |
| `FRED_API_KEY` | Fetches the VIX. The key is [free](https://fredaccount.stlouisfed.org/apikeys) |

If a value is missing, that feature is skipped and everything else still runs.

### Network access

If you are behind a corporate proxy or firewall, allow these hosts:

```text
www.twse.com.tw          openapi.twse.com.tw      mopsov.twse.com.tw
openapi.taifex.com.tw    opendata.tdcc.com.tw     alerts.ncdr.nat.gov.tw
api.stlouisfed.org       (VIX only)
smtp.gmail.com:465       (email only)
```

## Usage

Run these from the project root:

```bash
python main.py            # today
python main.py 20260713   # a specific date (YYYYMMDD)
```

"Today" is taken from your computer's clock. If your machine is not set to Taiwan time (UTC+8), pass the date explicitly.

Each run does the following:

1. Checks whether the date is a trading day
2. Fetches every source and writes the results to `data/chip.db`, filling in recent gaps where needed
3. Prints any signals found:
   - proprietary dealers on the same side for every session shown (at least 5)
   - VIX above 35
   - revenue growing or shrinking year over year for 3 or more months
   - P/E at or beyond the 10th or 90th percentile, with at least 60 samples
   - large-holder share rising or falling for 3 or more weeks
4. Writes the Excel and JSON reports
5. Emails both files, if email is set up. A failed email only prints a warning

## Scheduling

The program does not schedule itself, so use your operating system's scheduler. Two runs work best, because some data is only published later that night or the next day. All times below are **Taiwan time (UTC+8)**.

| Run | Time | Script | Result |
| --- | --- | --- | --- |
| Evening | 20:00 | `main.py` | Today's data, marked `draft` |
| Morning | 08:30 | `scripts/run_morning.py` | Re-runs the previous trading day with the late data added, marked `final` |

The morning script finds the previous trading day by itself. On a Monday it picks the preceding Friday, not Sunday.

**Windows (Task Scheduler)**

Run `python main.py` once by hand first. The batch files write their log to `data\run.log`, and the `data` folder is created by that first run. They also expect the virtual environment to be named `venv`.

```powershell
schtasks /create /tn "StockChipTracker" /tr "C:\path\to\taiwan-stock-flow\run_daily.bat" /sc daily /st 20:00
schtasks /create /tn "StockChipTrackerMorning" /tr "C:\path\to\taiwan-stock-flow\run_morning.bat" /sc daily /st 08:30
```

**macOS / Linux (`crontab -e`)**

```bash
0 20 * * 1-5 cd /path/to/taiwan-stock-flow && venv/bin/python main.py
30 8 * * 1-5 cd /path/to/taiwan-stock-flow && venv/bin/python scripts/run_morning.py
```

## Backfilling history

A new database is empty, so percentiles and streaks have nothing to compare against. These one-time scripts fill in the past. After that, daily runs keep the history growing.

| Script | What it fills | Default range | Change the range |
| --- | --- | --- | --- |
| `python scripts/backfill_pe_history.py` | Daily P/E, for the percentile | Last 3 years | `--years 5` |
| `python scripts/backfill_revenue_history.py` | Monthly revenue, for the streaks | Since January 2024 | `--start 202301` |

The scripts pause 3 seconds between requests to be polite to the servers, so the P/E backfill takes a while: three years is roughly 780 weekdays, or about 40 minutes of pauses alone.

**Upgrading from v1.1.0 or earlier?** Run `python scripts/backfill_volume_core.py` once. Older versions did not exclude intraday odd-lot and basket block trades from `volume_yi_core`, and this script recalculates the stored values.

## Output

Everything is written to `data/`, which is git-ignored.

| File | Contents |
| --- | --- |
| `chip.db` | SQLite database with the full history, one table per source |
| `chip_report_YYYYMMDD.xlsx` | Every table as its own sheet, newest first |
| `weekly_scan_YYYYMMDD.json` | The latest snapshot, for AI interpretation |
| `run.log` | Output of the scheduled Windows runs |

### JSON structure

| Key | Contents |
| --- | --- |
| `as_of`, `revision`, `generated_at` | Report date, `draft` or `final`, and when it was produced |
| `market_closed` | Whether the requested date was a market holiday |
| `market_index`, `market_vix`, `market_margin` | Market-wide figures |
| `institutional_5d`, `dealer_self_streak` | Institutional flows for the last 5 sessions, and the dealer streak |
| `foreign_futures_oi` | Futures open interest by contract and institution type |
| `ir_conferences_upcoming` | Announced investor conferences for watchlist stocks |
| `watchlist[]` | Per-stock flows, margin, short sales, prices, valuation, revenue, and financials |
| `data_quality` | `verified`, `stale`, `unavailable`, and `inconsistent` lists |

Sources publish at different times, so most blocks carry their own date. **Read `data_quality` before relying on any number.**

### Querying the database

Any SQLite tool works. For example, in a Python shell started from the project root:

```python
import sqlite3

conn = sqlite3.connect("data/chip.db")
for row in conn.execute("SELECT * FROM stock_chip ORDER BY trade_date DESC LIMIT 10"):
    print(row)
```

## Data sources

| Data | Frequency | Source |
| --- | --- | --- |
| Market index, institutional flows, margin balances | Daily | TWSE |
| Futures open interest | Daily, published the next day | TAIFEX |
| Per-stock flows, margin, securities-lending short sales, prices, P/E, P/B | Daily | TWSE |
| Monthly revenue, income statement, balance sheet | Monthly / quarterly | TWSE OpenAPI |
| Shareholder distribution | Weekly | TDCC OpenData |
| VIX index | Daily, API key required | FRED |
| Investor conference dates | As announced | MOPS |

[ARCHITECTURE.md](ARCHITECTURE.md) (Traditional Chinese) covers the exact endpoints, their quirks, and the reasoning behind the design.

## Configuration

| Where | Setting | Meaning |
| --- | --- | --- |
| `watchlist.py` | `WATCHLIST` | Stocks to track |
| `config.py` | `DB_PATH`, `EXCEL_PATH`, `JSON_PATH` | Output locations. The date is added to the Excel and JSON file names |
| `config.py` | `SLEEP_SEC` | Seconds to wait between API requests. Please keep this reasonable |
| `.env` | Email and FRED settings | See [Set up email and VIX](#set-up-email-and-vix-optional) |

## Extending

Each data source is one file in `providers/`. To add another, create a `DataProvider` subclass there. It is discovered automatically, and the table, upserts, and Excel sheet follow from its schema:

```python
# providers/example.py
from core.base import DataProvider


class ExampleProvider(DataProvider):
    name = "example_table"      # SQLite table name
    pk = ["trade_date"]         # primary key, used for upserts
    schema = {
        "trade_date": "TEXT",
        "some_value": "REAL",
    }

    def fetch(self, date_str):
        # Call the external API and return a list of dicts, or [] if there is no data
        return [{"trade_date": date_str, "some_value": 123.4}]
```

To include the new data in the JSON report as well, add it to `core/export_json.py`.

```text
main.py          Entry point: fetch, store, analyze, export, email
config.py        Paths and shared settings
core/            Storage, trading calendar, signals, Excel/JSON export, email
providers/       One file per data source
scripts/         Morning re-run and one-time backfills
```

## Terminology

| Term | Chinese | Meaning |
| --- | --- | --- |
| Lot | 張 | 1,000 shares, the standard trading unit in Taiwan |
| `yi` | 億 | 100 million. Fields ending in `_yi` are in units of NT$100 million |
| Institutional investors | 三大法人 | Foreign investors, investment trusts (local funds), and dealers (brokerages) |
| Dealer, proprietary | 自營商自行買賣 | A brokerage trading for its own account, as opposed to hedging |
| Margin balance | 融資餘額 | Shares bought with borrowed money and not yet repaid. Mostly retail investors |
| Short balance | 融券餘額 | Shares sold short through a margin account |
| Securities-lending short sales | 借券賣出 | Short sales of borrowed shares. Mostly institutions |
| Large holders | 千張大戶 | Accounts holding more than 1,000 lots (over 1,000,000 shares) |

## Disclaimer

This project is for information and research only. It is not investment advice. Data may be delayed, incomplete, or wrong, so check the official sources before making any decision.

This project is not affiliated with or endorsed by TWSE, TAIFEX, TDCC, MOPS, or FRED.

## License

The source code is released under the [MIT License](LICENSE).

The license covers the code only. Market data belongs to its providers and is subject to their own terms of use.
