#!/usr/bin/env python3
# Version: v2.5
"""
Telegram Market Price Auto-Poster (Persian) — v2.5
Runs on GitHub Actions 3 times daily (08:00, 14:00 & 20:00 Iran/Tehran Time)
with zero hardcoded secrets.

Required environment variables (except in --dry-run mode):
  - TELEGRAM_BOT_TOKEN
  - TELEGRAM_CHAT_ID

Optional environment variable:
  - CHANNEL_URL   (Telegram channel invite link or @username URL for MrCrypto footer)
"""

from __future__ import annotations

import argparse
import html
import logging
import math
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
# Version & Configuration
# ---------------------------------------------------------------------------

BOT_VERSION = "v2.5"

# Optional: paste your private Telegram channel invite link here,
# OR set CHANNEL_URL as a GitHub Actions Secret (recommended).
CHANNEL_URL = os.getenv("CHANNEL_URL", "").strip()

# Disabled by default in v2.5 (set env ENABLE_SOLANA_WATCHLIST=1 to re-enable)
ENABLE_SOLANA_WATCHLIST = os.getenv("ENABLE_SOLANA_WATCHLIST", "0") == "1"

REQUEST_TIMEOUT = 12
RUGCHECK_TIMEOUT = 6
MAX_RETRIES = 2
RETRY_BACKOFF_SECONDS = 1.5

TELEGRAM_MAX_MESSAGE_LEN = 3900  # Safety margin under Telegram's 4096-char limit

DIVIDER = "━━━━━━━━━━━━━━━━━━"

# Unicode BiDi controls:
#   - RLM (\u200f) at start of EVERY line keeps Telegram paragraphs RIGHT-aligned (RTL)
#   - LRI..PDI (\u2066...\u2069) wraps prices, percentages & numbers so '$' and '%' never swap
RLM = "\u200f"  # Right-to-Left Mark
LRI = "\u2066"  # Left-to-Right Isolate
PDI = "\u2069"  # Pop Directional Isolate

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

BRENT_OIL_SYMBOL = "BZ=F"

BINANCE_ENDPOINTS = [
    "https://data-api.binance.vision/api/v3/ticker/24hr",
    "https://api.binance.com/api/v3/ticker/24hr",
]

MIN_GAINER_VOLUME_USD = 5_000_000.0
MIN_GAINER_CHANGE_PCT = 20.0
MAX_GAINERS_SHOWN = 10

# Solana Anti-Rug Watchlist Hard Gates
SOLANA_WATCHLIST_LIMIT = 10
SOLANA_MIN_AGE_HOURS = 6.0
SOLANA_MAX_AGE_DAYS = 30.0
SOLANA_MIN_LIQUIDITY_USD = 50_000.0
SOLANA_MIN_VOLUME_USD = 300_000.0
SOLANA_MIN_FDV_USD = 150_000.0
SOLANA_MIN_LIQ_FDV_RATIO = 0.05
SOLANA_MIN_TXNS_24H = 500
SOLANA_MIN_SELLS_24H = 50
SOLANA_MIN_BUY_SELL_RATIO = 0.35
SOLANA_MAX_BUY_SELL_RATIO = 6.0
SOLANA_MIN_CHANGE_1H = -15.0
SOLANA_MIN_CHANGE_6H = -25.0
SOLANA_MIN_HOLDERS = 300
SOLANA_MAX_RUGCHECK_LOOKUPS = 20
SOLANA_RUGCHECK_DANGER_SCORE = 5000      # Raw RugCheck score danger threshold
SOLANA_RUGCHECK_DANGER_NORM = 75         # Normalised 0-100 score danger threshold

SOLANA_EXCLUDED_SYMBOLS = {
    "SOL", "WSOL", "USDC", "USDT", "WBTC", "WETH", "ETH", "BTC",
    "JLP", "JUP", "RAY", "MSOL", "JITOSOL", "BSOL", "INF", "PYTH",
    "ORCA", "BONK", "WIF", "POPCAT", "BOME", "MEW", "PENGU", "TRUMP",
    "FARTCOIN", "PNUT", "PYUSD", "USDH", "UXD", "DAI", "USDS", "CBBTC",
    "TBTC", "EURC", "HNT", "MOBILE", "IOT", "RNDR", "RENDER",
    "KMNO", "DRIFT", "JTO", "W", "TNSR", "IO", "NOS", "SLERF", "MYRO",
}

LEVERAGED_SUFFIXES = ("UP", "DOWN", "BULL", "BEAR")
STABLECOIN_BASES = {
    "USDT", "USDC", "BUSD", "FDUSD", "TUSD", "USDP", "DAI", "USDD",
    "EUR", "EURI", "AEUR", "GBP", "BRL", "TRY", "RUB", "JPY", "USD1",
    "BFUSD", "RWUSD", "USTC",
}

CHAIN_LABELS = {
    "solana": "Solana",
    "bsc": "BSC",
    "binance-smart-chain": "BSC",
    "ethereum": "Ethereum",
    "base": "Base",
    "ton": "TON",
    "the-open-network": "TON",
    "arbitrum": "Arbitrum",
    "arbitrum-one": "Arbitrum",
    "polygon": "Polygon",
    "polygon-pos": "Polygon",
    "avalanche": "Avalanche",
    "optimism": "Optimism",
    "optimistic-ethereum": "Optimism",
    "sui": "Sui",
    "tron": "TRON",
    "aptos": "Aptos",
    "near": "NEAR",
    "fantom": "Fantom",
    "cronos": "Cronos",
    "linea": "Linea",
    "scroll": "Scroll",
    "blast": "Blast",
    "mantle": "Mantle",
    "zksync": "zkSync",
    "hyperliquid": "Hyperliquid",
    "berachain": "Berachain",
    "worldchain": "World Chain",
    "sonic": "Sonic",
    "abstract": "Abstract",
}

NATIVE_L1_NETWORKS = {
    "BTC": "Bitcoin",
    "ETH": "Ethereum",
    "SOL": "Solana",
    "BNB": "BNB Chain",
    "XRP": "XRP Ledger",
    "ADA": "Cardano",
    "DOGE": "Dogecoin",
    "LTC": "Litecoin",
    "BCH": "Bitcoin Cash",
    "TRX": "TRON",
    "TON": "TON",
    "SUI": "Sui",
    "APT": "Aptos",
    "AVAX": "Avalanche",
    "DOT": "Polkadot",
    "ATOM": "Cosmos",
    "NEAR": "NEAR",
    "XLM": "Stellar",
    "ALGO": "Algorand",
    "ICP": "Internet Computer",
    "HBAR": "Hedera",
    "SEI": "Sei",
    "INJ": "Injective",
    "TIA": "Celestia",
    "KAS": "Kaspa",
    "ETC": "Ethereum Classic",
    "FIL": "Filecoin",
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


def to_int(value: Any) -> int | None:
    val = to_float(value)
    if val is None:
        return None
    return int(round(val))


def parse_iso_datetime(raw: Any) -> datetime | None:
    if not raw:
        return None
    text = str(raw).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Formatting helpers (BiDi-safe, Right-Aligned RTL)
# ---------------------------------------------------------------------------

def fmt_usd(price: float) -> str:
    abs_p = abs(price)
    if abs_p < 0.0001:
        return f"${price:,.8f}"
    if abs_p < 0.01:
        return f"${price:,.6f}"
    if abs_p < 1:
        return f"${price:,.4f}"
    return f"${price:,.2f}"


def fmt_compact_usd(amount: float) -> str:
    if amount >= 1_000_000_000:
        return f"${amount / 1_000_000_000:,.2f}B"
    if amount >= 1_000_000:
        return f"${amount / 1_000_000:,.2f}M"
    if amount >= 1_000:
        return f"${amount / 1_000:,.1f}K"
    return f"${amount:,.0f}"


def fmt_index(value: float) -> str:
    return f"{value:,.2f}"


def fmt_toman(amount: float) -> str:
    return f"{round(amount):,}"


def fmt_pct_value(pct: float) -> str:
    if pct > 0:
        return f"+{pct:.2f}%"
    return f"{pct:.2f}%"


def fmt_change_dot(pct: float | None) -> str:
    if pct is None:
        return "⚪"
    if pct > 0:
        return "🟢"
    if pct < 0:
        return "🔴"
    return "⚪"


def fmt_chain_label(raw_chain: str | None) -> str:
    if not raw_chain:
        return ""
    key = raw_chain.strip().lower()
    return CHAIN_LABELS.get(key, raw_chain.strip().title())


def tehran_timestamp() -> str:
    now = datetime.now(timezone.utc).astimezone(TEHRAN_TZ)
    month_name = PERSIAN_MONTHS[now.month]
    return f"{now.day} {month_name} {now.year} — ساعت {now:%H:%M} به وقت تهران"


# ---------------------------------------------------------------------------
# Market Data Fetchers
# ---------------------------------------------------------------------------

def fetch_binance_tickers(session: requests.Session) -> list[dict[str, Any]]:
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
    encoded = quote(symbol, safe="")
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{encoded}"
    data = get_json(session, url, params={"interval": "1d", "range": "5d"}, retries=1)

    chart = data.get("chart", {}) if isinstance(data, dict) else {}
    results = chart.get("result") or []
    if not results:
        raise RuntimeError(f"Empty Yahoo Finance result for {symbol}")

    entry = results[0]
    meta = entry.get("meta", {}) if isinstance(entry, dict) else {}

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
    try:
        data = get_json(session, "https://api.gold-api.com/price/XAU")
        price = to_float(data.get("price"))
        if price and price > 0:
            return price, None, "Gold-API"
    except Exception as exc:
        logger.warning("gold-api.com XAU fetch failed: %s", exc)

    try:
        price, change_pct = fetch_yahoo_quote(session, "GC=F")
        if price and price > 0:
            return price, change_pct, "Yahoo GC=F (جایگزین)"
    except Exception as exc:
        logger.warning("Yahoo GC=F fallback failed: %s", exc)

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


def fetch_brent_oil(session: requests.Session) -> tuple[float | None, float | None]:
    try:
        price, change_pct = fetch_yahoo_quote(session, BRENT_OIL_SYMBOL)
        if price and price > 0:
            return price, change_pct
    except Exception as exc:
        logger.warning("Yahoo Finance Brent Oil (BZ=F) fetch failed: %s", exc)
    return None, None


def fetch_usdt_toman(session: requests.Session) -> tuple[float | None, str]:
    try:
        data = get_json(session, "https://api.nobitex.ir/v3/orderbook/USDTIRT", retries=1)
        last_price = to_float(data.get("lastTradePrice"))
        if last_price and last_price > 100_000:
            return last_price / 10.0, "نوبیتکس"
    except Exception as exc:
        logger.warning("Nobitex v3 orderbook failed: %s", exc)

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

    try:
        data = get_json(session, "https://api.wallex.ir/v1/markets", retries=1)
        symbols = data.get("result", {}).get("symbols", {})
        usdt = symbols.get("USDTTMN", {})
        last_price = to_float(usdt.get("stats", {}).get("lastPrice"))
        if last_price and last_price > 10_000:
            return last_price, "والکس"
    except Exception as exc:
        logger.warning("Wallex USDT/TMN fallback failed: %s", exc)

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


def fetch_tgju_market_data(session: requests.Session) -> dict[str, float | None]:
    result: dict[str, float | None] = {
        "usd_toman": None,
        "gold18_toman": None,
        "sekkeh_toman": None,
    }

    def _extract_from_mapping(mapping: dict[str, Any]) -> None:
        if result["usd_toman"] is None:
            dollar_rl = to_float((mapping.get("price_dollar_rl") or {}).get("p"))
            if dollar_rl and dollar_rl > 100_000:
                result["usd_toman"] = dollar_rl / 10.0

        if result["gold18_toman"] is None:
            geram18_rl = to_float((mapping.get("geram18") or {}).get("p"))
            if geram18_rl and geram18_rl > 1_000_000:
                result["gold18_toman"] = geram18_rl / 10.0

        if result["sekkeh_toman"] is None:
            for key in ("sekee", "sekeb"):
                sek_rl = to_float((mapping.get(key) or {}).get("p"))
                if sek_rl and sek_rl > 10_000_000:
                    result["sekkeh_toman"] = sek_rl / 10.0
                    break

    try:
        data = get_json(session, "https://call1.tgju.org/ajax.json", timeout=12, retries=1)
        current = data.get("current", {}) if isinstance(data, dict) else {}
        if isinstance(current, dict):
            _extract_from_mapping(current)
    except Exception as exc:
        logger.warning("TGJU ajax.json failed: %s", exc)

    if any(v is None for v in result.values()):
        try:
            data = get_json(
                session,
                "https://api.tgju.org/v1/widget/tmp",
                params={"keys": "price_dollar_rl,geram18,sekee,sekeb"},
                timeout=12,
                retries=1,
            )
            if isinstance(data, dict):
                current = data.get("current", {})
                if isinstance(current, dict):
                    _extract_from_mapping(current)
                indicators = data.get("response", {}).get("indicators", [])
                if isinstance(indicators, list):
                    mapped = {}
                    for item in indicators:
                        if not isinstance(item, dict):
                            continue
                        k = item.get("name") or item.get("key")
                        if k:
                            mapped[k] = {"p": item.get("p") or item.get("price")}
                    _extract_from_mapping(mapped)
        except Exception as exc:
            logger.warning("TGJU widget endpoint failed: %s", exc)

    return result


def is_excluded_symbol(base: str) -> bool:
    if base in STABLECOIN_BASES:
        return True
    for suffix in LEVERAGED_SUFFIXES:
        if base.endswith(suffix) and len(base) > len(suffix):
            return True
    return False


# ---------------------------------------------------------------------------
# Contract & Link Enrichment (DexScreener + CoinGecko fallback)
# ---------------------------------------------------------------------------

def lookup_dexscreener_token(
    session: requests.Session,
    symbol: str,
    preferred_chain: str | None = None,
) -> dict[str, Any] | None:
    sym_upper = symbol.strip().upper()
    try:
        data = get_json(
            session,
            "https://api.dexscreener.com/latest/dex/search",
            params={"q": sym_upper},
            timeout=10,
            retries=1,
        )
        pairs = data.get("pairs") if isinstance(data, dict) else None
        if not isinstance(pairs, list):
            return None

        matches = []
        for pair in pairs:
            if not isinstance(pair, dict):
                continue
            base = pair.get("baseToken") or {}
            base_sym = str(base.get("symbol", "")).strip().upper()
            address = str(base.get("address", "")).strip()
            chain_id = str(pair.get("chainId", "")).strip().lower()
            url = str(pair.get("url", "")).strip()
            liq = to_float((pair.get("liquidity") or {}).get("usd")) or 0.0
            if base_sym != sym_upper or not address:
                continue
            if preferred_chain and chain_id != preferred_chain.lower():
                continue
            matches.append({
                "chain": fmt_chain_label(chain_id),
                "contract": address,
                "url": url or f"https://dexscreener.com/{chain_id}/{address}",
                "link_label": "DexScreener",
                "liquidity": liq,
            })

        if not matches:
            return None
        matches.sort(key=lambda x: x["liquidity"], reverse=True)
        return matches[0]
    except Exception as exc:
        logger.warning("DexScreener lookup failed for %s: %s", sym_upper, exc)
        return None


def lookup_coingecko_contract(
    session: requests.Session,
    symbol: str,
    cg_id: str | None = None,
    preferred_chain: str | None = None,
) -> dict[str, Any] | None:
    sym_upper = symbol.strip().upper()
    try:
        resolved_id = cg_id
        if not resolved_id:
            search = get_json(
                session,
                "https://api.coingecko.com/api/v3/search",
                params={"query": sym_upper},
                timeout=10,
                retries=1,
            )
            coins = search.get("coins") if isinstance(search, dict) else []
            exact = [c for c in coins if str(c.get("symbol", "")).upper() == sym_upper]
            if not exact:
                return None
            exact.sort(key=lambda c: c.get("market_cap_rank") or 999999)
            resolved_id = exact[0].get("id")
        if not resolved_id:
            return None

        detail = get_json(
            session,
            f"https://api.coingecko.com/api/v3/coins/{resolved_id}",
            params={
                "localization": "false",
                "tickers": "false",
                "market_data": "false",
                "community_data": "false",
                "developer_data": "false",
                "sparkline": "false",
            },
            timeout=10,
            retries=1,
        )
        platforms = detail.get("platforms") if isinstance(detail, dict) else {}
        cg_url = f"https://www.coingecko.com/en/coins/{resolved_id}"

        if isinstance(platforms, dict):
            if preferred_chain:
                for plat, addr in platforms.items():
                    if preferred_chain.lower() in plat.lower() and addr:
                        return {
                            "chain": fmt_chain_label(plat),
                            "contract": str(addr).strip(),
                            "url": cg_url,
                            "link_label": "CoinGecko",
                        }
            for plat, addr in platforms.items():
                if plat and addr and str(addr).strip():
                    return {
                        "chain": fmt_chain_label(plat),
                        "contract": str(addr).strip(),
                        "url": cg_url,
                        "link_label": "CoinGecko",
                    }

        return {
            "chain": NATIVE_L1_NETWORKS.get(sym_upper, ""),
            "contract": None,
            "url": cg_url,
            "link_label": "CoinGecko",
        }
    except Exception as exc:
        logger.warning("CoinGecko contract lookup failed for %s: %s", sym_upper, exc)
        return None


def enrich_token_info(
    session: requests.Session,
    symbol: str,
    cg_id: str | None = None,
    preferred_chain: str | None = None,
) -> dict[str, Any]:
    sym_upper = symbol.strip().upper()
    info = lookup_dexscreener_token(session, sym_upper, preferred_chain=preferred_chain)
    if info and info.get("contract"):
        return info

    cg_info = lookup_coingecko_contract(
        session,
        sym_upper,
        cg_id=cg_id,
        preferred_chain=preferred_chain,
    )
    if cg_info:
        return cg_info

    return {
        "chain": NATIVE_L1_NETWORKS.get(sym_upper, ""),
        "contract": None,
        "url": f"https://dexscreener.com/search?q={quote(sym_upper)}",
        "link_label": "DexScreener",
    }


# ---------------------------------------------------------------------------
# Top Gainers (> +20% in 24h)
# ---------------------------------------------------------------------------

def fetch_top_gainers(
    session: requests.Session,
    binance_cache: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], str]:
    candidates: list[dict[str, Any]] = []
    source = "unavailable"

    try:
        tickers = binance_cache if binance_cache is not None else fetch_binance_tickers(session)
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
                "cg_id": None,
            })

        candidates.sort(key=lambda x: x["change_24h"], reverse=True)
        candidates = candidates[:MAX_GAINERS_SHOWN]
        source = "Binance"
    except Exception as exc:
        logger.warning("Binance top gainers fetch failed: %s", exc)

    if source == "unavailable":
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
                    "cg_id": row.get("id"),
                })

            candidates.sort(key=lambda x: x["change_24h"], reverse=True)
            candidates = candidates[:MAX_GAINERS_SHOWN]
            source = "CoinGecko"
        except Exception as exc:
            logger.warning("CoinGecko top gainers fallback failed: %s", exc)

    for g in candidates:
        sym = g["symbol"]
        if sym in NATIVE_L1_NETWORKS:
            g["chain"] = NATIVE_L1_NETWORKS[sym]
            g["contract"] = None
            g["is_native"] = True
            cg_info = lookup_coingecko_contract(session, sym, cg_id=g.get("cg_id"))
            g["url"] = (cg_info or {}).get("url") or f"https://www.coingecko.com/en/coins/{sym.lower()}"
            g["link_label"] = "CoinGecko"
        else:
            info = enrich_token_info(session, sym, cg_id=g.get("cg_id"))
            g["chain"] = info.get("chain") or ""
            g["contract"] = info.get("contract")
            g["is_native"] = False
            g["url"] = info.get("url") or f"https://dexscreener.com/search?q={quote(sym)}"
            g["link_label"] = info.get("link_label") or "DexScreener"

    return candidates, source


# ---------------------------------------------------------------------------
# Watchlist: Anti-Rug Quality Screener for New Solana Meme Coins (<= 30 days)
# ---------------------------------------------------------------------------

def fetch_rugcheck_report(session: requests.Session, mint: str) -> dict[str, Any] | None:
    """
    Fetch RugCheck.xyz public report summary for a Solana mint, falling back
    to full /report if totalHolders is missing. Fast 6s timeout, graceful None
    on error or rate limit.
    """
    summary_url = f"https://api.rugcheck.xyz/v1/tokens/{mint}/report/summary"
    report_url = f"https://api.rugcheck.xyz/v1/tokens/{mint}/report"

    data: dict[str, Any] | None = None
    try:
        resp = get_json(session, summary_url, timeout=RUGCHECK_TIMEOUT, retries=0)
        if isinstance(resp, dict):
            data = resp
    except Exception as exc:
        logger.debug("RugCheck summary failed for %s: %s", mint, exc)

    if data is None or data.get("totalHolders") is None:
        try:
            full = get_json(session, report_url, timeout=RUGCHECK_TIMEOUT, retries=0)
            if isinstance(full, dict):
                if data is None:
                    data = full
                else:
                    # Merge missing fields from full report
                    for key in ("totalHolders", "rugged", "score", "score_normalised", "risks"):
                        if data.get(key) is None and full.get(key) is not None:
                            data[key] = full.get(key)
        except Exception as exc:
            logger.debug("RugCheck full report failed for %s: %s", mint, exc)

    return data


def evaluate_rugcheck(report: dict[str, Any] | None) -> tuple[bool, str, float, int | None]:
    """
    Evaluate a RugCheck report.
    Returns (is_safe, label, penalty, holders).
    """
    if not report or not isinstance(report, dict):
        return True, "نامشخص", 0.5, None

    holders = to_int(report.get("totalHolders"))
    rugged = bool(report.get("rugged", False))
    raw_score = to_float(report.get("score"))
    norm_score = to_float(report.get("score_normalised"))
    risks = report.get("risks") if isinstance(report.get("risks"), list) else []

    if rugged:
        return False, "راگ‌شده", 99.0, holders

    if holders is not None and holders < SOLANA_MIN_HOLDERS:
        return False, f"هولدر کم ({holders})", 99.0, holders

    has_warn = False
    for risk in risks:
        if not isinstance(risk, dict):
            continue
        name = str(risk.get("name") or "").lower()
        desc = str(risk.get("description") or "").lower()
        level = str(risk.get("level") or "").lower()
        combined = f"{name} {desc}"

        if ("freeze authority" in combined or "mint authority" in combined) and level in ("danger", "high", "warn", ""):
            return False, "دسترسی Mint/Freeze فعال", 99.0, holders
        if level in ("danger", "high"):
            has_warn = True

    if norm_score is not None and norm_score >= SOLANA_RUGCHECK_DANGER_NORM:
        return False, "ریسک بالا", 99.0, holders
    if norm_score is None and raw_score is not None and raw_score >= SOLANA_RUGCHECK_DANGER_SCORE:
        return False, "ریسک بالا", 99.0, holders

    penalty = 0.0
    if norm_score is not None:
        penalty = (norm_score / 100.0) * 1.5
    elif raw_score is not None:
        penalty = min(raw_score / 5000.0, 1.5)

    if has_warn or (norm_score is not None and norm_score >= 40) or (raw_score is not None and raw_score >= 1500):
        return True, "🟡 متوسط", penalty + 0.6, holders

    return True, "🟢 ایمن", penalty, holders


def compute_quality_score(item: dict[str, Any]) -> float:
    liq = max(item["liquidity"], 1.0)
    vol = max(item["volume"], 1.0)
    txns = max(item.get("txns_24h") or 1, 1)
    holders = item.get("holders")
    chg_24h = item["change_24h"]
    chg_1h = item.get("change_1h")
    chg_6h = item.get("change_6h")
    rug_penalty = item.get("rug_penalty", 0.0)

    score = (
        1.8 * math.log10(liq)
        + 1.6 * math.log10(vol)
        + 1.2 * math.log10(txns)
        + (0.9 * math.log10(max(holders, 1)) if holders else 0.0)
        + 1.4 * math.log10(1.0 + min(max(chg_24h, 0.0), 500.0))
        - rug_penalty
    )
    if chg_1h is not None:
        if chg_1h > 0:
            score += 0.6
        elif chg_1h < -5:
            score -= 0.4
    if chg_6h is not None:
        if chg_6h > 0:
            score += 0.5
        elif chg_6h < -10:
            score -= 0.3
    return score


def passes_antirug_market_gates(
    c: dict[str, Any],
    ref_now: datetime,
) -> tuple[bool, float]:
    """
    Apply all hard market/on-chain anti-rug gates (excluding RugCheck HTTP call).
    Returns (passed, age_days).
    """
    contract = str(c.get("contract") or "").strip()
    sym = str(c.get("symbol") or "").strip().upper()
    price = to_float(c.get("price"))
    liq = to_float(c.get("liquidity"))
    vol = to_float(c.get("volume"))
    fdv = to_float(c.get("fdv"))
    chg_24h = to_float(c.get("change_24h"))
    chg_1h = to_float(c.get("change_1h"))
    chg_6h = to_float(c.get("change_6h"))
    buys = to_int(c.get("buys_24h"))
    sells = to_int(c.get("sells_24h"))
    created_at = c.get("created_at")

    if not contract or not sym:
        return False, -1.0
    if sym in SOLANA_EXCLUDED_SYMBOLS or is_excluded_symbol(sym):
        return False, -1.0
    if price is None or price <= 0:
        return False, -1.0

    # Age gate: 6 hours <= age <= 30 days
    if not isinstance(created_at, datetime):
        return False, -1.0
    age_hours = (ref_now - created_at).total_seconds() / 3600.0
    if age_hours < SOLANA_MIN_AGE_HOURS:
        return False, -1.0
    age_days = age_hours / 24.0
    if age_days > SOLANA_MAX_AGE_DAYS:
        return False, -1.0

    # Liquidity gate
    if liq is None or liq < SOLANA_MIN_LIQUIDITY_USD:
        return False, -1.0

    # Volume gate
    if vol is None or vol < SOLANA_MIN_VOLUME_USD:
        return False, -1.0

    # FDV / Market cap & liquidity-to-FDV ratio gate
    if fdv is not None:
        if fdv < SOLANA_MIN_FDV_USD:
            return False, -1.0
        if fdv <= 0 or (liq / fdv) < SOLANA_MIN_LIQ_FDV_RATIO:
            return False, -1.0

    # Transactions & anti-honeypot gate
    if buys is not None and sells is not None:
        txns = buys + sells
        if txns < SOLANA_MIN_TXNS_24H:
            return False, -1.0
        if sells < SOLANA_MIN_SELLS_24H:
            return False, -1.0
        ratio = buys / sells
        if ratio < SOLANA_MIN_BUY_SELL_RATIO or ratio > SOLANA_MAX_BUY_SELL_RATIO:
            return False, -1.0

    # Anti-dump gate
    if chg_24h is None or chg_24h <= 0:
        return False, -1.0
    if chg_1h is not None and chg_1h <= SOLANA_MIN_CHANGE_1H:
        return False, -1.0
    if chg_6h is not None and chg_6h <= SOLANA_MIN_CHANGE_6H:
        return False, -1.0

    return True, age_days


def filter_solana_watchlist_antirug(
    candidates: list[dict[str, Any]],
    now_dt: datetime | None = None,
    rugcheck_reports: dict[str, dict[str, Any] | None] | None = None,
    limit: int = SOLANA_WATCHLIST_LIMIT,
) -> list[dict[str, Any]]:
    """
    Pure, testable anti-rug filter + deduplication + balanced quality ranking.
    NEVER pads with failed/rugged tokens.
    """
    ref_now = now_dt or datetime.now(timezone.utc)
    best_by_mint: dict[str, dict[str, Any]] = {}

    for c in candidates:
        passed, age_days = passes_antirug_market_gates(c, ref_now)
        if not passed:
            continue

        contract = str(c["contract"]).strip()
        sym = str(c["symbol"]).strip().upper()
        name = str(c.get("name") or sym).strip()
        liq = to_float(c.get("liquidity")) or 0.0
        vol = to_float(c.get("volume")) or 0.0
        fdv = to_float(c.get("fdv"))
        buys = to_int(c.get("buys_24h"))
        sells = to_int(c.get("sells_24h"))
        txns = (buys + sells) if (buys is not None and sells is not None) else None

        # RugCheck gate (when provided)
        safety_label = "نامشخص"
        rug_penalty = 0.0
        holders: int | None = None
        if rugcheck_reports is not None and contract in rugcheck_reports:
            is_safe, safety_label, rug_penalty, holders = evaluate_rugcheck(rugcheck_reports[contract])
            if not is_safe:
                continue

        item = {
            "symbol": sym,
            "name": name,
            "price": to_float(c.get("price")) or 0.0,
            "change_24h": to_float(c.get("change_24h")) or 0.0,
            "change_1h": to_float(c.get("change_1h")),
            "change_6h": to_float(c.get("change_6h")),
            "liquidity": liq,
            "fdv": fdv,
            "volume": vol,
            "buys_24h": buys,
            "sells_24h": sells,
            "txns_24h": txns,
            "holders": holders,
            "safety_label": safety_label,
            "rug_penalty": rug_penalty,
            "age_days": max(0, int(age_days)),
            "contract": contract,
            "url": str(c.get("url") or f"https://dexscreener.com/solana/{contract}"),
        }
        item["quality_score"] = compute_quality_score(item)

        existing = best_by_mint.get(contract)
        if existing is None or item["liquidity"] > existing["liquidity"]:
            best_by_mint[contract] = item

    ranked = sorted(best_by_mint.values(), key=lambda x: x["quality_score"], reverse=True)
    return ranked[:limit]


def _collect_geckoterminal_mints(session: requests.Session) -> tuple[list[str], list[dict[str, Any]]]:
    urls = [
        "https://api.geckoterminal.com/api/v2/networks/solana/trending_pools?page=1",
        "https://api.geckoterminal.com/api/v2/networks/solana/trending_pools?page=2",
        "https://api.geckoterminal.com/api/v2/networks/solana/pools?sort=h24_volume_usd_desc&page=1",
        "https://api.geckoterminal.com/api/v2/networks/solana/new_pools?page=1",
    ]
    mints: list[str] = []
    seen: set[str] = set()
    gt_candidates: list[dict[str, Any]] = []

    for url in urls:
        try:
            data = get_json(session, url, timeout=12, retries=1)
            pools = data.get("data") if isinstance(data, dict) else []
            if not isinstance(pools, list):
                continue
            for pool in pools:
                if not isinstance(pool, dict):
                    continue
                attrs = pool.get("attributes") or {}
                rel = (pool.get("relationships") or {}).get("base_token", {}).get("data", {})
                token_id = str(rel.get("id", ""))
                contract = token_id.split("_", 1)[1] if token_id.startswith("solana_") else ""
                if not contract:
                    continue

                raw_name = str(attrs.get("name", ""))
                sym = raw_name.split("/")[0].strip().upper() if "/" in raw_name else raw_name.strip().upper()
                if sym in SOLANA_EXCLUDED_SYMBOLS or is_excluded_symbol(sym):
                    continue

                if contract not in seen:
                    seen.add(contract)
                    mints.append(contract)

                txns_h24 = (attrs.get("transactions") or {}).get("h24") or {}
                buys = to_int(txns_h24.get("buys"))
                sells = to_int(txns_h24.get("sells"))
                pct_obj = attrs.get("price_change_percentage") or {}

                gt_candidates.append({
                    "symbol": sym,
                    "name": raw_name.split("/")[0].strip() if "/" in raw_name else sym,
                    "price": to_float(attrs.get("base_token_price_usd")),
                    "liquidity": to_float(attrs.get("reserve_in_usd")),
                    "fdv": to_float(attrs.get("fdv_usd")) or to_float(attrs.get("market_cap_usd")),
                    "volume": to_float((attrs.get("volume_usd") or {}).get("h24")),
                    "change_24h": to_float(pct_obj.get("h24")),
                    "change_6h": to_float(pct_obj.get("h6")),
                    "change_1h": to_float(pct_obj.get("h1")),
                    "buys_24h": buys,
                    "sells_24h": sells,
                    "created_at": parse_iso_datetime(attrs.get("pool_created_at")),
                    "contract": contract,
                    "url": f"https://dexscreener.com/solana/{contract}",
                })
        except Exception as exc:
            logger.warning("GeckoTerminal Solana fetch failed (%s): %s", url, exc)

    return mints, gt_candidates


def _collect_dexscreener_mints(session: requests.Session) -> list[str]:
    discovery_urls = [
        "https://api.dexscreener.com/token-boosts/top/v1",
        "https://api.dexscreener.com/token-profiles/latest/v1",
    ]
    mints: list[str] = []
    seen: set[str] = set()
    for url in discovery_urls:
        try:
            data = get_json(session, url, timeout=10, retries=1)
            if not isinstance(data, list):
                continue
            for item in data:
                if not isinstance(item, dict):
                    continue
                if str(item.get("chainId", "")).lower() != "solana":
                    continue
                addr = str(item.get("tokenAddress") or "").strip()
                if addr and addr not in seen:
                    seen.add(addr)
                    mints.append(addr)
        except Exception as exc:
            logger.warning("DexScreener discovery failed (%s): %s", url, exc)
    return mints


def _batch_fetch_dexscreener_tokens(
    session: requests.Session,
    mints: list[str],
    max_total: int = 90,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    unique_mints = list(dict.fromkeys(mints))[:max_total]
    for start in range(0, len(unique_mints), 30):
        batch = unique_mints[start:start + 30]
        if not batch:
            continue
        url = f"https://api.dexscreener.com/tokens/v1/solana/{','.join(batch)}"
        try:
            pairs = get_json(session, url, timeout=12, retries=1)
            if not isinstance(pairs, list):
                continue
            for pair in pairs:
                if not isinstance(pair, dict):
                    continue
                base = pair.get("baseToken") or {}
                contract = str(base.get("address") or "").strip()
                sym = str(base.get("symbol") or "").strip().upper()
                name = str(base.get("name") or sym).strip()
                txns_h24 = (pair.get("txns") or {}).get("h24") or {}
                pct_obj = pair.get("priceChange") or {}
                pair_created_ms = to_float(pair.get("pairCreatedAt"))
                created_at = (
                    datetime.fromtimestamp(pair_created_ms / 1000.0, tz=timezone.utc)
                    if pair_created_ms and pair_created_ms > 0
                    else None
                )
                out.append({
                    "symbol": sym,
                    "name": name,
                    "price": to_float(pair.get("priceUsd")),
                    "liquidity": to_float((pair.get("liquidity") or {}).get("usd")),
                    "fdv": to_float(pair.get("marketCap")) or to_float(pair.get("fdv")),
                    "volume": to_float((pair.get("volume") or {}).get("h24")),
                    "change_24h": to_float(pct_obj.get("h24")),
                    "change_6h": to_float(pct_obj.get("h6")),
                    "change_1h": to_float(pct_obj.get("h1")),
                    "buys_24h": to_int(txns_h24.get("buys")),
                    "sells_24h": to_int(txns_h24.get("sells")),
                    "created_at": created_at,
                    "contract": contract,
                    "url": str(pair.get("url") or f"https://dexscreener.com/solana/{contract}"),
                })
        except Exception as exc:
            logger.warning("DexScreener batch token fetch failed: %s", exc)
    return out


def fetch_solana_new_watchlist(session: requests.Session) -> tuple[list[dict[str, Any]], str]:
    """
    Discover Solana candidates from DexScreener + GeckoTerminal, apply hard
    market/on-chain anti-rug gates, enrich top survivors with RugCheck.xyz,
    and rank the clean survivors by balanced quality momentum score.
    """
    ds_mints = _collect_dexscreener_mints(session)
    gt_mints, gt_candidates = _collect_geckoterminal_mints(session)
    all_mints = list(dict.fromkeys(ds_mints + gt_mints))

    ds_candidates = _batch_fetch_dexscreener_tokens(session, all_mints, max_total=90) if all_mints else []
    candidates = ds_candidates + gt_candidates
    if not candidates:
        return [], "unavailable"

    # Stage 1: hard market/on-chain gates (fast, zero RugCheck calls yet)
    prelim = filter_solana_watchlist_antirug(
        candidates,
        rugcheck_reports=None,
        limit=SOLANA_MAX_RUGCHECK_LOOKUPS,
    )
    if not prelim:
        return [], "ok"

    # Stage 2: enrich top survivors with RugCheck.xyz (capped at 20 lookups)
    rugcheck_reports: dict[str, dict[str, Any] | None] = {}
    for item in prelim:
        mint = item["contract"]
        rugcheck_reports[mint] = fetch_rugcheck_report(session, mint)

    # Stage 3: re-filter with RugCheck safety gate & re-rank top 10
    final = filter_solana_watchlist_antirug(
        candidates,
        rugcheck_reports=rugcheck_reports,
        limit=SOLANA_WATCHLIST_LIMIT,
    )
    return final, "ok"


# ---------------------------------------------------------------------------
# Message Builder (Telegram HTML, strictly RIGHT-ALIGNED RTL + LTR numbers)
# ---------------------------------------------------------------------------

def build_message(
    majors: list[dict[str, Any]],
    indices: list[dict[str, Any]],
    gold_price: float | None,
    gold_change: float | None,
    gold_src: str,
    brent_price: float | None,
    brent_change: float | None,
    usd_toman: float | None,
    usdt_toman: float | None,
    usdt_src: str,
    gold18_toman: float | None,
    sekkeh_toman: float | None,
    gainers: list[dict[str, Any]],
    gainers_src: str,
    solana_watchlist: list[dict[str, Any]],
    solana_src: str = "disabled",
    channel_url: str | None = None,
    include_solana_watchlist: bool = ENABLE_SOLANA_WATCHLIST,
) -> str:
    sections: list[str] = []

    # 1. Header
    sections.append(
        "\n".join([
            f"{RLM}📊 <b>گزارش بازارهای مالی</b>",
            f"{RLM}🕒 {html.escape(tehran_timestamp())}",
        ])
    )

    # 2. Major Crypto (11 coins)
    crypto_lines = [f"{RLM}🪙 <b>ارزهای دیجیتال (تغییرات ۲۴ ساعته)</b>"]
    if majors:
        for coin in majors:
            sym = html.escape(coin["symbol"])
            name = html.escape(coin["name"])
            price_s = fmt_usd(coin["price"])
            chg = coin["change_24h"]
            if chg is not None:
                metric = f"{LRI}<code>{price_s}</code> | <code>{fmt_pct_value(chg)}</code>{PDI} {fmt_change_dot(chg)}"
            else:
                metric = f"{LRI}<code>{price_s}</code>{PDI}"
            crypto_lines.append(f"{RLM}• <b>{name}</b> ({sym}): {metric}")
    else:
        crypto_lines.append(f"{RLM}• در حال حاضر در دسترس نیست")
    sections.append("\n".join(crypto_lines))

    # 3. US Stock Indices
    idx_lines = [f"{RLM}🇺🇸 <b>شاخص‌های بورس آمریکا (تغییرات روزانه)</b>"]
    for idx in indices:
        name = html.escape(idx["name"])
        label = html.escape(idx["label"])
        if idx["price"] is not None:
            price_s = fmt_index(idx["price"])
            chg = idx["change_pct"]
            if chg is not None:
                metric = f"{LRI}<code>{price_s}</code> | <code>{fmt_pct_value(chg)}</code>{PDI} {fmt_change_dot(chg)}"
            else:
                metric = f"{LRI}<code>{price_s}</code>{PDI}"
            idx_lines.append(f"{RLM}• <b>{name}</b> ({label}): {metric}")
        else:
            idx_lines.append(f"{RLM}• <b>{name}</b> ({label}): در دسترس نیست")
    sections.append("\n".join(idx_lines))

    # 4. Global Gold Ounce & Brent Crude Oil
    comm_lines = [f"{RLM}🥇 <b>انس جهانی طلا و نفت برنت</b>"]
    if gold_price is not None:
        if gold_change is not None:
            metric = f"{LRI}<code>{fmt_usd(gold_price)}</code> | <code>{fmt_pct_value(gold_change)}</code>{PDI} {fmt_change_dot(gold_change)}"
        else:
            metric = f"{LRI}<code>{fmt_usd(gold_price)}</code>{PDI}"
        line = f"{RLM}• <b>اونس جهانی طلا</b> (XAU/USD): {metric}"
        if "جایگزین" in gold_src:
            line += f" <i>({html.escape(gold_src)})</i>"
        comm_lines.append(line)
    else:
        comm_lines.append(f"{RLM}• <b>اونس جهانی طلا</b> (XAU/USD): در دسترس نیست")

    if brent_price is not None:
        if brent_change is not None:
            metric_b = f"{LRI}<code>{fmt_usd(brent_price)}</code> | <code>{fmt_pct_value(brent_change)}</code>{PDI} {fmt_change_dot(brent_change)}"
        else:
            metric_b = f"{LRI}<code>{fmt_usd(brent_price)}</code>{PDI}"
        comm_lines.append(f"{RLM}• <b>نفت برنت</b> (Brent): {metric_b}")
    else:
        comm_lines.append(f"{RLM}• <b>نفت برنت</b> (Brent): در دسترس نیست")
    sections.append("\n".join(comm_lines))

    # 5. Iran FX & Gold Market (Toman)
    fx_lines = [f"{RLM}🇮🇷 <b>بازار ارز و طلای ایران (تومان)</b>"]
    if usd_toman is not None:
        fx_lines.append(f"{RLM}• <b>دلار آزاد:</b> {LRI}<code>{fmt_toman(usd_toman)}</code>{PDI} تومان")
    else:
        fx_lines.append(f"{RLM}• <b>دلار آزاد:</b> در دسترس نیست")

    if usdt_toman is not None:
        fx_lines.append(
            f"{RLM}• <b>تتر</b> (USDT): {LRI}<code>{fmt_toman(usdt_toman)}</code>{PDI} تومان <i>({html.escape(usdt_src)})</i>"
        )
    else:
        fx_lines.append(f"{RLM}• <b>تتر</b> (USDT): در دسترس نیست")

    if gold18_toman is not None:
        fx_lines.append(
            f"{RLM}• <b>طلای ۱۸ عیار (گرمی):</b> {LRI}<code>{fmt_toman(gold18_toman)}</code>{PDI} تومان"
        )
    else:
        fx_lines.append(f"{RLM}• <b>طلای ۱۸ عیار (گرمی):</b> در دسترس نیست")

    if sekkeh_toman is not None:
        fx_lines.append(
            f"{RLM}• <b>سکه تمام بهار آزادی:</b> {LRI}<code>{fmt_toman(sekkeh_toman)}</code>{PDI} تومان"
        )
    else:
        fx_lines.append(f"{RLM}• <b>سکه تمام بهار آزادی:</b> در دسترس نیست")
    sections.append("\n".join(fx_lines))

    # 6. Top Gainers > +20% (with contract, chain & link)
    gainer_lines = [f"{RLM}🚀 <b>ارزهای با رشد بالای ۲۰٪ (۲۴ ساعت گذشته)</b>"]
    if gainers_src == "unavailable":
        gainer_lines.append(f"{RLM}• اطلاعات این بخش در حال حاضر در دسترس نیست.")
    elif not gainers:
        gainer_lines.append(f"{RLM}• در ۲۴ ساعت گذشته ارز معتبری رشد بالای ۲۰٪ نداشته است.")
    else:
        for g in gainers:
            sym = html.escape(g["symbol"])
            price_s = fmt_usd(g["price"])
            pct = g["change_24h"]
            chain = html.escape(g.get("chain") or "")
            contract = g.get("contract")
            url = g.get("url") or ""
            link_label = html.escape(g.get("link_label") or "DexScreener")

            gainer_lines.append(
                f"{RLM}• <b>{sym}</b>: {LRI}<code>{price_s}</code> | <code>+{pct:.1f}%</code>{PDI} 🔥"
            )
            if contract:
                chain_text = f"شبکه: {chain}" if chain else "کانتراکت"
                gainer_lines.append(
                    f"{RLM}   {chain_text}: {LRI}<code>{html.escape(contract)}</code>{PDI}"
                )
            elif g.get("is_native") and chain:
                gainer_lines.append(f"{RLM}   کوین بومی شبکه {chain} (بدون کانتراکت)")
            else:
                gainer_lines.append(f"{RLM}   کانتراکت در دسترس نیست")

            if url:
                gainer_lines.append(
                    f'{RLM}   🔗 <a href="{html.escape(url, quote=True)}">{link_label}</a>'
                )
    sections.append("\n".join(gainer_lines))

    # 7. Anti-Rug Solana Meme Coin Watchlist (<= 30 days) — disabled by default in v2.5
    if include_solana_watchlist:
        meme_lines = [f"{RLM}🛡 <b>واچ‌لیست میم‌کوین‌های سالم و جدید سولانا (ضدراگ — ۳۰ روز اخیر)</b>"]
        if solana_src == "unavailable":
            meme_lines.append(f"{RLM}• اطلاعات این بخش در حال حاضر در دسترس نیست.")
        elif not solana_watchlist:
            meme_lines.append(
                f"{RLM}• در این لحظه هیچ توکن جدیدی از تمام فیلترهای سخت‌گیرانه ضدراگ عبور نکرد."
            )
        else:
            if len(solana_watchlist) < SOLANA_WATCHLIST_LIMIT:
                meme_lines.append(
                    f"{RLM}<i>فقط {len(solana_watchlist)} توکن از فیلترهای ضدراگ عبور کرد</i>"
                )
            for i, m in enumerate(solana_watchlist, start=1):
                sym = html.escape(m["symbol"])
                name = html.escape(m.get("name") or sym)
                price_s = fmt_usd(m["price"])
                chg_24h = m["change_24h"]
                chg_1h = m.get("change_1h")
                liq_s = fmt_compact_usd(m["liquidity"])
                fdv_s = fmt_compact_usd(m["fdv"]) if m.get("fdv") else "نامشخص"
                vol_s = fmt_compact_usd(m["volume"])
                txns = m.get("txns_24h")
                buys = m.get("buys_24h")
                sells = m.get("sells_24h")
                holders = m.get("holders")
                age_d = m["age_days"]
                safety = html.escape(m.get("safety_label") or "نامشخص")
                contract = html.escape(m["contract"])
                dex_url = html.escape(m["url"], quote=True)
                rc_url = html.escape(f"https://rugcheck.xyz/tokens/{m['contract']}", quote=True)

                title = f"{name} ({sym})" if name.upper() != sym.upper() else sym
                meme_lines.append(f"{RLM}<b>{i}. {title}</b>")

                if chg_1h is not None:
                    meme_lines.append(
                        f"{RLM}   قیمت: {LRI}<code>{price_s}</code>{PDI} | رشد ۲۴س: {LRI}<code>{fmt_pct_value(chg_24h)}</code>{PDI} | ۱س: {LRI}<code>{fmt_pct_value(chg_1h)}</code>{PDI} {fmt_change_dot(chg_1h)}"
                    )
                else:
                    meme_lines.append(
                        f"{RLM}   قیمت: {LRI}<code>{price_s}</code>{PDI} | رشد ۲۴س: {LRI}<code>{fmt_pct_value(chg_24h)}</code>{PDI} 🟢"
                    )

                meme_lines.append(
                    f"{RLM}   نقدینگی: {LRI}<code>{liq_s}</code>{PDI} | مارکت‌کپ: {LRI}<code>{fdv_s}</code>{PDI}"
                )

                if txns is not None and buys is not None and sells is not None:
                    meme_lines.append(
                        f"{RLM}   حجم ۲۴س: {LRI}<code>{vol_s}</code>{PDI} | معاملات: {LRI}<code>{txns:,}</code>{PDI} (خرید/فروش: {LRI}<code>{buys:,}/{sells:,}</code>{PDI})"
                    )
                else:
                    meme_lines.append(f"{RLM}   حجم ۲۴س: {LRI}<code>{vol_s}</code>{PDI}")

                holders_str = f"{LRI}<code>{holders:,}</code>{PDI}" if holders is not None else "نامشخص"
                meme_lines.append(
                    f"{RLM}   هولدرها: {holders_str} | سن: {LRI}<code>{age_d}</code>{PDI} روز | امنیت: {safety}"
                )
                meme_lines.append(
                    f"{RLM}   کانتراکت: {LRI}<code>{contract}</code>{PDI}"
                )
                meme_lines.append(
                    f'{RLM}   🔗 <a href="{dex_url}">DexScreener</a> | <a href="{rc_url}">RugCheck</a>'
                )
        sections.append("\n".join(meme_lines))

    # 8. Footer — MrCrypto (NO sources list)
    url = (channel_url if channel_url is not None else CHANNEL_URL).strip()
    if url:
        brand = f'<a href="{html.escape(url, quote=True)}"><b>MrCrypto</b></a>'
    else:
        brand = "<b>MrCrypto</b>"

    sections.append(
        "\n".join([
            f"{RLM}📌 {brand}",
            f"{RLM}<i>آپدیت خودکار: ۸ صبح، ۲ بعدازظهر و ۸ شب به وقت تهران</i>",
        ])
    )

    sep = f"\n{DIVIDER}\n"
    return sep.join(sections)


# ---------------------------------------------------------------------------
# Telegram Splitter & Sender (4096-char safe)
# ---------------------------------------------------------------------------

def split_telegram_message(text: str, max_len: int = TELEGRAM_MAX_MESSAGE_LEN) -> list[str]:
    if len(text) <= max_len:
        return [text]

    sep = f"\n{DIVIDER}\n"
    sections = text.split(sep)
    chunks: list[str] = []
    current = ""

    for section in sections:
        candidate = section if not current else f"{current}{sep}{section}"
        if len(candidate) <= max_len:
            current = candidate
            continue

        if current:
            chunks.append(current)
            current = ""

        if len(section) <= max_len:
            current = section
        else:
            buf = ""
            for line in section.split("\n"):
                line_cand = line if not buf else f"{buf}\n{line}"
                if len(line_cand) <= max_len:
                    buf = line_cand
                else:
                    if buf:
                        chunks.append(buf)
                    buf = line
            current = buf

    if current:
        chunks.append(current)

    if len(chunks) > 1:
        labeled: list[str] = []
        for idx, chunk in enumerate(chunks, start=1):
            if idx == 1:
                labeled.append(chunk)
            else:
                cont_header = f"{RLM}📄 <b>ادامه گزارش ({idx}/{len(chunks)})</b>\n{DIVIDER}\n"
                if len(cont_header) + len(chunk) <= max_len:
                    labeled.append(cont_header + chunk)
                else:
                    labeled.append(chunk)
        return labeled

    return chunks


def send_telegram_message(
    session: requests.Session,
    bot_token: str,
    chat_id: str,
    text: str,
) -> None:
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    chunks = split_telegram_message(text, max_len=TELEGRAM_MAX_MESSAGE_LEN)
    for idx, chunk in enumerate(chunks, start=1):
        payload = {
            "chat_id": chat_id,
            "text": chunk,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        resp = session.post(url, json=payload, timeout=REQUEST_TIMEOUT)
        if resp.status_code != 200:
            raise RuntimeError(
                f"Telegram API error on part {idx}/{len(chunks)} HTTP {resp.status_code}: {resp.text}"
            )
        data = resp.json()
        if not data.get("ok"):
            raise RuntimeError(f"Telegram API returned ok=false on part {idx}/{len(chunks)}: {data}")
        if idx < len(chunks):
            time.sleep(0.5)
    logger.info("Sent %d message part(s) successfully to Telegram.", len(chunks))


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> int:
    logger.info("Bot version: %s", BOT_VERSION)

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

    binance_cache: list[dict[str, Any]] | None = None
    try:
        binance_cache = fetch_binance_tickers(session)
    except Exception as exc:
        logger.warning("Could not pre-fetch Binance 24hr tickers: %s", exc)

    majors, _ = fetch_major_crypto(session, binance_cache=binance_cache)
    indices, _ = fetch_us_indices(session)
    gold_price, gold_change, gold_src = fetch_gold_xau(session, binance_cache=binance_cache)
    brent_price, brent_change = fetch_brent_oil(session)
    usdt_toman, usdt_src = fetch_usdt_toman(session)
    tgju_data = fetch_tgju_market_data(session)
    gainers, gainers_src = fetch_top_gainers(session, binance_cache=binance_cache)
    if ENABLE_SOLANA_WATCHLIST:
        solana_watchlist, solana_src = fetch_solana_new_watchlist(session)
    else:
        solana_watchlist, solana_src = [], "disabled"

    message = build_message(
        majors=majors,
        indices=indices,
        gold_price=gold_price,
        gold_change=gold_change,
        gold_src=gold_src,
        brent_price=brent_price,
        brent_change=brent_change,
        usd_toman=tgju_data["usd_toman"],
        usdt_toman=usdt_toman,
        usdt_src=usdt_src,
        gold18_toman=tgju_data["gold18_toman"],
        sekkeh_toman=tgju_data["sekkeh_toman"],
        gainers=gainers,
        gainers_src=gainers_src,
        solana_watchlist=solana_watchlist,
        solana_src=solana_src,
        channel_url=CHANNEL_URL,
        include_solana_watchlist=ENABLE_SOLANA_WATCHLIST,
    )

    if args.dry_run:
        chunks = split_telegram_message(message, max_len=TELEGRAM_MAX_MESSAGE_LEN)
        for i, chunk in enumerate(chunks, start=1):
            if len(chunks) > 1:
                print(f"=== PART {i}/{len(chunks)} ({len(chunk)} chars) ===")
            print(chunk)
        return 0

    send_telegram_message(session, bot_token, chat_id, message)
    return 0


if __name__ == "__main__":
    sys.exit(main())
