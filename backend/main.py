import asyncio
import httpx
import os
import time

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware


APP_VERSION = "1.4"

app = FastAPI(
    title="TRADE MASTER AI",
    version=APP_VERSION
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


OKX_URL = "https://www.okx.com/api/v5/market/candles"
OKX_TICKERS_URL = "https://www.okx.com/api/v5/market/tickers"
OKX_INSTRUMENTS_URL = "https://www.okx.com/api/v5/public/instruments"
COINGECKO_URL = "https://api.coingecko.com/api/v3/coins/markets"

COINGECKO_API_KEY = os.getenv("COINGECKO_API_KEY", "").strip()

TIMEFRAMES = {
    "1m": "1m",
    "3m": "3m",
    "5m": "5m",
    "15m": "15m",
    "30m": "30m",
    "1h": "1H",
    "2h": "2H",
    "4h": "4H",
    "6h": "6H",
    "12h": "12H",
    "1d": "1D",
    "3d": "3D",
    "1w": "1W",
}

STABLECOINS = {
    "USDT", "USDC", "BUSD", "DAI", "TUSD",
    "FDUSD", "USDE", "USDS", "USDD", "PYUSD",
    "USDP", "UST", "USTC", "EURC", "EURT",
    "USD1", "GUSD", "FRAX", "USDG"
}

# CoinGecko markets cache
COINGECKO_CACHE = {}
COINGECKO_CACHE_TIME = {}
COINGECKO_CACHE_TTL = 60
COINGECKO_LOCK = asyncio.Lock()

# OKX instrument catalogue cache
OKX_INSTRUMENTS_CACHE = {}
OKX_INSTRUMENTS_CACHE_TIME = {}
OKX_INSTRUMENTS_CACHE_TTL = 300
OKX_INSTRUMENTS_LOCK = asyncio.Lock()


# ==========================================
# BASIC API
# ==========================================

@app.get("/")
async def home():
    return {
        "name": "TRADE MASTER AI",
        "status": "online",
        "version": APP_VERSION,
        "exchange": "OKX",
        "scanner": "active",
        "token_validation": "available"
    }


@app.get("/health")
async def health():
    return {
        "status": "healthy",
        "exchange": "OKX",
        "version": APP_VERSION
    }


@app.get("/exchanges")
async def exchanges():
    return {
        "active": "okx",
        "exchanges": [
            {
                "id": "okx",
                "name": "OKX",
                "status": "active"
            }
        ]
    }


@app.get("/settings")
async def settings():
    return {
        "exchange": "okx",
        "default_symbol": "BTC/USDT",
        "default_timeframe": "15m",
        "default_limit": 200,
        "timeframes": list(TIMEFRAMES.keys()),
        "scanner": {
            "enabled": True,
            "markets": ["spot", "swap"],
            "quote_currency": "USDT",
            "minimum_volume_usdt": 1000000
        },
        "token_validation": {
            "enabled": True,
            "endpoint": "/scanner/validate",
            "checks": [
                "unique CoinGecko ID per symbol",
                "OKX instrument exists",
                "USDT quote currency",
                "instrument trading state"
            ]
        }
    }


# ==========================================
# COINGECKO API
# ==========================================

async def get_coingecko_coins(limit=100):

    if not COINGECKO_API_KEY:
        raise HTTPException(
            status_code=503,
            detail="CoinGecko API key is not configured in Render"
        )

    now = time.monotonic()
    cache_key = int(limit)

    async with COINGECKO_LOCK:

        cached = COINGECKO_CACHE.get(cache_key)
        cached_time = COINGECKO_CACHE_TIME.get(cache_key, 0)

        if cached is not None and now - cached_time < COINGECKO_CACHE_TTL:
            return cached

        headers = {
            "accept": "application/json",
            "x-cg-demo-api-key": COINGECKO_API_KEY
        }

        params = {
            "vs_currency": "usd",
            "order": "market_cap_desc",
            "per_page": limit,
            "page": 1,
            "sparkline": "false"
        }

        async with httpx.AsyncClient(timeout=25) as client:
            response = await client.get(
                COINGECKO_URL,
                params=params,
                headers=headers
            )
            response.raise_for_status()
            coins = response.json()

        if not isinstance(coins, list):
            raise ValueError("Invalid CoinGecko response")

        COINGECKO_CACHE[cache_key] = coins
        COINGECKO_CACHE_TIME[cache_key] = time.monotonic()

        return coins


@app.get("/markets/universe")
async def markets_universe(
    limit: int = Query(default=100, ge=1, le=250)
):
    try:
        coins = await get_coingecko_coins(limit)

        return {
            "source": "CoinGecko",
            "ranking": "market capitalization",
            "count": len(coins),
            "coins": coins
        }

    except HTTPException:
        raise

    except httpx.HTTPStatusError as e:
        raise HTTPException(
            status_code=502,
            detail=f"CoinGecko HTTP error: {e.response.status_code}"
        )

    except httpx.HTTPError as e:
        raise HTTPException(
            status_code=502,
            detail=f"CoinGecko connection error: {str(e)}"
        )

    except Exception as e:
        raise HTTPException(
            status_code=502,
            detail=f"CoinGecko error: {str(e)}"
        )


# ==========================================
# OKX CANDLES
# ==========================================

async def okx_fallback(
    limit=100,
    symbol="BTC-USDT",
    timeframe="1m"
):
    if timeframe not in TIMEFRAMES:
        raise ValueError(f"Unsupported timeframe: {timeframe}")

    symbol = symbol.replace("/", "-").upper()

    params = {
        "instId": symbol,
        "bar": TIMEFRAMES[timeframe],
        "limit": str(min(max(int(limit), 1), 300))
    }

    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.get(OKX_URL, params=params)
        response.raise_for_status()
        result = response.json()

    if result.get("code") != "0":
        raise ValueError(f"OKX error: {result.get('msg')}")

    candles = []

    for item in reversed(result.get("data", [])):
        candles.append([
            int(item[0]),
            float(item[1]),
            float(item[2]),
            float(item[3]),
            float(item[4]),
            float(item[5])
        ])

    return candles


@app.get("/market/ohlcv")
async def market_ohlcv(
    exchange_id: str = "okx",
    symbol: str = "BTC/USDT",
    timeframe: str = "15m",
    limit: int = Query(default=200, ge=1, le=300)
):
    if exchange_id.lower() != "okx":
        raise HTTPException(
            status_code=400,
            detail="Only OKX exchange is currently supported"
        )

    try:
        candles = await okx_fallback(
            limit=limit,
            symbol=symbol,
            timeframe=timeframe
        )

        return {
            "exchange": "okx",
            "symbol": symbol,
            "timeframe": timeframe,
            "candles": candles
        }

    except Exception as e:
        raise HTTPException(
            status_code=502,
            detail=f"Market data error: {str(e)}"
        )


@app.get("/test-candles")
async def test_candles():
    try:
        data = await okx_fallback(
            limit=5,
            symbol="BTC-USDT",
            timeframe="1m"
        )

        return {
            "status": "success",
            "source": "OKX",
            "count": len(data),
            "candles": data
        }

    except Exception as e:
        return {
            "status": "error",
            "message": str(e)
        }


# ==========================================
# OKX MARKET TICKERS
# ==========================================

async def get_okx_tickers(inst_type):

    async with httpx.AsyncClient(timeout=25) as client:
        response = await client.get(
            OKX_TICKERS_URL,
            params={"instType": inst_type}
        )
        response.raise_for_status()
        result = response.json()

    if result.get("code") != "0":
        raise ValueError(f"OKX ticker error: {result.get('msg')}")

    return result.get("data", [])


# ==========================================
# OKX INSTRUMENT CATALOGUE
# ==========================================

async def get_okx_instruments(inst_type):

    if inst_type not in ("SPOT", "SWAP"):
        raise ValueError("Unsupported OKX instrument type")

    now = time.monotonic()

    async with OKX_INSTRUMENTS_LOCK:
        cached = OKX_INSTRUMENTS_CACHE.get(inst_type)
        cached_time = OKX_INSTRUMENTS_CACHE_TIME.get(inst_type, 0)

        if cached is not None and now - cached_time < OKX_INSTRUMENTS_CACHE_TTL:
            return cached

        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.get(
                OKX_INSTRUMENTS_URL,
                params={"instType": inst_type}
            )
            response.raise_for_status()
            result = response.json()

        if result.get("code") != "0":
            raise ValueError(
                f"OKX instruments error ({inst_type}): {result.get('msg')}"
            )

        instruments = result.get("data", [])

        if not isinstance(instruments, list):
            raise ValueError("Invalid OKX instruments response")

        OKX_INSTRUMENTS_CACHE[inst_type] = instruments
        OKX_INSTRUMENTS_CACHE_TIME[inst_type] = time.monotonic()

        return instruments


def build_unique_coin_map(coins):

    candidates = {}

    for coin in coins:
        symbol = str(coin.get("symbol", "")).strip().upper()
        coin_id = str(coin.get("id", "")).strip()

        if not symbol or not coin_id or symbol in STABLECOINS:
            continue

        candidates.setdefault(symbol, {})
        candidates[symbol][coin_id] = {
            "id": coin_id,
            "name": coin.get("name"),
            "symbol": symbol,
            "rank": coin.get("market_cap_rank")
        }

    unique = {}
    ambiguous = {}

    for symbol, entries in candidates.items():
        if len(entries) == 1:
            unique[symbol] = next(iter(entries.values()))
        else:
            ambiguous[symbol] = list(entries.values())

    return unique, ambiguous


def instrument_matches(instruments, symbol, market_type):

    matches = []

    for instrument in instruments:
        inst_id = str(instrument.get("instId", "")).upper()
        state = str(instrument.get("state", "")).lower()

        if market_type == "SPOT":
            expected_id = f"{symbol}-USDT"
            if inst_id != expected_id:
                continue

            base_ccy = str(instrument.get("baseCcy", "")).upper()
            quote_ccy = str(instrument.get("quoteCcy", "")).upper()

            # Require both the exact instrument ID and metadata currencies.
            metadata_match = (
                base_ccy == symbol and quote_ccy == "USDT"
            )

        else:
            expected_id = f"{symbol}-USDT-SWAP"
            if inst_id != expected_id:
                continue

            settle_ccy = str(instrument.get("settleCcy", "")).upper()
            ct_val_ccy = str(instrument.get("ctValCcy", "")).upper()

            # OKX SWAP metadata may identify the underlying asset through
            # ctValCcy. Do not treat the contract as a token contract address.
            metadata_match = (
                settle_ccy == "USDT" and
                (ct_val_ccy == symbol or ct_val_ccy == "")
            )

        matches.append({
            "instId": inst_id,
            "state": state,
            "metadata_match": metadata_match,
            "baseCcy": instrument.get("baseCcy"),
            "quoteCcy": instrument.get("quoteCcy"),
            "settleCcy": instrument.get("settleCcy"),
            "ctValCcy": instrument.get("ctValCcy")
        })

    return matches


# ==========================================
# TOKEN VALIDATION MODULE
# ==========================================

@app.get("/scanner/validate")
async def scanner_validate(
    limit: int = Query(default=100, ge=1, le=250),
    market: str = Query(
        default="both",
        pattern="^(both|spot|swap)$"
    ),
    refresh: bool = Query(default=False)
):
    """
    Checks CoinGecko symbol uniqueness and verifies that the exact
    USDT instrument exists in the OKX public instrument catalogue.

    IMPORTANT:
    This validates exchange listing metadata, not blockchain token identity.
    OKX public instrument metadata does not expose the token contract address.
    """

    try:
        if refresh:
            COINGECKO_CACHE.pop(int(limit), None)
            COINGECKO_CACHE_TIME.pop(int(limit), None)

            if market in ("both", "spot"):
                OKX_INSTRUMENTS_CACHE.pop("SPOT", None)
                OKX_INSTRUMENTS_CACHE_TIME.pop("SPOT", None)

            if market in ("both", "swap"):
                OKX_INSTRUMENTS_CACHE.pop("SWAP", None)
                OKX_INSTRUMENTS_CACHE_TIME.pop("SWAP", None)

        tasks = [get_coingecko_coins(limit)]

        if market in ("both", "spot"):
            tasks.append(get_okx_instruments("SPOT"))

        if market in ("both", "swap"):
            tasks.append(get_okx_instruments("SWAP"))

        results = await asyncio.gather(*tasks)

        coins = results[0]
        position = 1

        if market == "both":
            spot_instruments = results[position]
            swap_instruments = results[position + 1]
        elif market == "spot":
            spot_instruments = results[position]
            swap_instruments = []
        else:
            spot_instruments = []
            swap_instruments = results[position]

        unique_coins, ambiguous_symbols = build_unique_coin_map(coins)

        report = []

        for symbol, coin in sorted(
            unique_coins.items(),
            key=lambda item: (
                item[1]["rank"] is None,
                item[1]["rank"] or 999999
            )
        ):
            spot_matches = (
                instrument_matches(spot_instruments, symbol, "SPOT")
                if market in ("both", "spot") else []
            )

            swap_matches = (
                instrument_matches(swap_instruments, symbol, "SWAP")
                if market in ("both", "swap") else []
            )

            def summarize(matches):
                if not matches:
                    return {
                        "found": False,
                        "active": False,
                        "instruments": []
                    }

                active = [
                    item for item in matches
                    if item["state"] == "live" and item["metadata_match"]
                ]

                return {
                    "found": True,
                    "active": len(active) > 0,
                    "instruments": matches
                }

            spot_result = summarize(spot_matches)
            swap_result = summarize(swap_matches)

            requested_found = (
                (market in ("both", "spot") and spot_result["active"]) or
                (market in ("both", "swap") and swap_result["active"])
            )

            requested_any_found = (
                (market in ("both", "spot") and spot_result["found"]) or
                (market in ("both", "swap") and swap_result["found"])
            )

            if requested_found:
                status = "MARKET_LISTING_VERIFIED"
            elif requested_any_found:
                status = "REVIEW_METADATA_OR_STATE"
            else:
                status = "NO_MATCHING_OKX_MARKET"

            report.append({
                "name": coin["name"],
                "coingecko_id": coin["id"],
                "symbol": symbol,
                "market_cap_rank": coin["rank"],
                "status": status,
                "spot": spot_result,
                "swap": swap_result,
                "token_identity": {
                    "status": "NOT_PROVEN_BY_OKX_INSTRUMENT_CATALOGUE",
                    "note": (
                        "Ticker and exchange listing checks do not prove "
                        "blockchain token identity. Contract verification "
                        "requires a separate authoritative contract mapping."
                    )
                }
            })

        ambiguous_report = []

        for symbol, entries in sorted(ambiguous_symbols.items()):
            ambiguous_report.append({
                "symbol": symbol,
                "status": "AMBIGUOUS_COINGECKO_SYMBOL",
                "candidates": entries,
                "trading_allowed_by_validation": False
            })

        counts = {
            "market_listing_verified": sum(
                1 for item in report
                if item["status"] == "MARKET_LISTING_VERIFIED"
            ),
            "review_required": sum(
                1 for item in report
                if item["status"] == "REVIEW_METADATA_OR_STATE"
            ),
            "no_matching_okx_market": sum(
                1 for item in report
                if item["status"] == "NO_MATCHING_OKX_MARKET"
            ),
            "ambiguous_symbols": len(ambiguous_report)
        }

        return {
            "status": "success",
            "module": "TOKEN VALIDATION",
            "version": APP_VERSION,
            "sources": {
                "ranking_and_identity_fields": "CoinGecko markets",
                "exchange_instruments": "OKX public instruments API"
            },
            "checked_at_unix": int(time.time()),
            "top_coins_checked": len(coins),
            "unique_symbols_checked": len(unique_coins),
            "market_filter": market,
            "quote_currency": "USDT",
            "validation_scope": [
                "CoinGecko symbol uniqueness within requested ranking",
                "exact OKX instrument ID",
                "instrument quote or settlement currency",
                "OKX instrument state"
            ],
            "important_limitation": (
                "A verified market listing is not proof that the blockchain "
                "token is identical to the CoinGecko asset. Contract identity "
                "is not exposed by the OKX public instruments catalogue."
            ),
            "counts": counts,
            "coins": report,
            "ambiguous": ambiguous_report
        }

    except HTTPException:
        raise

    except httpx.HTTPStatusError as e:
        raise HTTPException(
            status_code=502,
            detail=f"Validation source HTTP error: {e.response.status_code}"
        )

    except httpx.HTTPError as e:
        raise HTTPException(
            status_code=502,
            detail=f"Validation connection error: {str(e)}"
        )

    except Exception as e:
        raise HTTPException(
            status_code=502,
            detail=f"Token validation error: {str(e)}"
        )


# ==========================================
# TOP 100 SCANNER
# ==========================================

@app.get("/scanner/top100")
async def scanner_top100(
    min_volume_usdt: float = Query(default=1000000, ge=0),
    market: str = Query(
        default="both",
        pattern="^(both|spot|swap)$"
    ),
    limit: int = Query(default=100, ge=1, le=250)
):
    try:
        tasks = [get_coingecko_coins(limit)]

        if market in ("both", "spot"):
            tasks.append(get_okx_tickers("SPOT"))

        if market in ("both", "swap"):
            tasks.append(get_okx_tickers("SWAP"))

        results = await asyncio.gather(*tasks)

        coins = results[0]
        position = 1

        if market == "both":
            spot_tickers = results[position]
            swap_tickers = results[position + 1]
        elif market == "spot":
            spot_tickers = results[position]
            swap_tickers = []
        else:
            spot_tickers = []
            swap_tickers = results[position]

        top_coins, ambiguous_symbols = build_unique_coin_map(coins)

        ddef make_market_item(ticker, market_type):
