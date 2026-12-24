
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
        "bar": TIMEFRAMES[timeframe],
        "limit": str(min(max(int(limit), 1), 300))
    }

    async with httpx.AsyncClient(timeout=20) as client:

        response = await client.get(
            OKX_URL,
            params=params
        )

        response.raise_for_status()
        result = response.json()

    if result.get("code") != "0":
        raise ValueError(
            f"OKX error: {result.get('msg')}"
        )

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
            params={
                "instType": inst_type
            }
        )

        response.raise_for_status()
        result = response.json()

    if result.get("code") != "0":
        raise ValueError(
            f"OKX ticker error: {result.get('msg')}"
        )

    return result.get("data", [])


# ==========================================
# TOP 100 SCANNER
# ==========================================

@app.get("/scanner/top100")
async def scanner_top100(

    min_volume_usdt: float = Query(
        default=1000000,
        ge=0
    ),

    market: str = Query(
        default="both",
        pattern="^(both|spot|swap)$"
    ),

    limit: int = Query(
        default=100,
        ge=1,
        le=250
    )
):

    try:

        tasks = [
            get_coingecko_coins(limit)
        ]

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

        # ----------------------------------
        # UNIQUE COINGECKO SYMBOL MAPPING
        # ----------------------------------

        symbol_candidates = {}

        for coin in coins:

            symbol = str(
                coin.get("symbol", "")
            ).strip().upper()

            coin_id = str(
                coin.get("id", "")
            ).strip()

            if not symbol or not coin_id:
                continue

            if symbol in STABLECOINS:
                continue

            if symbol not in symbol_candidates:
                symbol_candidates[symbol] = {}

            # Используем ID как уникальный ключ.
            # Повтор одного и того же ID не считается конфликтом.
            symbol_candidates[symbol][coin_id] = {
                "name": coin.get("name"),
                "id": coin_id,
                "rank": coin.get("market_cap_rank")
            }

        # Разрешаем только символы,
        # которые принадлежат одной монете CoinGecko.
        top_coins = {}
        ambiguous_symbols = []

        for symbol, candidates in symbol_candidates.items():

            if len(candidates) == 1:
                top_coins[symbol] = next(
                    iter(candidates.values())
                )

            else:
                ambiguous_symbols.append(symbol)

        # ----------------------------------
        # MARKET ITEM
        # ----------------------------------

        def make_market_item(ticker, market_type):

            inst_id = ticker.get("instId", "")

            if market_type == "spot":

                suffix = "-USDT"

                if not inst_id.endswith(suffix):
                    return None

                symbol = inst_id[:-len(suffix)]

            else:

                suffix = "-USDT-SWAP"

                if not inst_id.endswith(suffix):
                    return None

                symbol = inst_id[:-len(suffix)]

            if not symbol or symbol in STABLECOINS:
                return None

            # Неоднозначные символы отсутствуют в top_coins
            coin = top_coins.get(symbol)

            if not coin:
                return None

            try:

                last = float(ticker.get("last", 0))
                volume = float(ticker.get("volCcy24h", 0))
                open_price = float(ticker.get("open24h", 0))

                if last <= 0 or volume <= 0:
                    return None

                if market_type == "spot":
                    volume_usdt = volume
                else:
                    volume_usdt = volume * last

                if volume_usdt < min_volume_usdt:
                    return None

                change_pct = 0

                if open_price > 0:
                    change_pct = (
                        (last - open_price) / open_price
                    ) * 100

                return {
                    "name": coin["name"],
                    "coingecko_id": coin["id"],
                    "market_cap_rank": coin["rank"],
                    "symbol": symbol,
                    "instId": inst_id,
                    "market": market_type.upper(),
                    "quote": "USDT",
                    "price": last,
                    "change_24h_percent": round(
                        change_pct, 4
                    ),
                    "volume_24h_usdt": round(
                        volume_usdt, 2
                    )
                }

            except (TypeError, ValueError):
                return None

        # ----------------------------------
        # BUILD SPOT AND SWAP RESULTS
        # ----------------------------------

        spot_results = []
        swap_results = []

        for ticker in spot_tickers:

            item = make_market_item(ticker, "spot")

            if item:
                spot_results.append(item)

        for ticker in swap_tickers:

            item = make_market_item(ticker, "swap")

            if item:
                swap_results.append(item)

        spot_results.sort(
            key=lambda x: x["volume_24h_usdt"],
            reverse=True
        )

        swap_results.sort(
            key=lambda x: x["volume_24h_usdt"],
            reverse=True
        )

        return {
            "status": "success",
            "scanner": "TRADE MASTER AI",
            "version": "1.3",
            "source": {
                "ranking": "CoinGecko",
                "markets": "OKX"
            },
            "top_coins_checked": len(coins),
            "mapping": {
                "method": "unique CoinGecko symbol",
                "unique_symbols": len(top_coins),
                "ambiguous_symbols_skipped": len(
                    ambiguous_symbols
                ),
                "ambiguous_symbols": sorted(
                    ambiguous_symbols
                )
            },
            "minimum_volume_usdt": min_volume_usdt,
            "market_filter": market,
            "quote_currency": "USDT",
            "results": {
                "spot": {
                    "count": len(spot_results),
                    "coins": spot_results
                },
                "swap": {
                    "count": len(swap_results),
                    "coins": swap_results
                }
            },
            "total_markets_found": (
                len(spot_results) +
                len(swap_results)
            )
        }

    except HTTPException:
        raise

    except httpx.HTTPStatusError as e:

        raise HTTPException(
            status_code=502,
            detail=f"Market data HTTP error: {e.response.status_code}"
        )

    except httpx.HTTPError as e:

        raise HTTPException(
            status_code=502,
            detail=f"Market data connection error: {str(e)}"
        )

    except Exception as e:

        raise HTTPException(
            status_code=502,
            detail=f"Scanner error: {str(e)}"
        )


# ==========================================
# SCANNER HEALTH CHECK
# ==========================================

@app.get("/scanner/health")
async def scanner_health():

    return {
        "scanner": "TRADE MASTER AI",
        "status": "ready",
        "exchange": "OKX",
        "ranking_source": "CoinGecko",
        "coingecko_key_configured": bool(COINGECKO_API_KEY),
        "markets": ["SPOT", "SWAP"],
        "quote_currency": "USDT",
        "minimum_volume_usdt": 1000000,
        "mapping_method": "unique CoinGecko symbol"
    }
