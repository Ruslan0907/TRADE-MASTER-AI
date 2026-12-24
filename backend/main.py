
import asyncio
import httpx
import os
import time

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware


app = FastAPI(
    title="TRADE MASTER AI",
    version="1.3"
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

# Исключаем стейблкоины из торгового сканера
STABLECOINS = {
    "USDT", "USDC", "BUSD", "DAI", "TUSD",
    "FDUSD", "USDE", "USDS", "USDD", "PYUSD",
    "USDP", "UST", "USTC", "EURC", "EURT",
    "USD1", "GUSD", "FRAX", "USDG"
}

# CoinGecko cache
COINGECKO_CACHE = {}
COINGECKO_CACHE_TIME = {}
COINGECKO_CACHE_TTL = 60
COINGECKO_LOCK = asyncio.Lock()


# ==========================================
# BASIC API
# ==========================================

@app.get("/")
async def home():
    return {
        "name": "TRADE MASTER AI",
        "status": "online",
        "version": "1.3",
        "exchange": "OKX",
        "scanner": "active"
    }


@app.get("/health")
async def health():
    return {
        "status": "healthy",
        "exchange": "OKX"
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
        raise ValueError(
            f"Unsupported timeframe: {timeframe}"
        )

    symbol = symbol.replace("/", "-").upper()

    params = {
        "instId": symbol,
