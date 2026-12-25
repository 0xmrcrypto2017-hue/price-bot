#!/usr/bin/env python3
"""
Telegram Market Price Auto-Poster (Persian)
Runs on GitHub Actions every 12 hours (09:00 & 21:00 Iran/Tehran Time)
with zero hardcoded secrets.

Required environment variables (except in --dry-run mode):
  - TELEGRAM_BOT_TOKEN
  - TELEGRAM_CHAT_ID
"""

from __future__ import annotations

import argparse
import html
import logging
import os
import re
import sys
import time
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

import requests

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

REQUEST_TIMEOUT = 12
MAX_RETRIES = 2
RETRY_BACKOFF_SECONDS = 1.5

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)

MAJOR_COINS = [
    {"symbol": "BTC", "name": "بیت‌کوین", "cg_id": "bitcoin", "binance": "BTCUSDT"},
    {"symbol": "ETH", "name": "اتریوم", "cg_id": "ethereum", "binance": "ETHUSDT"},
    {"symbol": "SOL", "name": "سولانا", "cg_id": "solana", "binance": "SOLUSDT"},
    {"symbol": "DOGE", "name": "دوج‌کوین", "cg_id": "dogecoin", "binance": "DOGEUSDT"},
    {"symbol": "XRP", "name": "ریپل", "cg_id": "ripple", "binance": "XRPUSDT"},
    {"symbol": "TON", "name": "تون‌کوین", "cg_id": "the-open-network", "binance": "TONUSDT"},
    {"symbol": "SUI", "name": "سویی", "cg_id": "sui", "binance": "SUIUSDT"},
    {"symbol": "AVAX", "name": "آوالانچ", "cg_id": "avalanche-2", "binance": "AVAXUSDT"},
    {"symbol": "FLOKI", "name": "فلوکی", "cg_id": "floki", "binance": "FLOKIUSDT"},
    {"symbol": "NEAR", "name": "نیر", "cg_id": "near", "binance": "NEARUSDT"},
    {"symbol": "LINK", "name": "چین‌لینک", "cg_id": "chainlink", "binance": "LINKUSDT"},
]

US_INDICES = [
    {"symbol": "^IXIC", "label": "NASDAQ", "name": "نزدک"},
    {"symbol": "^DJI", "label": "Dow Jones", "name": "داو جونز"},
]

BINANCE_ENDPOINTS = [
    "https://data-api.binance.vision/api/v3/ticker/24hr",
    "https://api.binance.com/api/v3/ticker/24hr",
]

MIN_GAINER_VOLUME_USD = 5_000_000.0
MIN_GAINER_CHANGE_PCT = 20.0
MAX_GAINERS_SHOWN = 12

LEVERAGED_SUFFIXES = ("UP", "DOWN", "BULL", "BEAR")
STABLECOIN_BASES = {
    "USDT", "USDC", "BUSD", "FDUSD", "TUSD", "USDP", "DAI", "USDD",
    "EUR", "EURI", "AEUR", "GBP", "BRL", "TRY", "RUB", "JPY", "USD1",
    "BFUSD", "RWUSD", "USTC",
}

TEHRAN_TZ = ZoneInfo("Asia/Tehran")

PERSIAN_MONTHS = {
    1: "ژانویه",
    2: "فوریه",
    3: "مارس",
    4: "آوریل",
    5: "می",
    6: "ژوئن",
    7: "ژوئیه",
    8: "آگوست",
    9: "سپتامبر",
    10: "اکتبر",
    11: "نوامبر",
    12: "دسامبر",
}

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("price-bot")


# ---------------------------------------------------------------------------
# HTTP helper with timeout & retry
# ---------------------------------------------------------------------------

def make_session() -> requests.Session:
    session = requests.Session()
    session.headers.update({
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
    })
    return session


def get_json(
    session: requests.Session,
    url: str,
    params: dict[str, Any] | None = None,
    timeout: int = REQUEST_TIMEOUT,
    retries: int = MAX_RETRIES,
) -> Any:
    """GET JSON with timeout, exponential backoff, and clean error reporting."""
    last_err: Exception | None = None
    for attempt in range(retries + 1):
        try:
            resp = session.get(url, params=params, timeout=timeout)
            resp.raise_for_status()
            return resp.json()
        except Exception as exc:
            last_err = exc
            if attempt < retries:
                sleep_s = RETRY_BACKOFF_SECONDS * (2 ** attempt)
                logger.warning(
                    "Request failed (%s) [%d/%d]: %s — retrying in %.1fs",
                    url,
                    attempt + 1,
                    retries + 1,
                    exc,
                    sleep_s,
                )
                time.sleep(sleep_s)
    raise RuntimeError(f"Failed to fetch {url}: {last_err}")


def to_float(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "").replace("٬", "").replace(" ", "")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------

def fmt_usd(price: float) -> str:
    """
    Format USD prices with dynamic precision so micro-priced coins
    like FLOKI never display as $0.00:
      - < $0.0001  -> 8 decimals
      - < $0.01    -> 6 decimals
      - < $1       -> 4 decimals
      - >= $1      -> 2 decimals
    """
    abs_p = abs(price)
    if abs_p < 0.0001:
        return f"${price:,.8f}"
    if abs_p < 0.01:
        return f"${price:,.6f}"
    if abs_p < 1:
        return f"${price:,.4f}"
    return f"${price:,.2f}"


def fmt_index(value: float) -> str:
    return f"{value:,.2f}"


def fmt_toman(amount: float) -> str:
    return f"{round(amount):,} تومان"


def fmt_change(pct: float | None) -> str:
    if pct is None:
        return "نامشخص"
    if pct > 0:
        return f"+{pct:.2f}% 🟢"
    if pct < 0:
        return f"{pct:.2f}% 🔴"
    return "0.00% ⚪"


def tehran_timestamp() -> str:
    now = datetime.now(timezone.utc).astimezone(TEHRAN_TZ)
    month_name = PERSIAN_MONTHS[now.month]
    return f"{now.day} {month_name} {now.year} — ساعت {now:%H:%M} به وقت تهران"


# ---------------------------------------------------------------------------
# Market Data Fetchers
# ---------------------------------------------------------------------------

def fetch_binance_tickers(session: requests.Session) -> list[dict[str, Any]]:
    """Fetch all 24h spot tickers from Binance public API (mirror-safe)."""
    last_err: Exception | None = None
    for endpoint in BINANCE_ENDPOINTS:
        try:
            data = get_json(session, endpoint, timeout=15, retries=1)
            if isinstance(data, list) and len(data) > 0:
                return data
        except Exception as exc:
            last_err = exc
            logger.warning("Binance endpoint failed (%s): %s", endpoint, exc)
    raise RuntimeError(f"All Binance endpoints failed: {last_err}")


def fetch_major_crypto(
    session: requests.Session,
    binance_cache: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], str]:
    """Fetch the 11 configured coins from CoinGecko with Binance fallback."""
    # Primary: CoinGecko
    try:
        ids = ",".join(c["cg_id"] for c in MAJOR_COINS)
        data = get_json(
            session,
            "https://api.coingecko.com/api/v3/coins/markets",
            params={
                "vs_currency": "usd",
                "ids": ids,
                "order": "market_cap_desc",
                "per_page": 30,
                "page": 1,
                "sparkline": "false",
                "price_change_percentage": "24h",
            },
        )
        by_id = {item["id"]: item for item in data if isinstance(item, dict) and "id" in item}
        results = []
        for coin in MAJOR_COINS:
            row = by_id.get(coin["cg_id"])
            if not row:
                continue
            price = to_float(row.get("current_price"))
            change = to_float(row.get("price_change_percentage_24h"))
            if price is not None:
                results.append({
                    "symbol": coin["symbol"],
                    "name": coin["name"],
                    "price": price,
                    "change_24h": change,
                })
        if len(results) >= len(MAJOR_COINS) - 1:
            return results, "CoinGecko"
    except Exception as exc:
        logger.warning("CoinGecko major crypto fetch failed: %s", exc)

    # Fallback: Binance 24hr ticker
    try:
        tickers = binance_cache if binance_cache is not None else fetch_binance_tickers(session)
        by_symbol = {t["symbol"]: t for t in tickers if isinstance(t, dict) and "symbol" in t}
        results = []
        for coin in MAJOR_COINS:
            row = by_symbol.get(coin["binance"])
            if not row:
                continue
            price = to_float(row.get("lastPrice"))
            change = to_float(row.get("priceChangePercent"))
            if price is not None:
                results.append({
                    "symbol": coin["symbol"],
                    "name": coin["name"],
                    "price": price,
                    "change_24h": change,
                })
        if results:
            return results, "Binance"
    except Exception as exc:
        logger.warning("Binance major crypto fallback failed: %s", exc)

    return [], "unavailable"


def fetch_yahoo_quote(
    session: requests.Session,
    symbol: str,
) -> tuple[float | None, float | None]:
    """
    Fetch price and daily % change from Yahoo Finance public chart API.
    Handles weekends/holidays cleanly by using the last two valid daily closes
    rather than 5-day chartPreviousClose.
    """
    encoded = quote(symbol, safe="")
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{encoded}"
    data = get_json(session, url, params={"interval": "1d", "range": "5d"}, retries=1)

    chart = data.get("chart", {}) if isinstance(data, dict) else {}
    results = chart.get("result") or []
    if not results:
        raise RuntimeError(f"Empty Yahoo Finance result for {symbol}")

    entry = results[0]
    meta = entry.get("meta", {}) if isinstance(entry, dict) else {}

    # Extract non-null daily closes
    raw_closes = (
        entry.get("indicators", {})
        .get("quote", [{}])[0]
        .get("close", [])
    )
    valid_closes = [c for c in (to_float(v) for v in raw_closes) if c is not None and c > 0]

    price = to_float(meta.get("regularMarketPrice"))
    if price is None and valid_closes:
        price = valid_closes[-1]
    if price is None or price <= 0:
        return None, None

    prev_close: float | None = None
    # Prefer the previous session close from valid daily closes for range=5d
    if len(valid_closes) >= 2:
        prev_close = valid_closes[-2]
    else:
        meta_prev = to_float(meta.get("previousClose")) or to_float(meta.get("chartPreviousClose"))
        if meta_prev and meta_prev > 0:
            prev_close = meta_prev

    change_pct: float | None = None
    if prev_close and prev_close > 0:
        change_pct = ((price - prev_close) / prev_close) * 100.0

    return price, change_pct


def fetch_us_indices(session: requests.Session) -> tuple[list[dict[str, Any]], str]:
    """Fetch NASDAQ (^IXIC) and Dow Jones (^DJI) from Yahoo Finance."""
    results: list[dict[str, Any]] = []
    any_ok = False
    for idx in US_INDICES:
        try:
            price, change_pct = fetch_yahoo_quote(session, idx["symbol"])
            if price is not None:
                any_ok = True
            results.append({
                "label": idx["label"],
                "name": idx["name"],
                "price": price,
                "change_pct": change_pct,
            })
        except Exception as exc:
            logger.warning("Yahoo Finance fetch failed for %s: %s", idx["symbol"], exc)
            results.append({
                "label": idx["label"],
                "name": idx["name"],
                "price": None,
                "change_pct": None,
            })

    return results, ("Yahoo Finance" if any_ok else "unavailable")


def fetch_gold_xau(
    session: requests.Session,
    binance_cache: list[dict[str, Any]] | None = None,
) -> tuple[float | None, float | None, str]:
    """
    Fetch global gold ounce (XAU/USD) from gold-api.com,
    falling back to Yahoo Finance GC=F and then Binance PAXGUSDT.
    """
    # 1) Primary: gold-api.com
    try:
        data = get_json(session, "https://api.gold-api.com/price/XAU")
        price = to_float(data.get("price"))
        if price and price > 0:
            return price, None, "Gold-API"
    except Exception as exc:
        logger.warning("gold-api.com XAU fetch failed: %s", exc)

    # 2) Fallback 1: Yahoo Finance Gold Futures (GC=F)
    try:
        price, change_pct = fetch_yahoo_quote(session, "GC=F")
        if price and price > 0:
            return price, change_pct, "Yahoo GC=F (جایگزین)"
    except Exception as exc:
        logger.warning("Yahoo GC=F fallback failed: %s", exc)

    # 3) Fallback 2: Binance PAXGUSDT
    try:
        if binance_cache is not None:
            for item in binance_cache:
                if item.get("symbol") == "PAXGUSDT":
                    price = to_float(item.get("lastPrice"))
                    change = to_float(item.get("priceChangePercent"))
                    if price and price > 0:
                        return price, change, "Binance PAXG (جایگزین)"
        for endpoint in BINANCE_ENDPOINTS:
            try:
                data = get_json(session, endpoint, params={"symbol": "PAXGUSDT"}, timeout=10, retries=1)
                price = to_float(data.get("lastPrice"))
                change = to_float(data.get("priceChangePercent"))
                if price and price > 0:
                    return price, change, "Binance PAXG (جایگزین)"
            except Exception:
                continue
    except Exception as exc:
        logger.warning("Binance PAXGUSDT fallback failed: %s", exc)

    return None, None, "unavailable"


def fetch_usdt_toman(session: requests.Session) -> tuple[float | None, str]:
    """Fetch live USDT/Toman from Nobitex with Wallex and Bitpin fallbacks."""
    # 1) Nobitex v3 orderbook (returns Rials)
    try:
        data = get_json(session, "https://api.nobitex.ir/v3/orderbook/USDTIRT", retries=1)
        last_price = to_float(data.get("lastTradePrice"))
        if last_price and last_price > 100_000:
            return last_price / 10.0, "نوبیتکس"
    except Exception as exc:
        logger.warning("Nobitex v3 orderbook failed: %s", exc)

    # 2) Nobitex market/stats (returns Rials)
    try:
        data = get_json(
            session,
            "https://api.nobitex.ir/market/stats",
            params={"srcCurrency": "usdt", "dstCurrency": "rls"},
            retries=1,
        )
        stats = data.get("stats", {})
        pair = stats.get("usdt-rls", {})
        latest = to_float(pair.get("latest"))
        if latest and latest > 100_000:
            return latest / 10.0, "نوبیتکس"
    except Exception as exc:
        logger.warning("Nobitex market/stats failed: %s", exc)

    # 3) Wallex public markets (returns Toman directly for USDTTMN)
    try:
        data = get_json(session, "https://api.wallex.ir/v1/markets", retries=1)
        symbols = data.get("result", {}).get("symbols", {})
        usdt = symbols.get("USDTTMN", {})
        last_price = to_float(usdt.get("stats", {}).get("lastPrice"))
        if last_price and last_price > 10_000:
            return last_price, "والکس"
    except Exception as exc:
        logger.warning("Wallex USDT/TMN fallback failed: %s", exc)

    # 4) Bitpin public tickers/markets (returns Toman for USDT_IRT)
    try:
        data = get_json(session, "https://api.bitpin.market/v1/mkt/tickers/", retries=1)
        if isinstance(data, list):
            for item in data:
                if item.get("symbol") == "USDT_IRT":
                    price = to_float(item.get("price"))
                    if price and price > 10_000:
                        return price, "بیت‌پین"
    except Exception as exc:
        logger.warning("Bitpin market tickers fallback failed: %s", exc)

    try:
        data = get_json(session, "https://api.bitpin.ir/v1/mkt/markets/", retries=1)
        results = data.get("results", []) if isinstance(data, dict) else []
        for item in results:
            if item.get("code") == "USDT_IRT":
                price = to_float(item.get("price"))
                if price and price > 10_000:
                    return price, "بیت‌پین"
    except Exception as exc:
        logger.warning("Bitpin markets fallback failed: %s", exc)

    return None, "unavailable"


def fetch_usd_toman(session: requests.Session) -> tuple[float | None, str]:
    """Fetch Iran free-market USD/Toman from public TGJU endpoints."""
    # 1) TGJU ajax.json (price_dollar_rl in Rial -> divide by 10 for Toman)
    try:
        data = get_json(session, "https://call1.tgju.org/ajax.json", timeout=12, retries=1)
        current = data.get("current", {}) if isinstance(data, dict) else {}
        dollar = current.get("price_dollar_rl", {})
        rial = to_float(dollar.get("p"))
        if rial and rial > 100_000:
            return rial / 10.0, "TGJU"
    except Exception as exc:
        logger.warning("TGJU ajax.json failed: %s", exc)

    # 2) TGJU widget tmp endpoint
    try:
        data = get_json(
            session,
            "https://api.tgju.org/v1/widget/tmp",
            params={"keys": "price_dollar_rl"},
            timeout=12,
            retries=1,
        )
        if isinstance(data, dict):
            indicators = data.get("response", {}).get("indicators", [])
            for item in indicators:
                if item.get("name") == "price_dollar_rl" or item.get("key") == "price_dollar_rl":
                    rial = to_float(item.get("p") or item.get("price"))
                    if rial and rial > 100_000:
                        return rial / 10.0, "TGJU"
            direct = data.get("current", {}).get("price_dollar_rl", {})
            rial = to_float(direct.get("p"))
            if rial and rial > 100_000:
                return rial / 10.0, "TGJU"
    except Exception as exc:
        logger.warning("TGJU widget endpoint failed: %s", exc)

    return None, "unavailable"


def is_excluded_symbol(base: str) -> bool:
    if base in STABLECOIN_BASES:
        return True
    for suffix in LEVERAGED_SUFFIXES:
        if base.endswith(suffix) and len(base) > len(suffix):
            return True
    return False


def fetch_top_gainers(
    session: requests.Session,
    binance_cache: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], str]:
    """
    Return liquid USDT spot pairs strictly > +20.0% in 24h (max 12),
    sorted descending by 24h percentage change.
    """
    # Primary: Binance spot 24hr tickers
    try:
        tickers = binance_cache if binance_cache is not None else fetch_binance_tickers(session)
        candidates: list[dict[str, Any]] = []
        for t in tickers:
            symbol = str(t.get("symbol", ""))
            if not symbol.endswith("USDT"):
                continue
            base = symbol[:-4]
            if not base or is_excluded_symbol(base):
                continue
            if not re.fullmatch(r"[A-Z0-9]+", base):
                continue

            pct = to_float(t.get("priceChangePercent"))
            quote_vol = to_float(t.get("quoteVolume"))
            last_price = to_float(t.get("lastPrice"))

            if (
                pct is None
                or quote_vol is None
                or last_price is None
                or last_price <= 0
                or quote_vol < MIN_GAINER_VOLUME_USD
                or pct <= MIN_GAINER_CHANGE_PCT
            ):
                continue

            candidates.append({
                "symbol": base,
                "price": last_price,
                "change_24h": pct,
                "volume": quote_vol,
            })

        candidates.sort(key=lambda x: x["change_24h"], reverse=True)
        return candidates[:MAX_GAINERS_SHOWN], "Binance"
    except Exception as exc:
        logger.warning("Binance top gainers fetch failed: %s", exc)

    # Fallback: CoinGecko top-250 by volume
    try:
        data = get_json(
            session,
            "https://api.coingecko.com/api/v3/coins/markets",
            params={
                "vs_currency": "usd",
                "order": "volume_desc",
                "per_page": 250,
                "page": 1,
                "sparkline": "false",
                "price_change_percentage": "24h",
            },
        )
        candidates = []
        for row in data:
            if not isinstance(row, dict):
                continue
            sym = str(row.get("symbol", "")).upper()
            if not sym or is_excluded_symbol(sym):
                continue
            pct = to_float(row.get("price_change_percentage_24h"))
            vol = to_float(row.get("total_volume"))
            price = to_float(row.get("current_price"))
            if (
                pct is None
                or vol is None
                or price is None
                or price <= 0
                or vol < MIN_GAINER_VOLUME_USD
                or pct <= MIN_GAINER_CHANGE_PCT
            ):
                continue
            candidates.append({
                "symbol": sym,
                "price": price,
                "change_24h": pct,
                "volume": vol,
            })

        candidates.sort(key=lambda x: x["change_24h"], reverse=True)
        return candidates[:MAX_GAINERS_SHOWN], "CoinGecko"
    except Exception as exc:
        logger.warning("CoinGecko top gainers fallback failed: %s", exc)

    return [], "unavailable"


# ---------------------------------------------------------------------------
# Message Builder (Telegram HTML)
# ---------------------------------------------------------------------------

def build_message(
    majors: list[dict[str, Any]],
    majors_src: str,
    indices: list[dict[str, Any]],
    indices_src: str,
    gold_price: float | None,
    gold_change: float | None,
    gold_src: str,
    usd_toman: float | None,
    usd_src: str,
    usdt_toman: float | None,
    usdt_src: str,
    gainers: list[dict[str, Any]],
    gainers_src: str,
) -> str:
    lines: list[str] = []

    lines.append("📊 <b>گزارش بازارهای مالی</b>")
    lines.append(f"🕒 {html.escape(tehran_timestamp())}")
    lines.append("━━━━━━━━━━━━━━━━━━")

    # 1. Major Crypto (11 coins)
    lines.append("🪙 <b>ارزهای دیجیتال (تغییرات ۲۴ ساعته)</b>")
    if majors:
        for coin in majors:
            sym = html.escape(coin["symbol"])
            name = html.escape(coin["name"])
            price_s = fmt_usd(coin["price"])
            chg_s = fmt_change(coin["change_24h"])
            lines.append(f"• <b>{sym}</b> ({name}): <code>{price_s}</code>  |  {chg_s}")
    else:
        lines.append("• در حال حاضر در دسترس نیست")

    lines.append("")

    # 2. US Stock Indices
    lines.append("🇺🇸 <b>شاخص‌های بورس آمریکا (تغییرات روزانه)</b>")
    for idx in indices:
        name = html.escape(idx["name"])
        label = html.escape(idx["label"])
        if idx["price"] is not None:
            price_s = fmt_index(idx["price"])
            chg_s = fmt_change(idx["change_pct"])
            lines.append(f"• <b>{name}</b> ({label}): <code>{price_s}</code>  |  {chg_s}")
        else:
            lines.append(f"• <b>{name}</b> ({label}): در دسترس نیست")

    lines.append("")

    # 3. Global Gold Ounce
    lines.append("🥇 <b>انس جهانی طلا (XAU/USD)</b>")
    if gold_price is not None:
        gold_line = f"• <b>XAU/USD</b>: <code>{fmt_usd(gold_price)}</code>"
        if gold_change is not None:
            gold_line += f"  |  {fmt_change(gold_change)}"
        if "جایگزین" in gold_src:
            gold_line += f"  <i>({html.escape(gold_src)})</i>"
        lines.append(gold_line)
    else:
        lines.append("• در حال حاضر در دسترس نیست")

    lines.append("")

    # 4. Iran Dollar & Tether
    lines.append("🇮🇷 <b>بازار ارز ایران (تومان)</b>")
    if usd_toman is not None:
        lines.append(f"• <b>دلار آزاد</b>: <code>{fmt_toman(usd_toman)}</code>")
    else:
        lines.append("• <b>دلار آزاد</b>: در دسترس نیست")

    if usdt_toman is not None:
        lines.append(f"• <b>تتر (USDT)</b>: <code>{fmt_toman(usdt_toman)}</code> <i>({html.escape(usdt_src)})</i>")
    else:
        lines.append("• <b>تتر (USDT)</b>: در دسترس نیست")

    lines.append("")

    # 5. Top Gainers > +20%
    lines.append("🚀 <b>ارزهای با رشد بالای ۲۰٪ (۲۴ ساعت گذشته)</b>")
    if gainers_src == "unavailable":
        lines.append("• اطلاعات این بخش در حال حاضر در دسترس نیست.")
    elif not gainers:
        lines.append("• در ۲۴ ساعت گذشته ارز معتبری رشد بالای ۲۰٪ نداشته است.")
    else:
        for g in gainers:
            sym = html.escape(g["symbol"])
            price_s = fmt_usd(g["price"])
            pct = g["change_24h"]
            lines.append(f"• <b>{sym}</b>: <code>{price_s}</code>  |  <b>+{pct:.1f}%</b> 🔥")

    # Footer with sources used
    sources_used = [
        src for src in (majors_src, indices_src, gold_src, usdt_src, usd_src, gainers_src)
        if src != "unavailable"
    ]

    lines.append("━━━━━━━━━━━━━━━━━━")
    if sources_used:
        src_text = "، ".join(dict.fromkeys(sources_used))
        lines.append(f"<i>منابع: {html.escape(src_text)}</i>")
    lines.append("<i>آپدیت خودکار هر ۱۲ ساعت (۹ صبح و ۹ شب به وقت تهران)</i>")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Telegram Sender
# ---------------------------------------------------------------------------

def send_telegram_message(
    session: requests.Session,
    bot_token: str,
    chat_id: str,
    text: str,
) -> None:
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    resp = session.post(url, json=payload, timeout=REQUEST_TIMEOUT)
    if resp.status_code != 200:
        raise RuntimeError(f"Telegram API error HTTP {resp.status_code}: {resp.text}")
    data = resp.json()
    if not data.get("ok"):
        raise RuntimeError(f"Telegram API returned ok=false: {data}")
    logger.info("Message sent successfully to Telegram.")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(description="Telegram Persian market price auto-poster")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Fetch data and print the HTML message without sending to Telegram",
    )
    args = parser.parse_args()

    bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()

    if not args.dry_run and (not bot_token or not chat_id):
        logger.error(
            "Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID environment variables. "
            "Set them in GitHub Secrets or run with --dry-run."
        )
        return 1

    session = make_session()

    # Pre-fetch Binance ticker list once so major fallback, gold fallback, and gainers reuse it
    binance_cache: list[dict[str, Any]] | None = None
    try:
        binance_cache = fetch_binance_tickers(session)
    except Exception as exc:
        logger.warning("Could not pre-fetch Binance 24hr tickers: %s", exc)

    majors, majors_src = fetch_major_crypto(session, binance_cache=binance_cache)
    indices, indices_src = fetch_us_indices(session)
    gold_price, gold_change, gold_src = fetch_gold_xau(session, binance_cache=binance_cache)
    usdt_toman, usdt_src = fetch_usdt_toman(session)
    usd_toman, usd_src = fetch_usd_toman(session)
    gainers, gainers_src = fetch_top_gainers(session, binance_cache=binance_cache)

    message = build_message(
        majors=majors,
        majors_src=majors_src,
        indices=indices,
        indices_src=indices_src,
        gold_price=gold_price,
        gold_change=gold_change,
        gold_src=gold_src,
        usd_toman=usd_toman,
        usd_src=usd_src,
        usdt_toman=usdt_toman,
        usdt_src=usdt_src,
        gainers=gainers,
        gainers_src=gainers_src,
    )

    if args.dry_run:
        print(message)
        return 0

    send_telegram_message(session, bot_token, chat_id, message)
    return 0


if __name__ == "__main__":
    sys.exit(main())
