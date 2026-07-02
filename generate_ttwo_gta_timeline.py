#!/usr/bin/env python3
"""
TTWO / GTA Interactive Timeline Dashboard Generator.

Downloads Take-Two Interactive (TTWO) stock data, curates GTA franchise events,
computes event analytics, and exports a Bloomberg-style interactive HTML dashboard.
"""

from __future__ import annotations

import json
import re
import warnings
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import Enum
from io import StringIO
from typing import Any

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import requests
import yfinance as yf
from plotly.subplots import make_subplots

warnings.filterwarnings("ignore", category=FutureWarning)

# ---------------------------------------------------------------------------
# Constants & styling
# ---------------------------------------------------------------------------

TICKER = "TTWO"
START_DATE = "2008-01-01"
OUTPUT_HTML = "TTWO_GTA_Timeline.html"

PLOT_BG = "#111111"
PAPER_BG = "#111111"
GRID_COLOR = "#333333"
STOCK_LINE_COLOR = "#00E5FF"
FONT = dict(family="Arial, Helvetica, sans-serif", size=13, color="#E0E0E0")

YAHOO_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    )
}

# GTA-category events used for "days since previous GTA event"
GTA_CATEGORIES = {
    "Game Release",
    "Trailer",
    "Online Update",
    "Delay",
    "Subscription",
}


class EventCategory(str, Enum):
    GAME_RELEASE = "Game Release"
    TRAILER = "Trailer"
    ONLINE_UPDATE = "Online Update"
    CORPORATE = "Corporate"
    EARNINGS = "Earnings"
    DELAY = "Delay"
    SUBSCRIPTION = "Subscription"


CATEGORY_STYLE: dict[str, dict[str, str]] = {
    EventCategory.GAME_RELEASE.value: {"color": "#00C853", "symbol": "star"},
    EventCategory.TRAILER.value: {"color": "#9C27B0", "symbol": "triangle-up"},
    EventCategory.ONLINE_UPDATE.value: {"color": "#FF9800", "symbol": "circle"},
    EventCategory.CORPORATE.value: {"color": "#2196F3", "symbol": "square"},
    EventCategory.EARNINGS.value: {"color": "#F44336", "symbol": "x"},
    EventCategory.DELAY.value: {"color": "#000000", "symbol": "triangle-down"},
    EventCategory.SUBSCRIPTION.value: {"color": "#FFD700", "symbol": "hexagon"},
}

# Sidebar filter groups map to underlying categories
SIDEBAR_FILTERS: dict[str, list[str]] = {
    "releases": [EventCategory.GAME_RELEASE.value],
    "updates": [EventCategory.ONLINE_UPDATE.value],
    "earnings": [EventCategory.EARNINGS.value],
    "trailers": [EventCategory.TRAILER.value],
    "corporate": [EventCategory.CORPORATE.value],
    "gtaplus": [EventCategory.SUBSCRIPTION.value],
    "delays": [EventCategory.DELAY.value],
}

ERA_REGIONS: list[dict[str, Any]] = [
    {"name": "GTA IV Era", "start": "2008-01-01", "end": "2011-10-25", "color": "rgba(60,60,80,0.15)"},
    {"name": "GTA V Development", "start": "2011-10-26", "end": "2013-09-16", "color": "rgba(70,70,90,0.15)"},
    {"name": "GTA V Launch", "start": "2013-09-17", "end": "2013-09-30", "color": "rgba(80,80,100,0.18)"},
    {"name": "Early GTA Online", "start": "2013-10-01", "end": "2015-03-09", "color": "rgba(60,80,60,0.12)"},
    {"name": "Expansion Era", "start": "2015-03-10", "end": "2019-12-11", "color": "rgba(80,70,60,0.12)"},
    {"name": "Live Service Era", "start": "2019-12-12", "end": "2023-12-03", "color": "rgba(70,60,80,0.12)"},
    {"name": "GTA VI Marketing Era", "start": "2023-12-04", "end": None, "color": "rgba(90,60,90,0.15)"},
]


@dataclass(frozen=True)
class GTAEvent:
    """Structured representation of a single timeline event."""

    date: date
    category: str
    title: str
    description: str
    importance: int


# ---------------------------------------------------------------------------
# Data collection
# ---------------------------------------------------------------------------


def download_stock() -> pd.DataFrame:
    """Download TTWO adjusted close history from yfinance."""
    end = (datetime.today() + timedelta(days=1)).strftime("%Y-%m-%d")
    raw = yf.download(TICKER, start=START_DATE, end=end, auto_adjust=True, progress=False)

    if raw.empty:
        raise RuntimeError(f"No stock data returned for {TICKER}.")

    # Flatten multi-index columns if present
    if isinstance(raw.columns, pd.MultiIndex):
        raw.columns = raw.columns.get_level_values(0)

    df = raw.reset_index()
    df.columns = [str(c).strip() for c in df.columns]

    rename_map = {
        "Date": "Date",
        "Adj Close": "Adj Close",
        "Close": "Adj Close",
        "Volume": "Volume",
    }
    for src, dst in rename_map.items():
        if src in df.columns and dst not in df.columns:
            df = df.rename(columns={src: dst})

    if "Adj Close" not in df.columns and "Close" in df.columns:
        df["Adj Close"] = df["Close"]

    df["Date"] = pd.to_datetime(df["Date"]).dt.tz_localize(None)
    df = df.sort_values("Date").reset_index(drop=True)
    df["DailyReturn"] = df["Adj Close"].pct_change()
    df["RollingVol30"] = df["DailyReturn"].rolling(30).std() * np.sqrt(252)

    return df[["Date", "Adj Close", "Volume", "DailyReturn", "RollingVol30"]]


def _normalize_ts(dt: pd.Timestamp | datetime | date) -> pd.Timestamp:
    """Return timezone-naive normalized timestamp."""
    ts = pd.Timestamp(dt)
    if ts.tzinfo is not None:
        ts = ts.tz_convert(None)
    return ts.normalize()


def _parse_earnings_row(
    dt: pd.Timestamp,
    surprise_pct: float | None = None,
    eps_actual: float | None = None,
    eps_estimate: float | None = None,
) -> dict[str, Any]:
    """Build a single earnings event dict."""
    title = f"TTWO Quarterly Earnings — {dt.strftime('%b %Y')}"
    desc_parts = [f"Take-Two Interactive reported quarterly earnings on {dt.strftime('%B %d, %Y')}."]
    if eps_actual is not None and eps_estimate is not None:
        desc_parts.append(f"EPS: ${eps_actual:.2f} vs ${eps_estimate:.2f} estimate.")
    if surprise_pct is not None and not np.isnan(surprise_pct):
        desc_parts.append(f"Surprise: {surprise_pct:+.1f}%.")

    importance = 2
    if surprise_pct is not None and not np.isnan(surprise_pct):
        abs_surprise = abs(surprise_pct)
        if abs_surprise > 25:
            importance = 5
        elif abs_surprise > 15:
            importance = 4
        elif abs_surprise > 8:
            importance = 3

    return {
        "Date": _normalize_ts(dt),
        "Category": EventCategory.EARNINGS.value,
        "Title": title,
        "Description": " ".join(desc_parts),
        "Importance": importance,
        "SurprisePct": surprise_pct,
    }


def _earnings_from_yfinance() -> list[dict[str, Any]]:
    """Tier 1 & 2: yfinance earnings dates and earnings history."""
    events: list[dict[str, Any]] = []
    ticker = yf.Ticker(TICKER)

    # Tier 1: get_earnings_dates
    try:
        edf = ticker.get_earnings_dates(limit=100)
        if edf is not None and not edf.empty:
            for idx, row in edf.iterrows():
                if not isinstance(idx, pd.Timestamp):
                    continue
                event_type = row.get("Event Type", row.get("eventType", "Earnings"))
                if pd.notna(event_type) and str(event_type) not in ("Earnings", "2"):
                    if str(event_type) not in ("2",):
                        continue
                surprise = row.get("Surprise(%)", row.get("surprisePercent"))
                eps_est = row.get("EPS Estimate", row.get("epsEstimate"))
                eps_rep = row.get("Reported EPS", row.get("epsActual"))
                events.append(
                    _parse_earnings_row(
                        pd.Timestamp(idx),
                        surprise_pct=float(surprise) if pd.notna(surprise) else None,
                        eps_actual=float(eps_rep) if pd.notna(eps_rep) else None,
                        eps_estimate=float(eps_est) if pd.notna(eps_est) else None,
                    )
                )
    except Exception as exc:
        print(f"Warning: get_earnings_dates failed: {exc}")

    # Tier 2: earnings_history
    try:
        hist = ticker.earnings_history
        if hist is not None and not hist.empty:
            for idx, row in hist.iterrows():
                reported = row.get("epsActual")
                estimate = row.get("epsEstimate")
                surprise = row.get("surprisePercent")
                dt = pd.Timestamp(idx) if isinstance(idx, (pd.Timestamp, datetime)) else pd.Timestamp(row.get("quarter", idx))
                events.append(
                    _parse_earnings_row(
                        dt,
                        surprise_pct=float(surprise) if pd.notna(surprise) else None,
                        eps_actual=float(reported) if pd.notna(reported) else None,
                        eps_estimate=float(estimate) if pd.notna(estimate) else None,
                    )
                )
    except Exception as exc:
        print(f"Warning: earnings_history failed: {exc}")

    return events


def _earnings_from_yahoo_api() -> list[dict[str, Any]]:
    """Tier 3: Yahoo quoteSummary JSON fallback."""
    events: list[dict[str, Any]] = []
    url = (
        "https://query2.finance.yahoo.com/v10/finance/quoteSummary/TTWO"
        "?modules=calendarEvents,earningsHistory"
    )
    try:
        resp = requests.get(url, headers=YAHOO_HEADERS, timeout=20)
        resp.raise_for_status()
        data = resp.json()
        result = data.get("quoteSummary", {}).get("result", [])
        if not result:
            return events

        block = result[0]

        # earningsHistory
        history = block.get("earningsHistory", {}).get("history", [])
        for item in history:
            qtr = item.get("quarter", {})
            qtr_raw = qtr.get("raw") if isinstance(qtr, dict) else qtr
            if qtr_raw is None:
                continue
            dt = pd.to_datetime(qtr_raw, unit="s")
            surprise = item.get("surprisePercent", {}).get("raw")
            actual = item.get("epsActual", {}).get("raw")
            estimate = item.get("epsEstimate", {}).get("raw")
            events.append(
                _parse_earnings_row(
                    dt,
                    surprise_pct=float(surprise) if surprise is not None else None,
                    eps_actual=float(actual) if actual is not None else None,
                    eps_estimate=float(estimate) if estimate is not None else None,
                )
            )

        # calendarEvents earnings dates
        cal = block.get("calendarEvents", {}).get("earnings", {})
        for key in ("earningsDate", "earningsCallDate"):
            dates_list = cal.get(key, [])
            if not isinstance(dates_list, list):
                dates_list = [dates_list]
            for d in dates_list:
                raw = d.get("raw") if isinstance(d, dict) else d
                if raw is None:
                    continue
                dt = pd.to_datetime(raw, unit="s")
                events.append(_parse_earnings_row(dt))

    except Exception as exc:
        print(f"Warning: Yahoo quoteSummary fallback failed: {exc}")

    return events


def _earnings_from_nasdaq_scrape() -> list[dict[str, Any]]:
    """Tier 4: BeautifulSoup scrape of Nasdaq earnings page (last resort)."""
    events: list[dict[str, Any]] = []
    try:
        from bs4 import BeautifulSoup

        url = "https://www.nasdaq.com/market-activity/stocks/ttwo/earnings"
        resp = requests.get(url, headers=YAHOO_HEADERS, timeout=20)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")

        # Look for date patterns in page text
        text = soup.get_text(" ", strip=True)
        date_pattern = re.compile(
            r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{1,2},?\s+\d{4}"
        )
        for match in date_pattern.finditer(text):
            try:
                dt = pd.to_datetime(match.group())
                if dt.year >= 2008:
                    events.append(_parse_earnings_row(dt))
            except Exception:
                continue
    except Exception as exc:
        print(f"Warning: Nasdaq scrape fallback failed: {exc}")

    return events


def download_earnings() -> pd.DataFrame:
    """Download historical earnings dates using tiered fallback strategy."""
    all_events = _earnings_from_yfinance()
    all_events.extend(_earnings_from_yahoo_api())

    if len(all_events) < 40:
        print(f"Only {len(all_events)} earnings from API; trying Nasdaq scrape...")
        all_events.extend(_earnings_from_nasdaq_scrape())

    if not all_events:
        print("Warning: No earnings data retrieved; continuing with curated events only.")
        return pd.DataFrame(columns=["Date", "Category", "Title", "Description", "Importance"])

    df = pd.DataFrame(all_events)
    df["Date"] = pd.to_datetime(df["Date"], utc=True).dt.tz_convert(None).dt.normalize()
    df = df.drop_duplicates(subset=["Date"], keep="first")
    df = df.sort_values("Date").reset_index(drop=True)
    print(f"Retrieved {len(df)} earnings dates.")
    return df


def _curated_gta_events() -> list[dict[str, Any]]:
    """Hardcoded GTA franchise and major Take-Two corporate events."""
    today_str = date.today().isoformat()
    return [
        # --- Game releases ---
        {
            "Date": "2008-04-29",
            "Category": EventCategory.GAME_RELEASE.value,
            "Title": "GTA IV Release",
            "Description": (
                "Grand Theft Auto IV launches for PlayStation 3 and Xbox 360, "
                "selling 3.6M copies in its first day and redefining open-world gaming."
            ),
            "Importance": 5,
        },
        {
            "Date": "2009-02-17",
            "Category": EventCategory.GAME_RELEASE.value,
            "Title": "Episodes From Liberty City",
            "Description": (
                "Rockstar announces Episodes from Liberty City — two downloadable "
                "expansion episodes for GTA IV on Xbox 360."
            ),
            "Importance": 3,
        },
        {
            "Date": "2009-10-29",
            "Category": EventCategory.GAME_RELEASE.value,
            "Title": "The Lost and Damned",
            "Description": (
                "First EFLC episode releases, introducing biker-gang storyline "
                "and new Liberty City content for GTA IV."
            ),
            "Importance": 4,
        },
        {
            "Date": "2010-03-29",
            "Category": EventCategory.GAME_RELEASE.value,
            "Title": "The Ballad of Gay Tony",
            "Description": (
                "Second and final EFLC episode launches, completing the GTA IV "
                "expansion trilogy with nightclub-centric story content."
            ),
            "Importance": 4,
        },
        {
            "Date": "2013-09-17",
            "Category": EventCategory.GAME_RELEASE.value,
            "Title": "GTA V Release",
            "Description": (
                "Grand Theft Auto V launches, generating a record $800M in first-day revenue "
                "and becoming one of the best-selling entertainment products ever."
            ),
            "Importance": 5,
        },
        # --- Announcements & trailers ---
        {
            "Date": "2011-10-26",
            "Category": EventCategory.TRAILER.value,
            "Title": "GTA V Announcement",
            "Description": (
                "Rockstar Games officially announces Grand Theft Auto V with a "
                "press release, confirming a return to Los Santos."
            ),
            "Importance": 5,
        },
        {
            "Date": "2011-11-02",
            "Category": EventCategory.TRAILER.value,
            "Title": "GTA V Trailer #1",
            "Description": (
                "First GTA V gameplay trailer debuts, revealing the three-protagonist "
                "structure and vast open world of Los Santos."
            ),
            "Importance": 5,
        },
        {
            "Date": "2013-10-01",
            "Category": EventCategory.GAME_RELEASE.value,
            "Title": "GTA Online Launch",
            "Description": (
                "GTA Online goes live as the persistent multiplayer component of GTA V, "
                "laying the foundation for a decade-long live-service revenue stream."
            ),
            "Importance": 5,
        },
        # --- GTA Online updates ---
        {"Date": "2013-11-19", "Category": EventCategory.ONLINE_UPDATE.value, "Title": "Beach Bum Update",
         "Description": "First major GTA Online content update adding new vehicles, weapons, and beach-themed activities.", "Importance": 3},
        {"Date": "2014-03-17", "Category": EventCategory.ONLINE_UPDATE.value, "Title": "Capture Creator",
         "Description": "Introduces Capture Creator mode allowing players to build and share custom competitive game modes.", "Importance": 2},
        {"Date": "2014-02-13", "Category": EventCategory.ONLINE_UPDATE.value, "Title": "Business Update",
         "Description": "Adds armored vehicles, new weapons, and business-themed content to GTA Online.", "Importance": 2},
        {"Date": "2014-05-13", "Category": EventCategory.ONLINE_UPDATE.value, "Title": "High Life Update",
         "Description": "High-end apartment content and new vehicles targeting GTA Online's affluent player economy.", "Importance": 3},
        {"Date": "2014-06-17", "Category": EventCategory.ONLINE_UPDATE.value, "Title": "I'm Not a Hipster",
         "Description": "Hipster-themed DLC with vintage vehicles, clothing, and weapons for GTA Online.", "Importance": 2},
        {"Date": "2014-08-19", "Category": EventCategory.ONLINE_UPDATE.value, "Title": "Flight School Update",
         "Description": "Adds flight school challenges, new aircraft, and aerial content to GTA Online.", "Importance": 2},
        {"Date": "2014-10-02", "Category": EventCategory.ONLINE_UPDATE.value, "Title": "Last Team Standing",
         "Description": "Competitive Last Team Standing mode and new survival maps for GTA Online.", "Importance": 2},
        {"Date": "2015-03-10", "Category": EventCategory.ONLINE_UPDATE.value, "Title": "Heists",
         "Description": "Launch of cooperative Heists — GTA Online's most ambitious content, driving record player engagement and Shark Card sales.", "Importance": 5},
        {"Date": "2015-06-10", "Category": EventCategory.ONLINE_UPDATE.value, "Title": "Ill-Gotten Gains Part 1",
         "Description": "Luxury content update with high-end vehicles, clothing, and weapons.", "Importance": 3},
        {"Date": "2015-07-08", "Category": EventCategory.ONLINE_UPDATE.value, "Title": "Ill-Gotten Gains Part 2",
         "Description": "Second luxury content drop completing the Ill-Gotten Gains collection.", "Importance": 3},
        {"Date": "2015-10-20", "Category": EventCategory.ONLINE_UPDATE.value, "Title": "Lowriders",
         "Description": "Lowrider culture update with customizable vehicles and Lamar missions.", "Importance": 3},
        {"Date": "2015-12-15", "Category": EventCategory.ONLINE_UPDATE.value, "Title": "Executives and Other Criminals",
         "Description": "Introduces CEO offices, special cargo, and the foundation of GTA Online's business empire meta.", "Importance": 4},
        {"Date": "2016-02-10", "Category": EventCategory.ONLINE_UPDATE.value, "Title": "Be My Valentine",
         "Description": "Valentine's Day themed content with vehicles, clothing, and adversary modes.", "Importance": 2},
        {"Date": "2016-06-07", "Category": EventCategory.ONLINE_UPDATE.value, "Title": "Further Adventures in Finance and Felony",
         "Description": "Adds offices, warehouses, and import/export vehicle cargo — a major step in GTA Online's economy.", "Importance": 4},
        {"Date": "2016-10-04", "Category": EventCategory.ONLINE_UPDATE.value, "Title": "Bikers",
         "Description": "Motorcycle club businesses, clubhouse properties, and biker-themed missions.", "Importance": 4},
        {"Date": "2016-12-13", "Category": EventCategory.ONLINE_UPDATE.value, "Title": "Import Export",
         "Description": "Vehicle warehouse cargo missions and special vehicle work for GTA Online CEOs.", "Importance": 4},
        {"Date": "2017-06-13", "Category": EventCategory.ONLINE_UPDATE.value, "Title": "Gunrunning",
         "Description": "Bunker businesses, weaponized vehicles, and mobile operations center content.", "Importance": 4},
        {"Date": "2017-08-29", "Category": EventCategory.ONLINE_UPDATE.value, "Title": "Smuggler's Run",
         "Description": "Hangar businesses, aerial cargo missions, and new aircraft for GTA Online.", "Importance": 3},
        {"Date": "2017-12-12", "Category": EventCategory.ONLINE_UPDATE.value, "Title": "The Doomsday Heist",
         "Description": "Three-act Doomsday Heist with facility properties — one of GTA Online's largest content drops.", "Importance": 5},
        {"Date": "2018-03-20", "Category": EventCategory.ONLINE_UPDATE.value, "Title": "Southern San Andreas Super Sport",
         "Description": "Racing-focused update with new stunt races and super sport series.", "Importance": 2},
        {"Date": "2018-07-24", "Category": EventCategory.ONLINE_UPDATE.value, "Title": "After Hours",
         "Description": "Nightclub businesses and DJ content — a major economic expansion for GTA Online.", "Importance": 4},
        {"Date": "2018-12-11", "Category": EventCategory.ONLINE_UPDATE.value, "Title": "Arena War",
         "Description": "Arena War adversary mode and vehicle combat content in the Maze Bank Arena.", "Importance": 3},
        {"Date": "2019-07-23", "Category": EventCategory.ONLINE_UPDATE.value, "Title": "Diamond Casino",
         "Description": "The Diamond Casino & Resort opens — GTA Online's first major in-game casino, boosting engagement metrics.", "Importance": 5},
        {"Date": "2019-12-12", "Category": EventCategory.ONLINE_UPDATE.value, "Title": "Diamond Casino Heist",
         "Description": "Elaborate casino heist with multiple approaches — among the most acclaimed GTA Online content.", "Importance": 5},
        {"Date": "2020-08-11", "Category": EventCategory.ONLINE_UPDATE.value, "Title": "Open Wheel Racing",
         "Description": "Open-wheel racing series added to GTA Online as part of the Los Santos Summer Special update.", "Importance": 2},
        {"Date": "2020-08-11", "Category": EventCategory.ONLINE_UPDATE.value, "Title": "Los Santos Summer Special",
         "Description": "Open-wheel racing, new vehicles, and the start of GTA Online's post-pandemic content surge.", "Importance": 3},
        {"Date": "2020-12-15", "Category": EventCategory.ONLINE_UPDATE.value, "Title": "Cayo Perico Heist",
         "Description": "First new map location in GTA Online — solo-friendly heist driving record engagement and revenue.", "Importance": 5},
        {"Date": "2021-07-20", "Category": EventCategory.ONLINE_UPDATE.value, "Title": "Los Santos Tuners",
         "Description": "Tuner culture update with the LS Car Meet and auto shop contracts.", "Importance": 3},
        {"Date": "2021-12-15", "Category": EventCategory.ONLINE_UPDATE.value, "Title": "The Contract",
         "Description": "Franklin Clinton agency storyline with Dr. Dre — high-profile narrative DLC for GTA Online.", "Importance": 4},
        {"Date": "2022-07-26", "Category": EventCategory.ONLINE_UPDATE.value, "Title": "The Criminal Enterprises",
         "Description": "Economic rebalancing update with boosted payouts and quality-of-life improvements.", "Importance": 3},
        {"Date": "2022-12-13", "Category": EventCategory.ONLINE_UPDATE.value, "Title": "Los Santos Drug Wars",
         "Description": "Acid lab business and drug wars storyline content for GTA Online.", "Importance": 3},
        {"Date": "2023-06-13", "Category": EventCategory.ONLINE_UPDATE.value, "Title": "San Andreas Mercenaries",
         "Description": "Summer 2023 major update with Mammoth Avenger operations and mercenary missions.", "Importance": 3},
        {"Date": "2023-12-12", "Category": EventCategory.ONLINE_UPDATE.value, "Title": "The Chop Shop",
         "Description": "Salvage yard robberies, drift races, and Yusuf Amir storyline content.", "Importance": 3},
        {"Date": "2024-06-25", "Category": EventCategory.ONLINE_UPDATE.value, "Title": "Bottom Dollar Bounties",
         "Description": "Bounty hunting agency and new pursuit gameplay for GTA Online.", "Importance": 3},
        {"Date": "2024-12-10", "Category": EventCategory.ONLINE_UPDATE.value, "Title": "Agents of Sabotage",
         "Description": "Winter 2024 major update with sabotage missions and new criminal enterprises.", "Importance": 3},
        # --- GTA VI arc ---
        {
            "Date": "2022-02-04",
            "Category": EventCategory.TRAILER.value,
            "Title": "Rockstar Confirms GTA VI Development",
            "Description": (
                "Rockstar confirms GTA VI is in active development in the GTA V "
                "Expanded & Enhanced trailer, ending years of speculation."
            ),
            "Importance": 5,
        },
        {
            "Date": "2022-03-15",
            "Category": EventCategory.SUBSCRIPTION.value,
            "Title": "GTA+ Subscription Launch",
            "Description": (
                "Rockstar launches GTA+ monthly subscription for GTA Online, "
                "adding a recurring revenue layer atop Shark Cards."
            ),
            "Importance": 4,
        },
        {
            "Date": "2023-11-08",
            "Category": EventCategory.TRAILER.value,
            "Title": "GTA VI Trailer Announcement",
            "Description": (
                "Rockstar announces the first GTA VI trailer will debut in December 2023, "
                "triggering massive investor and fan anticipation."
            ),
            "Importance": 5,
        },
        {
            "Date": "2023-12-04",
            "Category": EventCategory.TRAILER.value,
            "Title": "GTA VI Trailer #1",
            "Description": (
                "First GTA VI trailer breaks YouTube records with 90M+ views in 24 hours. "
                "TTWO stock surges on renewed franchise excitement."
            ),
            "Importance": 5,
        },
        {
            "Date": "2024-05-06",
            "Category": EventCategory.TRAILER.value,
            "Title": "GTA VI Trailer #2",
            "Description": (
                "Second GTA VI trailer reveals more of Vice City and the Jason & Lucia protagonists, "
                "reinforcing the Fall 2025 launch window."
            ),
            "Importance": 5,
        },
        {
            "Date": "2024-05-17",
            "Category": EventCategory.DELAY.value,
            "Title": "GTA VI Delay to May 2026",
            "Description": (
                "Take-Two delays GTA VI from Fall 2025 to May 26, 2026, citing "
                "need for additional polish. TTWO shares decline on the news."
            ),
            "Importance": 5,
        },
        {
            "Date": "2025-11-06",
            "Category": EventCategory.DELAY.value,
            "Title": "GTA VI Delay to November 2026",
            "Description": (
                "Take-Two pushes GTA VI release to November 19, 2026, marking the "
                "second official delay of the next-generation title."
            ),
            "Importance": 5,
        },
        {
            "Date": "2026-11-19",
            "Category": EventCategory.GAME_RELEASE.value,
            "Title": "GTA VI Release Date (Scheduled)",
            "Description": (
                "Current official release date for Grand Theft Auto VI on PS5 and Xbox Series X|S, "
                "confirmed by Take-Two CEO Strauss Zelnick."
            ),
            "Importance": 5,
        },
        # --- Corporate events ---
        {
            "Date": "2022-01-10",
            "Category": EventCategory.CORPORATE.value,
            "Title": "Zynga Acquisition Announced",
            "Description": (
                "Take-Two announces $12.7B acquisition of Zynga, the largest deal in "
                "mobile gaming history, diversifying beyond console/PC titles."
            ),
            "Importance": 5,
        },
        {
            "Date": "2022-05-23",
            "Category": EventCategory.CORPORATE.value,
            "Title": "Zynga Acquisition Closed",
            "Description": (
                "Take-Two completes the Zynga acquisition, integrating mobile gaming "
                "portfolio and expanding total addressable market."
            ),
            "Importance": 5,
        },
        {
            "Date": "2023-11-08",
            "Category": EventCategory.CORPORATE.value,
            "Title": "FY24 Guidance Raised on GTA VI Hype",
            "Description": (
                "Take-Two raises full-year guidance citing strong catalog performance "
                "and GTA VI anticipation driving investor confidence."
            ),
            "Importance": 4,
        },
        {
            "Date": "2024-05-17",
            "Category": EventCategory.CORPORATE.value,
            "Title": "Major Guidance Revision — GTA VI Delay",
            "Description": (
                "Take-Two revises FY26 guidance downward following GTA VI delay, "
                "shifting expected revenue recognition by ~6 months."
            ),
            "Importance": 5,
        },
        {
            "Date": "2013-10-29",
            "Category": EventCategory.CORPORATE.value,
            "Title": "Major Earnings Beat — GTA V Launch Quarter",
            "Description": (
                "Take-Two reports blowout Q2 FY2014 results driven by GTA V's record launch, "
                "with net revenue up sharply vs. consensus estimates."
            ),
            "Importance": 5,
        },
        {
            "Date": "2020-08-06",
            "Category": EventCategory.CORPORATE.value,
            "Title": "Major Earnings Beat — Pandemic Boom",
            "Description": (
                "Take-Two crushes estimates as pandemic lockdowns drive record GTA Online "
                "and catalog engagement across all platforms."
            ),
            "Importance": 5,
        },
        {
            "Date": "2023-12-04",
            "Category": EventCategory.CORPORATE.value,
            "Title": "Major Market Reaction — GTA VI Trailer",
            "Description": (
                "TTWO shares rally following the record-breaking GTA VI trailer debut, "
                "as analysts upgrade price targets on franchise potential."
            ),
            "Importance": 4,
        },
    ]


def build_gta_events(earnings_df: pd.DataFrame | None = None) -> pd.DataFrame:
    """Build the master curated GTA + corporate + earnings event database."""
    curated = pd.DataFrame(_curated_gta_events())
    curated["Date"] = pd.to_datetime(curated["Date"]).dt.normalize()

    if earnings_df is not None and not earnings_df.empty:
        earn = earnings_df.copy()
        earn["Date"] = pd.to_datetime(earn["Date"]).dt.normalize()
        combined = pd.concat([curated, earn], ignore_index=True)
    else:
        combined = curated

    combined = combined.drop_duplicates(subset=["Date", "Title"], keep="first")
    combined = combined.sort_values("Date").reset_index(drop=True)
    combined["event_id"] = combined.index
    return combined


# ---------------------------------------------------------------------------
# Analytics
# ---------------------------------------------------------------------------


def _nearest_trading_day(stock_df: pd.DataFrame, event_date: pd.Timestamp) -> int:
    """Return index of nearest prior trading day on or before event_date."""
    dates = stock_df["Date"].values
    mask = dates <= np.datetime64(event_date)
    if not mask.any():
        return 0
    return int(np.where(mask)[0][-1])


def _fmt_pct(val: float | None) -> str:
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return "N/A"
    return f"{val:+.2f}%"


def _fmt_num(val: float | None, decimals: int = 2) -> str:
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return "N/A"
    return f"{val:,.{decimals}f}"


def calculate_metrics(stock_df: pd.DataFrame, events_df: pd.DataFrame) -> pd.DataFrame:
    """Enrich events with stock price, returns, volume, and days-since metrics."""
    df = events_df.copy()
    prices = stock_df["Adj Close"].values
    volumes = stock_df["Volume"].values
    vol30 = stock_df["RollingVol30"].values
    n = len(stock_df)

    trading_indices: list[int] = []
    price_on_day: list[float] = []
    ret_7d: list[float | None] = []
    ret_30d: list[float | None] = []
    ret_90d: list[float | None] = []
    vol_30d_vals: list[float | None] = []
    vol_before: list[float | None] = []
    vol_after: list[float | None] = []
    days_since: list[int | None] = []

    prev_gta_date: pd.Timestamp | None = None

    for _, row in df.iterrows():
        evt_date = pd.Timestamp(row["Date"])
        idx = _nearest_trading_day(stock_df, evt_date)
        trading_indices.append(idx)

        p0 = float(prices[idx])
        price_on_day.append(p0)

        def forward_return(offset: int) -> float | None:
            target = idx + offset
            if target < n:
                return (prices[target] / p0 - 1) * 100
            return None

        ret_7d.append(forward_return(7))
        ret_30d.append(forward_return(30))
        ret_90d.append(forward_return(90))

        v30 = vol30[idx]
        vol_30d_vals.append(float(v30 * 100) if pd.notna(v30) else None)

        before_start = max(0, idx - 5)
        after_end = min(n, idx + 6)
        vol_before.append(float(np.nanmean(volumes[before_start:idx])) if idx > 0 else None)
        vol_after.append(float(np.nanmean(volumes[idx + 1:after_end])) if idx + 1 < n else None)

        cat = row["Category"]
        if cat in GTA_CATEGORIES:
            if prev_gta_date is not None:
                days_since.append((evt_date - prev_gta_date).days)
            else:
                days_since.append(None)
            prev_gta_date = evt_date
        else:
            days_since.append(None)

    df["trading_idx"] = trading_indices
    df["stock_date"] = stock_df.iloc[trading_indices]["Date"].values
    df["price_on_day"] = price_on_day
    df["ret_7d"] = ret_7d
    df["ret_30d"] = ret_30d
    df["ret_90d"] = ret_90d
    df["vol_30d"] = vol_30d_vals
    df["vol_before_5d"] = vol_before
    df["vol_after_5d"] = vol_after
    df["days_since_prev_gta"] = days_since

    df["hover_text"] = df.apply(_build_hover_text, axis=1)
    return df


def _build_hover_text(row: pd.Series) -> str:
    """Build rich HTML hover text for an event."""
    dt = pd.Timestamp(row["Date"]).strftime("%Y-%m-%d")
    lines = [
        f"<b>{row['Title']}</b>",
        f"Date: {dt}",
        f"Category: {row['Category']}",
        f"Importance: {row['Importance']}/5",
        f"<br>{row['Description']}",
        f"<br><b>Stock on event day:</b> ${_fmt_num(row['price_on_day'])}",
    ]
    if pd.notna(row.get("days_since_prev_gta")):
        lines.append(f"<b>Days since prev GTA event:</b> {int(row['days_since_prev_gta'])}")
    lines.extend([
        f"<b>7-day return:</b> {_fmt_pct(row['ret_7d'])}",
        f"<b>30-day return:</b> {_fmt_pct(row['ret_30d'])}",
        f"<b>90-day return:</b> {_fmt_pct(row['ret_90d'])}",
        f"<b>30d ann. volatility:</b> {_fmt_pct(row['vol_30d'])}",
        f"<b>Avg volume 5d before:</b> {_fmt_num(row['vol_before_5d'], 0)}",
        f"<b>Avg volume 5d after:</b> {_fmt_num(row['vol_after_5d'], 0)}",
    ])
    return "<br>".join(lines)


# ---------------------------------------------------------------------------
# Chart building
# ---------------------------------------------------------------------------


def _add_era_regions(fig: go.Figure, max_date: pd.Timestamp) -> None:
    """Add shaded era background regions to row 1."""
    for i, era in enumerate(ERA_REGIONS):
        end = era["end"] if era["end"] else max_date.strftime("%Y-%m-%d")
        fig.add_vrect(
            x0=era["start"],
            x1=end,
            fillcolor=era["color"],
            layer="below",
            line_width=0,
            row=1,
            col=1,
        )
        mid = pd.Timestamp(era["start"]) + (pd.Timestamp(end) - pd.Timestamp(era["start"])) / 2
        fig.add_annotation(
            x=mid,
            y=1.0,
            yref="y domain",
            text=era["name"],
            showarrow=False,
            font=dict(size=9, color="rgba(200,200,200,0.5)"),
            xref="x",
            row=1,
            col=1,
        )


def _range_buttons(max_date: pd.Timestamp) -> list[dict[str, Any]]:
    """Build updatemenu buttons for 1Y/3Y/5Y/10Y/All ranges."""
    buttons = []
    for label, years in [("1Y", 1), ("3Y", 3), ("5Y", 5), ("10Y", 10)]:
        start = max_date - pd.DateOffset(years=years)
        buttons.append(
            dict(
                label=label,
                method="relayout",
                args=[{"xaxis.range": [start, max_date], "xaxis2.range": [start, max_date]}],
            )
        )
    buttons.append(
        dict(
            label="All",
            method="relayout",
            args=[{"xaxis.autorange": True, "xaxis2.autorange": True}],
        )
    )
    return buttons


def build_dashboard(
    stock_df: pd.DataFrame,
    events_df: pd.DataFrame,
) -> tuple[go.Figure, dict[str, Any]]:
    """Build the full synchronized two-row dashboard figure."""
    max_date = stock_df["Date"].max()

    fig = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        row_heights=[0.72, 0.28],
        vertical_spacing=0.04,
        subplot_titles=("TTWO Adjusted Close vs. GTA Franchise Events", "Event Timeline"),
    )

    # Stock line
    fig.add_trace(
        go.Scatter(
            x=stock_df["Date"],
            y=stock_df["Adj Close"],
            mode="lines",
            name="TTWO Adj Close",
            line=dict(color=STOCK_LINE_COLOR, width=2.5),
            hovertemplate="%{x|%Y-%m-%d}<br>Price: $%{y:.2f}<extra></extra>",
            legendgroup="stock",
        ),
        row=1,
        col=1,
    )

    trace_meta: dict[str, Any] = {
        "stock_trace": 0,
        "categories": {},
        "event_map": {},
        "highlight_traces": [],
    }

    trace_idx = 1

    # Event markers on stock chart — one trace per category
    for category in EventCategory:
        cat_val = category.value
        subset = events_df[events_df["Category"] == cat_val]
        if subset.empty:
            continue

        style = CATEGORY_STYLE[cat_val]
        x_vals = subset["stock_date"].tolist()
        y_vals = subset["price_on_day"].tolist()
        sizes = (subset["Importance"] * 3 + 8).tolist()
        customdata = subset[["event_id", "Title"]].values.tolist()
        hover_texts = subset["hover_text"].tolist()

        fig.add_trace(
            go.Scatter(
                x=x_vals,
                y=y_vals,
                mode="markers",
                name=cat_val,
                marker=dict(
                    symbol=style["symbol"],
                    size=sizes,
                    color=style["color"],
                    line=dict(
                        width=2 if cat_val == EventCategory.DELAY.value else 1,
                        color="#FFFFFF" if cat_val == EventCategory.DELAY.value else "#111111",
                    ),
                ),
                text=hover_texts,
                hovertemplate="%{text}<extra></extra>",
                customdata=customdata,
                legendgroup=cat_val,
                showlegend=True,
            ),
            row=1,
            col=1,
        )

        stock_trace_indices = [trace_idx]
        trace_idx += 1

        # Timeline strip — same category
        fig.add_trace(
            go.Scatter(
                x=subset["Date"],
                y=[0] * len(subset),
                mode="markers",
                name=cat_val,
                marker=dict(
                    symbol="circle",
                    size=(subset["Importance"] * 2 + 6).tolist(),
                    color=style["color"],
                    line=dict(width=0.5, color="#555555"),
                ),
                text=subset.apply(
                    lambda r: (
                        f"<b>{r['Title']}</b><br>"
                        f"Date: {pd.Timestamp(r['Date']).strftime('%Y-%m-%d')}<br>"
                        f"Category: {r['Category']}<br>"
                        f"Importance: {r['Importance']}/5<br>"
                        f"{r['Description']}"
                    ),
                    axis=1,
                ).tolist(),
                hovertemplate="%{text}<extra></extra>",
                customdata=subset["event_id"].tolist(),
                legendgroup=cat_val,
                showlegend=False,
            ),
            row=2,
            col=1,
        )

        timeline_trace_idx = trace_idx
        trace_idx += 1

        trace_meta["categories"][cat_val] = {
            "stock_trace": stock_trace_indices[0],
            "timeline_trace": timeline_trace_idx,
        }

        for i, eid in enumerate(subset["event_id"].tolist()):
            trace_meta["event_map"][int(eid)] = {
                "stock_trace": stock_trace_indices[0],
                "stock_point": i,
                "timeline_trace": timeline_trace_idx,
                "timeline_point": i,
                "title": subset.iloc[i]["Title"],
            }

    # Era shading
    _add_era_regions(fig, max_date)

    # Layout
    fig.update_layout(
        template="plotly_dark",
        paper_bgcolor=PAPER_BG,
        plot_bgcolor=PLOT_BG,
        font=FONT,
        hovermode="x unified",
        height=900,
        margin=dict(l=60, r=40, t=80, b=60),
        legend=dict(
            orientation="h",
            yanchor="bottom",
            y=1.02,
            xanchor="right",
            x=1,
            bgcolor="rgba(0,0,0,0.5)",
        ),
        uirevision="constant",
        updatemenus=[
            dict(
                type="buttons",
                direction="left",
                x=0.0,
                y=1.12,
                buttons=_range_buttons(max_date),
                bgcolor="#222222",
                bordercolor="#444444",
                font=dict(color="#E0E0E0", size=11),
            )
        ],
    )

    for row in (1, 2):
        fig.update_xaxes(
            gridcolor=GRID_COLOR,
            showgrid=True,
            showspikes=True,
            spikemode="across",
            spikesnap="cursor",
            spikethickness=1,
            spikecolor="#666666",
            row=row,
            col=1,
        )
        fig.update_yaxes(gridcolor=GRID_COLOR, showgrid=True, row=row, col=1)

    fig.update_yaxes(title_text="Adj Close ($)", row=1, col=1)
    fig.update_yaxes(
        title_text="",
        showticklabels=False,
        range=[-1, 1],
        row=2,
        col=1,
    )
    fig.update_xaxes(rangeslider=dict(visible=True, bgcolor="#1a1a1a", thickness=0.05), row=2, col=1)

    return fig, trace_meta


# Backward-compatible aliases required by plan
def build_stock_chart(stock_df: pd.DataFrame, events_df: pd.DataFrame) -> go.Figure:
    fig, _ = build_dashboard(stock_df, events_df)
    return fig


def build_timeline(stock_df: pd.DataFrame, events_df: pd.DataFrame) -> go.Figure:
    fig, _ = build_dashboard(stock_df, events_df)
    return fig


# ---------------------------------------------------------------------------
# HTML export with sidebar & click interactivity
# ---------------------------------------------------------------------------


def export_html(
    fig: go.Figure,
    events_df: pd.DataFrame,
    trace_meta: dict[str, Any],
    trading_days: int = 0,
    output_path: str = OUTPUT_HTML,
) -> None:
    """Export self-contained HTML with sidebar filters and click-to-highlight."""
    plotly_div = StringIO()
    fig.write_html(
        plotly_div,
        include_plotlyjs="inline",
        div_id="ttwo-plot",
        config=dict(
            scrollZoom=True,
            displayModeBar=True,
            modeBarButtonsToAdd=["drawline", "drawopenpath", "eraseshape"],
        ),
        full_html=False,
    )
    plotly_content = plotly_div.getvalue()

    meta_json = json.dumps(trace_meta)
    filter_json = json.dumps(SIDEBAR_FILTERS)
    category_colors = json.dumps({k: v["color"] for k, v in CATEGORY_STYLE.items()})

    sidebar_html = """
    <aside class="sidebar">
      <h2>TTWO / GTA</h2>
      <p class="subtitle">Event Filters</p>
      <label><input type="checkbox" id="filter-releases" checked> Show Releases</label>
      <label><input type="checkbox" id="filter-updates" checked> Show GTA Online Updates</label>
      <label><input type="checkbox" id="filter-earnings" checked> Show Earnings</label>
      <label><input type="checkbox" id="filter-trailers" checked> Show Trailers</label>
      <label><input type="checkbox" id="filter-corporate" checked> Show Corporate Events</label>
      <label><input type="checkbox" id="filter-gtaplus" checked> Show GTA+</label>
      <label><input type="checkbox" id="filter-delays" checked> Show Delays</label>
      <hr>
      <p class="hint">Click a timeline dot to highlight the corresponding stock marker. Double-click to reset.</p>
      <div class="stats">
        <p><b>Events:</b> {event_count}</p>
        <p><b>Trading days:</b> {trading_days}</p>
        <p><b>Ticker:</b> TTWO</p>
      </div>
      <hr>
      <p class="disclaimer"><b>Disclaimer:</b> For fun and education only. Not financial advice. Correlation does not imply causation.</p>
    </aside>
    """.format(
        event_count=len(events_df),
        trading_days=trading_days,
    )

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>TTWO / GTA Interactive Timeline</title>
  <style>
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{
      background: #111111;
      color: #E0E0E0;
      font-family: Arial, Helvetica, sans-serif;
      display: flex;
      min-height: 100vh;
    }}
    .sidebar {{
      width: 240px;
      min-width: 240px;
      background: #1a1a1a;
      padding: 24px 18px;
      border-right: 1px solid #333;
      position: fixed;
      top: 0; left: 0; bottom: 0;
      overflow-y: auto;
      z-index: 100;
    }}
    .sidebar h2 {{
      font-size: 18px;
      color: #00E5FF;
      margin-bottom: 4px;
      letter-spacing: 0.5px;
    }}
    .sidebar .subtitle {{
      font-size: 12px;
      color: #888;
      margin-bottom: 18px;
      text-transform: uppercase;
      letter-spacing: 1px;
    }}
    .sidebar label {{
      display: block;
      padding: 7px 0;
      font-size: 13px;
      cursor: pointer;
      user-select: none;
    }}
    .sidebar label:hover {{ color: #00E5FF; }}
    .sidebar input {{ margin-right: 8px; accent-color: #00E5FF; }}
    .sidebar hr {{ border: none; border-top: 1px solid #333; margin: 16px 0; }}
    .sidebar .hint {{ font-size: 11px; color: #777; line-height: 1.5; }}
    .sidebar .stats {{ margin-top: 16px; font-size: 12px; color: #999; }}
    .sidebar .stats p {{ margin: 4px 0; }}
    .sidebar .disclaimer {{ font-size: 10px; color: #666; line-height: 1.4; margin-top: 8px; }}
    .main {{
      margin-left: 240px;
      flex: 1;
      padding: 12px 16px;
      width: calc(100% - 240px);
    }}
    #ttwo-plot {{ width: 100%; }}
  </style>
</head>
<body>
  {sidebar_html}
  <div class="main">
    {plotly_content}
  </div>
  <script>
    const TRACE_META = {meta_json};
    const SIDEBAR_FILTERS = {filter_json};
    const CATEGORY_COLORS = {category_colors};

    let highlightAnnotation = null;
    let originalSizes = {{}};

    function getPlotDiv() {{
      return document.getElementById('ttwo-plot');
    }}

    function setCategoryVisibility(categories, visible) {{
      const gd = getPlotDiv();
      if (!gd || !gd.data) return;
      categories.forEach(cat => {{
        const info = TRACE_META.categories[cat];
        if (!info) return;
        Plotly.restyle(gd, {{visible: visible}}, [info.stock_trace]);
        Plotly.restyle(gd, {{visible: visible}}, [info.timeline_trace]);
      }});
    }}

    function bindFilters() {{
      const mapping = {{
        'filter-releases': SIDEBAR_FILTERS.releases,
        'filter-updates': SIDEBAR_FILTERS.updates,
        'filter-earnings': SIDEBAR_FILTERS.earnings,
        'filter-trailers': SIDEBAR_FILTERS.trailers,
        'filter-corporate': SIDEBAR_FILTERS.corporate,
        'filter-gtaplus': SIDEBAR_FILTERS.gtaplus,
        'filter-delays': SIDEBAR_FILTERS.delays,
      }};
      Object.entries(mapping).forEach(([id, cats]) => {{
        const el = document.getElementById(id);
        if (!el) return;
        el.addEventListener('change', () => setCategoryVisibility(cats, el.checked));
      }});
    }}

    function highlightEvent(eventId) {{
      const gd = getPlotDiv();
      const info = TRACE_META.event_map[eventId];
      if (!info || !gd) return;

      // Enlarge marker on stock chart
      const stockTrace = gd.data[info.stock_trace];
      if (!originalSizes[info.stock_trace]) {{
        originalSizes[info.stock_trace] = [...stockTrace.marker.size];
      }}
      const sizes = [...originalSizes[info.stock_trace]];
      const baseSize = sizes[info.stock_point];
      sizes[info.stock_point] = baseSize * 2.2;
      Plotly.restyle(gd, {{'marker.size': [sizes]}}, [info.stock_trace]);

      // Add annotation
      const x = stockTrace.x[info.stock_point];
      const y = stockTrace.y[info.stock_point];
      if (highlightAnnotation) {{
        Plotly.relayout(gd, {{annotations: []}});
      }}
      highlightAnnotation = {{
        x: x, y: y,
        text: '<b>' + info.title + '</b>',
        showarrow: true,
        arrowhead: 2,
        arrowcolor: '#00E5FF',
        font: {{color: '#FFFFFF', size: 13}},
        bgcolor: 'rgba(0,0,0,0.7)',
        bordercolor: '#00E5FF',
        borderwidth: 1,
        ax: 0, ay: -50,
      }};
      Plotly.relayout(gd, {{annotations: [highlightAnnotation]}});

      // Scroll/zoom to event region
      const pad = 90 * 24 * 60 * 60 * 1000;
      const xDate = new Date(x);
      Plotly.relayout(gd, {{
        'xaxis.range': [new Date(xDate - pad), new Date(xDate.getTime() + pad)],
        'xaxis2.range': [new Date(xDate - pad), new Date(xDate.getTime() + pad)],
      }});
    }}

    function resetHighlight() {{
      const gd = getPlotDiv();
      if (!gd) return;
      Object.entries(originalSizes).forEach(([traceIdx, sizes]) => {{
        Plotly.restyle(gd, {{'marker.size': [sizes]}}, [parseInt(traceIdx)]);
      }});
      originalSizes = {{}};
      if (highlightAnnotation) {{
        Plotly.relayout(gd, {{annotations: []}});
        highlightAnnotation = null;
      }}
    }}

    function bindClick() {{
      const gd = getPlotDiv();
      if (!gd) return;
      gd.on('plotly_click', function(data) {{
        const pt = data.points[0];
        if (!pt) return;
        // Timeline row is yaxis2 (curveNumber for timeline traces)
        const eventId = pt.customdata;
        if (eventId !== undefined && eventId !== null) {{
          highlightEvent(typeof eventId === 'object' ? eventId[0] : eventId);
        }}
      }});
      gd.on('plotly_doubleclick', resetHighlight);
    }}

    document.addEventListener('DOMContentLoaded', function() {{
      bindFilters();
      // Wait for plotly to finish rendering
      setTimeout(bindClick, 500);
    }});
  </script>
</body>
</html>"""

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html)

    print(f"Dashboard written to {output_path}")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main() -> None:
    """Run the full pipeline."""
    print("Downloading TTWO stock data...")
    stock_df = download_stock()
    print(f"  {len(stock_df)} trading days ({stock_df['Date'].min().date()} to {stock_df['Date'].max().date()})")

    print("Downloading earnings dates...")
    earnings_df = download_earnings()

    print("Building event database...")
    events_df = build_gta_events(earnings_df)
    print(f"  {len(events_df)} total events")

    print("Calculating event analytics...")
    events_df = calculate_metrics(stock_df, events_df)

    print("Building dashboard...")
    fig, trace_meta = build_dashboard(stock_df, events_df)

    print("Exporting HTML...")
    export_html(fig, events_df, trace_meta, trading_days=len(stock_df))

    print("Done.")


if __name__ == "__main__":
    main()
