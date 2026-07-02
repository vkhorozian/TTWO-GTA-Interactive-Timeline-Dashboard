# TTWO / GTA Interactive Timeline Dashboard

An interactive, Bloomberg-style HTML dashboard that visualizes Take-Two Interactive (NASDAQ: TTWO) stock performance alongside the history of the Grand Theft Auto franchise.

This is a **personal, educational project** for exploring how major GTA releases, updates, trailers, and corporate events line up with TTWO’s stock price over time. It is **not** investment research and **not** financial advice.

> **Please read [DISCLAIMER.md](DISCLAIMER.md) before using this project.**

## Features

- TTWO adjusted close price chart (2008 → present)
- 160+ curated GTA and Take-Two events with category-coded markers
- Quarterly earnings dates from yfinance (with API fallbacks)
- Era background shading (GTA IV, GTA V, GTA Online, GTA VI marketing, etc.)
- Event analytics: 7/30/90-day returns, volatility, volume, days since prior GTA event
- Synchronized timeline strip with click-to-highlight
- Sidebar filters for releases, updates, earnings, trailers, corporate events, GTA+, and delays
- Self-contained HTML output — no server required

## Requirements

- Python 3.12+
- Internet connection (to download stock and earnings data)

## Quick Start (Windows)

Double-click **`run_dashboard.bat`** to install dependencies, generate the dashboard, and open it in your default browser.

## Manual Setup

```bash
pip install -r requirements.txt
python generate_ttwo_gta_timeline.py
```

Open **`TTWO_GTA_Timeline.html`** in any modern browser.

## Project Files

| File | Description |
|------|-------------|
| `generate_ttwo_gta_timeline.py` | Main generator script |
| `requirements.txt` | Python dependencies |
| `TTWO_GTA_Timeline.html` | Generated dashboard (created on run) |
| `run_dashboard.bat` | One-click Windows launcher |
| `DISCLAIMER.md` | Legal / educational disclaimer |
| `LICENSE` | MIT License |

## How It Works

1. Downloads historical TTWO prices via [yfinance](https://github.com/ranaroussi/yfinance)
2. Fetches earnings dates from yfinance (with Yahoo/Nasdaq fallbacks if needed)
3. Merges a curated GTA + corporate event database
4. Computes per-event stock metrics and builds a Plotly dashboard
5. Exports a standalone HTML file with sidebar filters and click interactivity

## Data Sources

- **Stock prices:** Yahoo Finance via yfinance
- **Earnings dates:** yfinance `get_earnings_dates` / `earnings_history`
- **GTA events:** Public release dates from Rockstar newswire, Wikipedia, and gaming press

Event dates and descriptions are manually curated and may contain errors. Always verify against official sources.

## License

This project is licensed under the MIT License. See [LICENSE](LICENSE).

## Disclaimer

This project is provided for **entertainment and educational purposes only**. It does not constitute financial, investment, tax, or legal advice. See [DISCLAIMER.md](DISCLAIMER.md) for full terms.
