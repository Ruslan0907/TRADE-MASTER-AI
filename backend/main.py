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

STABLECOINS = {
    "USDT", "USDC", "BUSD", "DAI", "TUSD", "RLUSD",
    "FDUSD", "USDE", "USDS", "USDD", "PYUSD",
    "USDP", "UST", "USTC", "EURC", "EURT",
    "USD1", "GUSD", "FRAX", "USDG", "USDX",
    "USDK", "USDS", "SUSD", "LUSD", "CRVUSD",
    "USDX", "USDB", "USDA", "EURS", "AGEUR"
}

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
# COINGECKO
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
    import math

    if timeframe not in TIMEFRAMES:
        raise ValueError(f"Unsupported timeframe: {timeframe}")

    symbol = symbol.replace("/", "-").upper()

    params = {
        "instId": symbol,
        "bar": TIMEFRAMES[timeframe],
        "limit": str(limit)
    }

    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.get(OKX_URL, params=params)
        response.raise_for_status()
        payload = response.json()

    if not isinstance(payload, dict) or payload.get("code") != "0":
        message = (
            payload.get("msg", "OKX candle request failed")
            if isinstance(payload, dict)
            else "Invalid OKX response"
        )
        raise ValueError(message)

    rows = payload.get("data", [])

    if not isinstance(rows, list):
        raise ValueError("Invalid OKX candle data")

    candles = []

    for row in reversed(rows):
        if not isinstance(row, (list, tuple)) or len(row) < 9:
            continue

        if row[8] != "1":
            continue

        try:
            timestamp = int(row[0])
            open_price = float(row[1])
            high = float(row[2])
            low = float(row[3])
            close = float(row[4])
            volume = float(row[5])

            numeric_values = (
                open_price,
                high,
                low,
                close,
                volume
            )

            if timestamp <= 0:
                continue

            if not all(math.isfinite(value) for value in numeric_values):
                continue

            if min(open_price, high, low, close) <= 0:
                continue

            if volume < 0:
                continue

            if high < low:
                continue

            if not (low <= open_price <= high):
                continue

            if not (low <= close <= high):
                continue

        except (TypeError, ValueError, OverflowError):
            continue

        candles.append({
            "timestamp": timestamp,
            "open": open_price,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume
        })

    return candles




@app.get("/market/ohlcv")
async def market_ohlcv(
    symbol: str = Query(default="BTC/USDT"),
    timeframe: str = Query(default="15m"),
    limit: int = Query(default=200, ge=1, le=300)
):
    try:
        candles = await okx_fallback(
            limit=limit,
            symbol=symbol,
            timeframe=timeframe
        )
        return {
            "exchange": "OKX",
            "symbol": symbol.replace("/", "-").upper(),
            "timeframe": timeframe,
            "count": len(candles),
            "candles": candles
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except httpx.HTTPStatusError as e:
        raise HTTPException(
            status_code=502,
            detail=f"OKX HTTP error: {e.response.status_code}"
        )
    except httpx.HTTPError as e:
        raise HTTPException(
            status_code=502,
            detail=f"OKX connection error: {str(e)}"
        )
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"OKX error: {str(e)}")


@app.get("/test-candles")
async def test_candles():
    try:
        candles = await okx_fallback(
            limit=5,
            symbol="BTC-USDT",
            timeframe="1m"
        )
        return {
            "status": "success",
            "exchange": "OKX",
            "symbol": "BTC-USDT",
            "timeframe": "1m",
            "count": len(candles),
            "candles": candles
        }
    except Exception as e:
        raise HTTPException(status_code=502, detail=str(e))


# ==========================================
# OKX TICKERS / SCANNER HELPERS
# ==========================================


async def get_okx_tickers(inst_type):
    params = {"instType": inst_type}

    async with httpx.AsyncClient(timeout=25) as client:
        response = await client.get(
            OKX_TICKERS_URL,
            params=params
        )
        response.raise_for_status()
        payload = response.json()

    if not isinstance(payload, dict):
        raise ValueError(
            f"Invalid OKX {inst_type} response format"
        )

    if payload.get("code") != "0":
        raise ValueError(
            f"OKX {inst_type} ticker error: "
            f"{payload.get('msg', 'unknown error')}"
        )

    data = payload.get("data")

    if not isinstance(data, list):
        raise ValueError(
            f"Invalid OKX {inst_type} ticker data"
        )

    return data


def safe_float(value, default=0.0):
    import math

    try:
        number = float(value)

        if not math.isfinite(number):
            return default

        return number

    except (TypeError, ValueError, OverflowError):
        return default


def build_coin_map(coins):
    """
    Build a unique CoinGecko symbol map.
    Ignore malformed entries.
    """

    if not isinstance(coins, list):
        raise ValueError("Invalid CoinGecko coins format")

    grouped = {}

    for coin in coins:
        if not isinstance(coin, dict):
            continue

        symbol = str(
            coin.get("symbol", "")
        ).upper().strip()

        coin_id = str(
            coin.get("id", "")
        ).strip()

        if not symbol or not coin_id:
            continue

        if symbol in STABLECOINS:
            continue

        grouped.setdefault(symbol, {})
        grouped[symbol][coin_id] = coin

    unique = {}
    ambiguous = []

    for symbol, ids in grouped.items():
        if len(ids) == 1:
            unique[symbol] = next(iter(ids.values()))
        else:
            ambiguous.append(symbol)

    return unique, sorted(ambiguous)


def parse_okx_ticker(
    ticker,
    market,
    coin_map,
    min_volume_usdt
):
    import math

    if not isinstance(ticker, dict):
        return None

    if not isinstance(coin_map, dict):
        return None

    inst_id = str(
        ticker.get("instId", "")
    ).upper().strip()

    last = safe_float(ticker.get("last"))
    open_24h = safe_float(ticker.get("open24h"))
    vol_ccy_24h = safe_float(
        ticker.get("volCcy24h")
    )

    if market == "spot":
        suffix = "-USDT"

        if not inst_id.endswith(suffix):
            return None

        base_symbol = inst_id[:-len(suffix)]
        volume_usdt = vol_ccy_24h

    elif market == "swap":
        suffix = "-USDT-SWAP"

        if not inst_id.endswith(suffix):
            return None

        base_symbol = inst_id[:-len(suffix)]
        volume_usdt = vol_ccy_24h * last

    else:
        return None

    if not math.isfinite(volume_usdt):
        return None

    if not base_symbol or base_symbol in STABLECOINS:
        return None

    coin = coin_map.get(base_symbol)

    if not isinstance(coin, dict):
        return None

    if (
        last <= 0
        or vol_ccy_24h <= 0
        or volume_usdt < min_volume_usdt
    ):
        return None

    change = 0.0

    if open_24h > 0:
        change = ((last - open_24h) / open_24h) * 100

        if not math.isfinite(change):
            return None

    return {
        "name": coin.get("name", base_symbol),
        "coingecko_id": coin.get("id"),
        "rank": coin.get("market_cap_rank"),
        "symbol": base_symbol,
        "instId": inst_id,
        "market": market,
        "quote": "USDT",
        "price": last,
        "change_24h_percent": round(change, 4),
        "volume_24h_usdt": round(volume_usdt, 2)
    }



# ==========================================
# TOP 100 SCANNER
# ==========================================

@app.get("/scanner/top100")
async def scanner_top100(
    limit: int = Query(default=100, ge=1, le=250),
    min_volume_usdt: float = Query(default=1000000, ge=0),
    market: str = Query(default="both", pattern="^(both|spot|swap)$")
):
    try:
        coins = await get_coingecko_coins(limit)
        coin_map, ambiguous_symbols = build_coin_map(coins)

        requested = []
        if market in ("both", "spot"):
            requested.append(("spot", "SPOT"))
        if market in ("both", "swap"):
            requested.append(("swap", "SWAP"))

        ticker_results = await asyncio.gather(
            *(get_okx_tickers(inst_type) for _, inst_type in requested),
            return_exceptions=True
        )

        results = {
            "spot": {"count": 0, "coins": []},
            "swap": {"count": 0, "coins": []}
        }

        errors = {}

        for (market_name, inst_type), ticker_data in zip(requested, ticker_results):
            if isinstance(ticker_data, Exception):
                errors[market_name] = str(ticker_data)
                continue

            found = []
            for ticker in ticker_data:
                item = parse_okx_ticker(
                    ticker=ticker,
                    market=market_name,
                    coin_map=coin_map,
                    min_volume_usdt=min_volume_usdt
                )
                if item is not None:
                    found.append(item)

            found.sort(
                key=lambda item: item["volume_24h_usdt"],
                reverse=True
            )

            results[market_name] = {
                "count": len(found),
                "coins": found
            }

        if errors and len(errors) == len(requested):
            raise HTTPException(
                status_code=502,
                detail={"message": "Unable to load OKX markets", "errors": errors}
            )

        return {
            "status": "partial" if errors else "success",
            "scanner": "TRADE MASTER AI",
            "version": "1.3",
            "source": {
                "ranking": "CoinGecko",
                "markets": "OKX"
            },
            "top_coins_checked": len(coins),
            "mapping": {
                "method": "unique CoinGecko symbol",
                "unique_symbols": len(coin_map),
                "ambiguous_symbols_skipped": len(ambiguous_symbols),
                "ambiguous_symbols": ambiguous_symbols
            },
            "minimum_volume_usdt": min_volume_usdt,
            "market_filter": market,
            "quote_currency": "USDT",
            "results": results,
            "total_markets_found": (
                results["spot"]["count"] + results["swap"]["count"]
            ),
            "errors": errors
        }

    except HTTPException:
        raise
    except httpx.HTTPStatusError as e:
        raise HTTPException(
            status_code=502,
            detail=f"External API HTTP error: {e.response.status_code}"
        )
    except httpx.HTTPError as e:
        raise HTTPException(
            status_code=502,
            detail=f"External API connection error: {str(e)}"
        )
    except Exception as e:
        raise HTTPException(
            status_code=502,
            detail=f"Scanner error: {str(e)}"
        )


@app.get("/scanner/health")
async def scanner_health():
    return {
        "status": "ready",
        "scanner": "TRADE MASTER AI",
        "version": "1.3",
        "ranking_source": "CoinGecko",
        "market_source": "OKX",
        "markets": ["SPOT", "SWAP"],
        "quote_currency": "USDT",
        "minimum_volume_usdt": 1000000,
        "stablecoins_excluded": True,
        "coingecko_api_key_configured": bool(COINGECKO_API_KEY)
    }

# ==============================
# AI MARKET ANALYSIS
# ==============================

ANALYSIS_TIMEFRAMES = {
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


@app.get("/analysis")
async def ai_market_analysis(
    symbol: str = Query(..., description="Coin symbol, for example BTC"),
    market: str = Query("both", description="spot, swap or both"),
):
    symbol = symbol.upper().strip()
    market = market.lower().strip()

    if market not in ("spot", "swap", "both"):
        raise HTTPException(
            status_code=400,
            detail="Market must be spot, swap or both"
        )

    if not symbol.isalnum():
        raise HTTPException(
            status_code=400,
            detail="Invalid symbol"
        )

    def calculate_ema(values, period):
        if len(values) < period:
            return []

        result = [None] * (period - 1)
        result.append(sum(values[:period]) / period)

        multiplier = 2 / (period + 1)

        for value in values[period:]:
            result.append(
                value * multiplier
                + result[-1] * (1 - multiplier)
            )

        return result

   
    def calculate_rsi(values, period=14):
        if len(values) <= period:
            return None

        gains = []
        losses = []

        for i in range(1, len(values)):
            change = values[i] - values[i - 1]
            gains.append(max(change, 0))
            losses.append(max(-change, 0))

        avg_gain = sum(gains[:period]) / period
        avg_loss = sum(losses[:period]) / period

        for i in range(period, len(gains)):
            avg_gain = (
                avg_gain * (period - 1) + gains[i]
            ) / period

            avg_loss = (
                avg_loss * (period - 1) + losses[i]
            ) / period

        if avg_gain == 0 and avg_loss == 0:
            return 50.0

        if avg_loss == 0:
            return 100.0

        if avg_gain == 0:
            return 0.0

        rs = avg_gain / avg_loss
        return round(100 - (100 / (1 + rs)), 2)

        
    def calculate_atr(candles, period=14):
        if len(candles) <= period:
            return None

        true_ranges = []

        for i in range(1, len(candles)):
            high = candles[i]["high"]
            low = candles[i]["low"]
            previous_close = candles[i - 1]["close"]

            true_range = max(
                high - low,
                abs(high - previous_close),
                abs(low - previous_close)
            )

            true_ranges.append(true_range)

        atr = sum(true_ranges[:period]) / period

        for value in true_ranges[period:]:
            atr = (
                atr * (period - 1) + value
            ) / period

        return round(atr, 8)
        

       
    def calculate_indicators(candles):
        import math

        if not isinstance(candles, (list, tuple)):
            raise ValueError("Invalid candles format")

        if len(candles) < 200:
            raise ValueError(
                f"Not enough closed candles: {len(candles)}"
            )

        validated_candles = []
        previous_timestamp = None

        for index, candle in enumerate(candles):
            if not isinstance(candle, dict):
                raise ValueError(
                    f"Invalid candle at index {index}"
                )

            try:
                timestamp = int(candle["timestamp"])
                open_price = float(candle["open"])
                high = float(candle["high"])
                low = float(candle["low"])
                close = float(candle["close"])
                volume = float(candle["volume"])

            except (KeyError, TypeError, ValueError, OverflowError):
                raise ValueError(
                    f"Invalid candle values at index {index}"
                )

            numeric_values = (
                open_price,
                high,
                low,
                close,
                volume
            )

            if timestamp <= 0:
                raise ValueError(
                    f"Invalid candle timestamp at index {index}"
                )

            if not all(math.isfinite(value) for value in numeric_values):
                raise ValueError(
                    f"Non-finite candle value at index {index}"
                )

            if min(open_price, high, low, close) <= 0:
                raise ValueError(
                    f"Non-positive price at index {index}"
                )

            if volume < 0:
                raise ValueError(
                    f"Negative volume at index {index}"
                )

            if high < low:
                raise ValueError(
                    f"Invalid candle high/low at index {index}"
                )

            if not (low <= open_price <= high):
                raise ValueError(
                    f"Invalid candle open at index {index}"
                )

            if not (low <= close <= high):
                raise ValueError(
                    f"Invalid candle close at index {index}"
                )

            if (
                previous_timestamp is not None
                and timestamp <= previous_timestamp
            ):
                raise ValueError(
                    "Candle timestamps are not strictly increasing"
                )

            previous_timestamp = timestamp

            validated_candles.append({
                "timestamp": timestamp,
                "open": open_price,
                "high": high,
                "low": low,
                "close": close,
                "volume": volume
            })

        closes = [
            candle["close"]
            for candle in validated_candles
        ]

        volumes = [
            candle["volume"]
            for candle in validated_candles
        ]

        ema20 = calculate_ema(closes, 20)
        ema50 = calculate_ema(closes, 50)
        ema200 = calculate_ema(closes, 200)

        ema12 = calculate_ema(closes, 12)
        ema26 = calculate_ema(closes, 26)

        macd_values = [
            ema12[i] - ema26[i]
            for i in range(len(closes))
            if ema12[i] is not None
            and ema26[i] is not None
        ]

        signal_values = calculate_ema(macd_values, 9)

        macd = macd_values[-1]
        signal = signal_values[-1]

        recent_candles = validated_candles[-50:]

        support = min(
            candle["low"]
            for candle in recent_candles
        )

        resistance = max(
            candle["high"]
            for candle in recent_candles
        )

        swing_lows = []
        swing_highs = []

        for i in range(2, len(recent_candles) - 2):
            current_low = recent_candles[i]["low"]
            current_high = recent_candles[i]["high"]

            previous_lows = [
                recent_candles[j]["low"]
                for j in (i - 2, i - 1)
            ]

            next_lows = [
                recent_candles[j]["low"]
                for j in (i + 1, i + 2)
            ]

            previous_highs = [
                recent_candles[j]["high"]
                for j in (i - 2, i - 1)
            ]

            next_highs = [
                recent_candles[j]["high"]
                for j in (i + 1, i + 2)
            ]

            if (
                current_low < min(previous_lows)
                and current_low <= min(next_lows)
            ):
                swing_lows.append(current_low)

            if (
                current_high > max(previous_highs)
                and current_high >= max(next_highs)
            ):
                swing_highs.append(current_high)

        current_price = closes[-1]

        swing_support = max(
            (
                level
                for level in swing_lows
                if level < current_price
            ),
            default=None
        )

        swing_resistance = min(
            (
                level
                for level in swing_highs
                if level > current_price
            ),
            default=None
        )

        current_volume = volumes[-1]

        previous_volumes = volumes[-21:-1]

        average_volume = (
            sum(previous_volumes) / len(previous_volumes)
        ) if previous_volumes else 0


        atr14 = calculate_atr(
            validated_candles,
            14
        )
        atr50 = calculate_atr(
            validated_candles,
            50
        )

        atr_volatility_ratio = (
            round(atr14 / atr50, 4)
            if atr14 is not None
            and atr50 is not None
            and atr50 > 0
            else None
        )

        if ema20[-1] > ema50[-1] > ema200[-1]:
            trend = "BULLISH"
        elif ema20[-1] < ema50[-1] < ema200[-1]:
            trend = "BEARISH"
        else:
            trend = "NEUTRAL"

        return {
            "price": current_price,
            "trend": trend,
            "ema": {
                "ema20": round(ema20[-1], 8),
                "ema50": round(ema50[-1], 8),
                "ema200": round(ema200[-1], 8)
            },
            "rsi14": calculate_rsi(closes),
            "macd": {
                "macd": round(macd, 8),
                "signal": round(signal, 8),
                "histogram": round(macd - signal, 8)
            },
            "volume": {
                "current": current_volume,
                "average20": round(average_volume, 8),
                "ratio": round(
                    current_volume / average_volume, 2
                ) if average_volume > 0 else None
            },
            "support": support,
            "resistance": resistance,
            "swing_support": swing_support,
            "swing_resistance": swing_resistance,
            "atr14": atr14,
            "atr50": atr50,
            "atr_volatility_ratio": atr_volatility_ratio,
            "candles_used": len(validated_candles)
        }

     
    # MARKET REGIME DETECTION ENGINE 2.0

    def detect_market_regime(indicators):

        reasons = []

        # INPUT VALIDATION

        if not isinstance(indicators, dict):
            return {
                "regime": "TRANSITION",
                "confidence": 0,
                "volatility": "UNKNOWN",
                "volatility_ratio": None,
                "reasons": [
                    "Некорректная структура индикаторов",
                    "Недостаточно данных для оценки волатильности"
                ]
            }

        ema = indicators.get("ema")

        if not isinstance(ema, dict):
            ema = {}

        macd = indicators.get("macd")

        if not isinstance(macd, dict):
            macd = {}

        price = safe_float(
            indicators.get("price"),
            default=None
        )

        ema20 = safe_float(
            ema.get("ema20"),
            default=None
        )

        ema50 = safe_float(
            ema.get("ema50"),
            default=None
        )

        ema200 = safe_float(
            ema.get("ema200"),
            default=None
        )

        rsi = safe_float(
            indicators.get("rsi14"),
            default=None
        )

        macd_hist = safe_float(
            macd.get("histogram"),
            default=None
        )

        # VOLATILITY CLASSIFICATION

        volatility_raw = indicators.get(
            "atr_volatility_ratio"
        )

        volatility_ratio = (
            safe_float(volatility_raw, default=None)
            if volatility_raw is not None
            else None
        )

        if (
            volatility_ratio is None
            or volatility_ratio <= 0
        ):
            volatility = "UNKNOWN"
            volatility_ratio_output = None
            volatility_reason = (
                "Недостаточно данных для оценки волатильности"
            )

        elif volatility_ratio >= 1.5:
            volatility = "HIGH"
            volatility_ratio_output = volatility_ratio
            volatility_reason = (
                "Высокая волатильность: ATR14 значительно выше ATR50"
            )

        elif volatility_ratio >= 1.25:
            volatility = "ELEVATED"
            volatility_ratio_output = volatility_ratio
            volatility_reason = (
                "Повышенная волатильность: ATR14 выше ATR50"
            )

        else:
            volatility = "NORMAL"
            volatility_ratio_output = volatility_ratio
            volatility_reason = "Нормальная волатильность"

        # DATA VALIDATION

        if (
            price is None
            or price <= 0
            or ema20 is None
            or ema20 <= 0
            or ema50 is None
            or ema50 <= 0
            or ema200 is None
            or ema200 <= 0
            or rsi is None
            or macd_hist is None
        ):
            reasons.append(
                "Недостаточно корректных данных для определения режима рынка"
            )
            reasons.append(volatility_reason)

            return {
                "regime": "TRANSITION",
                "confidence": 0,
                "volatility": volatility,
                "volatility_ratio": volatility_ratio_output,
                "reasons": reasons
            }

        if not 0 <= rsi <= 100:
            reasons.append(
                "Некорректное значение RSI"
            )
            reasons.append(volatility_reason)

            return {
                "regime": "TRANSITION",
                "confidence": 0,
                "volatility": volatility,
                "volatility_ratio": volatility_ratio_output,
                "reasons": reasons
            }

        # TREND CONFIRMATION

        bullish_conditions = [
            ema20 > ema50,
            ema50 > ema200,
            price > ema20,
            rsi >= 52,
            macd_hist > 0
        ]

        bearish_conditions = [
            ema20 < ema50,
            ema50 < ema200,
            price < ema20,
            rsi <= 48,
            macd_hist < 0
        ]

        bullish_score = sum(bullish_conditions)
        bearish_score = sum(bearish_conditions)

        regime = "TRANSITION"
        confidence = 50

        # BULLISH TREND

        if (
            ema20 > ema50 > ema200
            and price > ema20
            and bullish_score >= 4
        ):
            regime = "TRENDING_UP"

            confidence = min(
                95,
                55 + bullish_score * 8
            )

            reasons.append(
                "EMA подтверждают восходящий тренд"
            )

            if rsi >= 52:
                reasons.append(
                    "RSI поддерживает рост"
                )

            if macd_hist > 0:
                reasons.append(
                    "MACD подтверждает импульс"
                )

        # BEARISH TREND

        elif (
            ema20 < ema50 < ema200
            and price < ema20
            and bearish_score >= 4
        ):
            regime = "TRENDING_DOWN"

            confidence = min(
                95,
                55 + bearish_score * 8
            )

            reasons.append(
                "EMA подтверждают нисходящий тренд"
            )

            if rsi <= 48:
                reasons.append(
                    "RSI поддерживает снижение"
                )

            if macd_hist < 0:
                reasons.append(
                    "MACD подтверждает импульс"
                )

        # RANGING MARKET

        else:
            ema_spread = (
                (
                    max(ema20, ema50, ema200)
                    - min(ema20, ema50, ema200)
                ) / price
            ) * 100

            macd_relative = (
                abs(macd_hist) / price
            ) * 100

            if (
                ema_spread <= 0.5
                and 45 <= rsi <= 55
                and macd_relative <= 0.05
            ):
                regime = "RANGING"
                confidence = 85

                reasons.extend([
                    "EMA расположены близко друг к другу",
                    "RSI находится в нейтральной зоне",
                    "MACD не показывает сильного импульса"
                ])

            else:
                regime = "TRANSITION"
                confidence = 50

                reasons.append(
                    "Нет достаточного подтверждения тренда или диапазона"
                )

        # VOLATILITY IS INDEPENDENT FROM MARKET REGIME

        reasons.append(volatility_reason)
        return {
            "regime": regime,
            "confidence": confidence,
            "volatility": volatility,
            "volatility_ratio": volatility_ratio_output,
            "reasons": reasons
        }

    markets_to_check = (

        ["spot", "swap"] if market == "both" else [market]
    )

    results = {}
    errors = {}

    semaphore = asyncio.Semaphore(4)

    async def analyze_one(current_market, timeframe):
        if current_market == "spot":
            inst_id = f"{symbol}-USDT"
        else:
            inst_id = f"{symbol}-USDT-SWAP"

        try:
            async with semaphore:
                candles = await okx_fallback(
                    limit=300,
                    symbol=inst_id,
                    timeframe=timeframe
                )

            indicators = calculate_indicators(candles)

            indicators["market_regime"] = (
                detect_market_regime(indicators)
            )

            return current_market, timeframe, {
                "instId": inst_id,
                "timeframe": timeframe,
                "indicators": indicators
            }, None

        except Exception as exc:
            return current_market, timeframe, None, str(exc)

    tasks = [
        analyze_one(current_market, timeframe)
        for current_market in markets_to_check
        for timeframe in ANALYSIS_TIMEFRAMES
    ]

    completed = await asyncio.gather(*tasks)

    for current_market, timeframe, data, error in completed:
        if current_market not in results:
            results[current_market] = {}

        if current_market not in errors:
            errors[current_market] = {}

        if data is not None:
            results[current_market][timeframe] = data
        else:
            errors[current_market][timeframe] = error

    errors = {
        key: value
        for key, value in errors.items()
        if value
    }
    # CURRENT MARKET PRICE — OKX TICKER

    current_market_prices = {}

    ticker_tasks = [
        get_okx_tickers(
            "SPOT" if current_market == "spot" else "SWAP"
        )
        for current_market in markets_to_check
    ]

    ticker_results = await asyncio.gather(
        *ticker_tasks,
        return_exceptions=True
    )

    for current_market, ticker_data in zip(
        markets_to_check,
        ticker_results
    ):
        current_market_prices[current_market] = None

        if isinstance(ticker_data, Exception):
            continue

        expected_inst_id = (
            f"{symbol}-USDT"
            if current_market == "spot"
            else f"{symbol}-USDT-SWAP"
        )

        for ticker in ticker_data:
            if ticker.get("instId") == expected_inst_id:
                last_price = safe_float(ticker.get("last"))

                if last_price > 0:
                    current_market_prices[current_market] = last_price

                break

        
    signals = {}


    
    for current_market, timeframe_data in results.items():
        bullish = 0
        bearish = 0
        total = 0
        details = []

        short_bullish = 0
        short_bearish = 0
        long_bullish = 0
        long_bearish = 0

        short_trend_bullish = 0
        short_trend_bearish = 0
        long_trend_bullish = 0
        long_trend_bearish = 0

        short_count = 0
        long_count = 0
        volume_confirmations = 0

        short_neutral = 0
        long_neutral = 0

        short_rsi_bullish = 0
        short_rsi_bearish = 0
        long_rsi_bullish = 0
        long_rsi_bearish = 0

        short_macd_bullish = 0
        short_macd_bearish = 0
        long_macd_bullish = 0
        long_macd_bearish = 0

        long_timeframes = []
        short_timeframes = []
        neutral_timeframes = []

        for timeframe, data in timeframe_data.items():
            indicators = data["indicators"]

            trend = indicators["trend"]
            rsi = indicators["rsi14"]
            macd_hist = indicators["macd"]["histogram"]
            volume_ratio = indicators["volume"]["ratio"]

            score = 0

            is_short = timeframe in (
                "1m", "3m", "5m", "15m", "30m", "1h"
            )

            if is_short:
                short_count += 1
            else:
                long_count += 1

            if trend == "BULLISH":
                score += 2
                bullish += 2

                if is_short:
                    short_bullish += 2
                    short_trend_bullish += 2
                else:
                    long_bullish += 2
                    long_trend_bullish += 2

            elif trend == "BEARISH":
                score -= 2
                bearish += 2

                if is_short:
                    short_bearish += 2
                    short_trend_bearish += 2
                else:
                    long_bearish += 2
                    long_trend_bearish += 2

            else:
                if is_short:
                    short_neutral += 1
                else:
                    long_neutral += 1

            if rsi is not None:
                if rsi > 55:
                    score += 1
                    bullish += 1

                    if is_short:
                        short_bullish += 1
                        short_rsi_bullish += 1
                    else:
                        long_bullish += 1
                        long_rsi_bullish += 1

                elif rsi < 45:
                    score -= 1
                    bearish += 1

                    if is_short:
                        short_bearish += 1
                        short_rsi_bearish += 1
                    else:
                        long_bearish += 1
                        long_rsi_bearish += 1

            if macd_hist > 0:
                score += 1
                bullish += 1

                if is_short:
                    short_bullish += 1
                    short_macd_bullish += 1
                else:
                    long_bullish += 1
                    long_macd_bullish += 1

            elif macd_hist < 0:
                score -= 1
                bearish += 1

                if is_short:
                    short_bearish += 1
                    short_macd_bearish += 1
                else:
                    long_bearish += 1
                    long_macd_bearish += 1

            if volume_ratio is not None and volume_ratio >= 1.2:
                volume_confirmations += 1

            total += 4

            details.append({
                "timeframe": timeframe,
                "score": score
            })
            if score > 0:
                long_timeframes.append(timeframe)
            elif score < 0:
                short_timeframes.append(timeframe)
            else:
                neutral_timeframes.append(timeframe)

        
        short_momentum_bullish = (
            short_rsi_bullish + short_macd_bullish
        )

        short_momentum_bearish = (
            short_rsi_bearish + short_macd_bearish
        )

        long_momentum_bullish = (
            long_rsi_bullish + long_macd_bullish
        )

        long_momentum_bearish = (
            long_rsi_bearish + long_macd_bearish
        )

        momentum_bullish = (
            short_momentum_bullish + long_momentum_bullish
        )

        momentum_bearish = (
            short_momentum_bearish + long_momentum_bearish
        )

        trend_conflict = (
            (
                short_trend_bullish > short_trend_bearish
                and long_trend_bearish > long_trend_bullish
            )
            or
            (
                short_trend_bearish > short_trend_bullish
                and long_trend_bullish > long_trend_bearish
            )
        )

        momentum_conflict = (
            (
                short_momentum_bullish > short_momentum_bearish
                and long_momentum_bearish > long_momentum_bullish
            )
            or
            (
                short_momentum_bearish > short_momentum_bullish
                and long_momentum_bullish > long_momentum_bearish
            )
        )

        strength = round(
            max(bullish, bearish) / total * 100
        ) if total else 0
        long_strength = round(
            bullish / total * 100
        ) if total else 0

        short_strength = round(
            bearish / total * 100
        )if total else 0

      
        # SIGNAL QUALITY ENGINE 2.1

        expected_timeframes = len(ANALYSIS_TIMEFRAMES)

        trend_capacity = expected_timeframes * 2
        momentum_capacity = expected_timeframes * 2

        trend_quality = (
            max(
                short_trend_bullish + long_trend_bullish,
                short_trend_bearish + long_trend_bearish
            ) / trend_capacity * 100
        ) if trend_capacity else 0

        momentum_quality = (
            max(momentum_bullish, momentum_bearish)
            / momentum_capacity * 100
        ) if momentum_capacity else 0

        volume_quality = (
            volume_confirmations
            / expected_timeframes * 100
        ) if expected_timeframes else 0

        signal_quality = round(
            trend_quality * 0.40
            + momentum_quality * 0.35
            + volume_quality * 0.25
        )

        if trend_conflict:
            signal_quality -= 10

        if momentum_conflict:
            signal_quality -= 10

        signal_quality = max(
            0, min(100, signal_quality)
        )

        direction = "WAIT"

        if long_bullish > long_bearish:
            direction = "LONG"
        elif long_bearish > long_bullish:
            direction = "SHORT"

        market_direction = "WAIT"

        if bullish > bearish:
            market_direction = "LONG"
        elif bearish > bullish:
            market_direction = "SHORT"

        direction_conflict = (
            market_direction != "WAIT"
            and direction != "WAIT"
            and market_direction != direction
        )

        # SIGNAL EXPLANATION ENGINE 2.0

        explanation = []
        if direction_conflict:
            explanation.append(
                "Конфликт направлений: долгосрочный баланс "
                "и общее направление рынка противоречат друг другу. "
                "Вход заблокирован до устранения конфликта."
            )

        if long_timeframes:
            explanation.append(
                "Бычий баланс поддерживают таймфреймы: "
                + ", ".join(long_timeframes) + "."
            )

        if short_timeframes:
            explanation.append(
                "Медвежий баланс поддерживают таймфреймы: "
                + ", ".join(short_timeframes) + "."
            )

        if neutral_timeframes:
            explanation.append(
                "Нейтральные таймфреймы: "
                + ", ".join(neutral_timeframes) + "."
            )

        if trend_conflict:
            explanation.append(
                "Краткосрочный и долгосрочный тренды противоречат друг другу."
            )
        elif short_trend_bullish > short_trend_bearish and long_trend_bullish > long_trend_bearish:
            explanation.append(
                "Краткосрочный и долгосрочный тренды поддерживают рост."
            )
        elif short_trend_bearish > short_trend_bullish and long_trend_bearish > long_trend_bullish:
            explanation.append(
                "Краткосрочный и долгосрочный тренды поддерживают снижение."
            )

        if momentum_conflict:
            explanation.append(
                "Импульс на разных таймфреймах направлен в разные стороны."
            )

        # ENTRY CONDITIONS ENGINE 2.0

        all_timeframes_loaded = all(
            timeframe in timeframe_data
            for timeframe in ANALYSIS_TIMEFRAMES
        )

        long_entry_checks = [
            {
                "condition": "Преобладание LONG на коротких таймфреймах",
                "passed": short_bullish > short_bearish
            },
            {
                "condition": "Преобладание LONG на длинных таймфреймах",
                "passed": (
                    long_bullish > long_bearish
                    and not direction_conflict
                )
            },
            {
                "condition": f"Сила LONG должна быть не ниже 65 (сейчас {long_strength})",
                "passed": long_strength >= 65
            },
            {
                "condition": "Все 13 таймфреймов загружены",
                "passed": all_timeframes_loaded
            }
        ]

        short_entry_checks = [
            {
                "condition": "Преобладание SHORT на коротких таймфреймах",
                "passed": short_bearish > short_bullish
            },
            {
                "condition": "Преобладание SHORT на длинных таймфреймах",
                "passed": (
                    long_bearish > long_bullish
                    and not direction_conflict
                )
            },
            {
                "condition": f"Сила SHORT должна быть не ниже 65 (сейчас {short_strength})",
                "passed": short_strength >= 65
            },
            {
                "condition": "Все 13 таймфреймов загружены",
                "passed": all_timeframes_loaded
            }
        ]

        long_entry_ready = all(
            item["passed"] for item in long_entry_checks
        )

        short_entry_ready = all(
            item["passed"] for item in short_entry_checks
        )

        long_missing_conditions = [
            item["condition"]
            for item in long_entry_checks
            if not item["passed"]
        ]

        short_missing_conditions = [
            item["condition"]
            for item in short_entry_checks
            if not item["passed"]
        ]

        if direction == "LONG" and not long_entry_ready:
            explanation.append(
                "LONG выбран, но вход не разрешён: "
                + "; ".join(long_missing_conditions) + "."
            )

        elif direction == "SHORT" and not short_entry_ready:
            explanation.append(
                "SHORT выбран, но вход не разрешён: "
                + "; ".join(short_missing_conditions) + "."
            )

        elif direction == "WAIT":
            explanation.append(
                "Направление не определено: условия входа недостаточно согласованы."
            )

            if long_missing_conditions:
                explanation.append(
                    "Для LONG не выполнено: "
                    + "; ".join(long_missing_conditions) + "."
                )

            if short_missing_conditions:
                explanation.append(
                    "Для SHORT не выполнено: "
                    + "; ".join(short_missing_conditions) + "."
                )
        
        
        # RISK ENGINE 2.2 — ATR + STRUCTURAL RISK CONTROL

        risk = None

        risk_data = timeframe_data.get("4h")

        if (
            direction in ("LONG", "SHORT")
            and isinstance(risk_data, dict)
        ):
            risk_indicators = risk_data.get(
                "indicators", {}
            )

            if not isinstance(risk_indicators, dict):
                risk_indicators = {}

            entry_price = safe_float(
                current_market_prices.get(current_market),
                default=None
            )

            atr = safe_float(
                risk_indicators.get("atr14"),
                default=None
            )

            support = safe_float(
                risk_indicators.get("support"),
                default=None
            )

            resistance = safe_float(
                risk_indicators.get("resistance"),
                default=None
            )

            swing_support = safe_float(
                risk_indicators.get("swing_support"),
                default=None
            )

            swing_resistance = safe_float(
                risk_indicators.get("swing_resistance"),
                default=None
            )

            if (
                entry_price is not None
                and atr is not None
                and entry_price > 0
                and atr > 0
            ):
                stop_distance = atr * 1.5
                max_stop_distance = atr * 2.0
                structural_buffer = atr * 0.2

                if direction == "LONG":
                    atr_stop_loss = entry_price - stop_distance

                    atr_take_profit_1 = entry_price + atr
                    atr_take_profit_2 = entry_price + atr * 2
                    atr_take_profit_3 = entry_price + atr * 3

                    structural_stop = (
                        swing_support - structural_buffer
                        if swing_support is not None
                        and 0 < swing_support < entry_price
                        else None
                    )

                    if (
                        structural_stop is not None
                        and entry_price - structural_stop <= max_stop_distance
                        and structural_stop > atr_stop_loss
                    ):
                        stop_loss = structural_stop
                    else:
                        stop_loss = atr_stop_loss

                    structural_target = (
                        resistance
                        if resistance is not None
                        and resistance > entry_price
                        else None
                    )

                    targets = [
                        atr_take_profit_1,
                        atr_take_profit_2,
                        atr_take_profit_3
                    ]

                    if structural_target is not None:
                        targets[0] = min(
                            targets[0],
                            structural_target
                        )

                    take_profit_1 = targets[0]
                    take_profit_2 = targets[1]
                    take_profit_3 = targets[2]

                else:
                    atr_stop_loss = entry_price + stop_distance

                    atr_take_profit_1 = entry_price - atr
                    atr_take_profit_2 = entry_price - atr * 2
                    atr_take_profit_3 = entry_price - atr * 3

                    structural_stop = (
                        swing_resistance + structural_buffer
                        if swing_resistance is not None
                        and swing_resistance > entry_price
                        else None
                    )

                    if (
                        structural_stop is not None
                        and structural_stop - entry_price <= max_stop_distance
                        and structural_stop < atr_stop_loss
                    ):
                        stop_loss = structural_stop
                    else:
                        stop_loss = atr_stop_loss

                    structural_target = (
                        support
                        if support is not None
                        and 0 < support < entry_price
                        else None
                    )

                    targets = [
                        atr_take_profit_1,
                        atr_take_profit_2,
                        atr_take_profit_3
                    ]

                    if structural_target is not None:
                        targets[0] = max(
                            targets[0],
                            structural_target
                        )

                    take_profit_1 = targets[0]
                    take_profit_2 = targets[1]
                    take_profit_3 = targets[2]

                actual_risk = abs(entry_price - stop_loss)

                actual_reward_1 = abs(take_profit_1 - entry_price)
                actual_reward_2 = abs(take_profit_2 - entry_price)
                actual_reward_3 = abs(take_profit_3 - entry_price)

                risk = {
                    "timeframe": "4h",
                    "method": "ATR + STRUCTURAL RISK CONTROL 2.2",
                    "entry_price": round(entry_price, 8),
                    "atr": round(atr, 8),
                    "support": round(support, 8)
                    if support is not None else None,
                    "resistance": round(resistance, 8)
                    if resistance is not None else None,

                    "stop_loss": round(stop_loss, 8),
                    "take_profit_1": round(take_profit_1, 8),
                    "take_profit_2": round(take_profit_2, 8),
                    "take_profit_3": round(take_profit_3, 8),

                    "atr_stop_loss": round(atr_stop_loss, 8),
                    "atr_take_profit_1": round(atr_take_profit_1, 8),
                    "atr_take_profit_2": round(atr_take_profit_2, 8),
                    "atr_take_profit_3": round(atr_take_profit_3, 8),

                    "actual_risk": round(actual_risk, 8),
                    "risk_reward_1": round(
                        actual_reward_1 / actual_risk, 2
                    ) if actual_risk > 0 else None,
                    "risk_reward_2": round(
                        actual_reward_2 / actual_risk, 2
                    ) if actual_risk > 0 else None,
                    "risk_reward_3": round(
                        actual_reward_3 / actual_risk, 2
                    ) if actual_risk > 0 else None
                }
                risk_levels_valid = all(
                    level is not None
                    and level > 0
                    for level in (
                        entry_price,
                        stop_loss,
                        take_profit_1,
                        take_profit_2,
                        take_profit_3
                    )
                )

                if direction == "LONG":
                    risk_levels_valid = (
                        risk_levels_valid
                        and stop_loss < entry_price
                        and take_profit_1 > entry_price
                        and take_profit_2 > entry_price
                        and take_profit_3 > entry_price
                    )

                elif direction == "SHORT":
                    risk_levels_valid = (
                        risk_levels_valid
                        and stop_loss > entry_price
                        and take_profit_1 < entry_price
                        and take_profit_2 < entry_price
                        and take_profit_3 < entry_price
                    )
                if not risk_levels_valid:
                    risk = None

                if risk is not None:
                    if direction == "LONG":
                        targets_ordered = (
                            take_profit_1 < take_profit_2
                            < take_profit_3
                        )
                    else:
                        targets_ordered = (
                            take_profit_1 > take_profit_2
                            > take_profit_3
                        )

                    if not targets_ordered:
                        risk = None

        signals[current_market] = {
            "direction": direction,
            "market_direction": market_direction,
            "direction_conflict": direction_conflict,
            "risk": risk,
            "strength": strength,
            "long_strength": long_strength,
            "short_strength": short_strength,
            "signal_quality": signal_quality,
            "explanation": explanation,

            "entry_status": (
                "READY"
                if (
                    (direction == "LONG" and long_entry_ready)
                    or (direction == "SHORT" and short_entry_ready)
                )
                else "WAIT"
                if direction in ("LONG", "SHORT")
                else "NOT_APPLICABLE"
            ),
            "long_entry_ready": long_entry_ready,
            "short_entry_ready": short_entry_ready,
            "long_entry_checks": long_entry_checks,
            "short_entry_checks": short_entry_checks,
            "long_missing_conditions": long_missing_conditions,
            "short_missing_conditions": short_missing_conditions,

            "long_timeframes": long_timeframes,
            "short_timeframes": short_timeframes,
            "neutral_timeframes": neutral_timeframes,
            "trend_quality": round(trend_quality),
            "momentum_quality": round(momentum_quality),
            "volume_quality": round(volume_quality),
            "bullish_points": bullish,
            "bearish_points": bearish,
            "short_bullish": short_bullish,
            "short_bearish": short_bearish,
            "long_bullish": long_bullish,
            "long_bearish": long_bearish,
            "short_trend_bullish": short_trend_bullish,
            "short_trend_bearish": short_trend_bearish,
            "long_trend_bullish": long_trend_bullish,
            "long_trend_bearish": long_trend_bearish,
            "volume_confirmations": volume_confirmations,
            "short_momentum_bullish": short_momentum_bullish,
            "short_momentum_bearish": short_momentum_bearish,
            "long_momentum_bullish": long_momentum_bullish,
            "long_momentum_bearish": long_momentum_bearish,
            "momentum_bullish": momentum_bullish,
            "momentum_bearish": momentum_bearish,
            "short_neutral": short_neutral,
            "long_neutral": long_neutral,
            "trend_conflict": trend_conflict,
            "momentum_conflict": momentum_conflict,
            "timeframes_analyzed": len(timeframe_data),
            "details": details
        }
       
        # MULTI-TIMEFRAME INTELLIGENCE 1.0

        mtf_groups = {
            "impulse": {
                "timeframes": ("1m", "3m", "5m", "15m"),
                "weight": 1.0
            },
            "local": {
                "timeframes": ("30m", "1h"),
                "weight": 1.25
            },
            "context": {
                "timeframes": ("2h", "4h"),
                "weight": 1.5
            },
            "confirmation": {
                "timeframes": ("6h", "12h"),
                "weight": 1.25
            },
            "global": {
                "timeframes": ("1d", "3d", "1w"),
                "weight": 2.0
            }
        }

        mtf_group_details = {}

        mtf_weighted_total = 0.0

        mtf_total_possible_weight = sum(
            group_config["weight"]
            for group_config in mtf_groups.values()
        )

        mtf_missing_timeframes = []
        mtf_unknown_regime_timeframes = []

        mtf_high_volatility = []
        mtf_elevated_volatility = []
        mtf_unknown_volatility = []

        mtf_regime_counts = {
            "TRENDING_UP": 0,
            "TRENDING_DOWN": 0,
            "RANGING": 0,
            "TRANSITION": 0
        }

        mtf_loaded_timeframes = 0
        mtf_valid_timeframes = 0

        for group_name, group_config in mtf_groups.items():

            group_score = 0
            group_count = 0

            for tf in group_config["timeframes"]:

                tf_data = timeframe_data.get(tf)

                if not isinstance(tf_data, dict):
                    mtf_missing_timeframes.append(tf)
                    continue

                mtf_loaded_timeframes += 1

                tf_indicators = tf_data.get("indicators", {})

                if not isinstance(tf_indicators, dict):
                    mtf_unknown_regime_timeframes.append(tf)
                    continue

                regime_data = tf_indicators.get(
                    "market_regime", {}
                )

                if not isinstance(regime_data, dict):
                    mtf_unknown_regime_timeframes.append(tf)
                    continue

                regime = regime_data.get("regime")
                volatility = regime_data.get("volatility")

                volatility = (
                    str(volatility).upper()
                    if volatility is not None
                    else "UNKNOWN"
                )

                if volatility == "HIGH":
                    mtf_high_volatility.append(tf)
                elif volatility == "ELEVATED":
                    mtf_elevated_volatility.append(tf)
                elif volatility not in ("LOW", "NORMAL"):
                    mtf_unknown_volatility.append(tf)

                if regime not in mtf_regime_counts:
                    mtf_unknown_regime_timeframes.append(tf)
                    continue

                mtf_valid_timeframes += 1
                group_count += 1

                mtf_regime_counts[regime] += 1

                if regime == "TRENDING_UP":
                    group_score += 1

                elif regime == "TRENDING_DOWN":
                    group_score -= 1

            expected_count = len(
                group_config["timeframes"]
            )

            normalized_group_score = (
                group_score / group_count
                if group_count > 0 else None
            )

            coverage = group_count / expected_count

            effective_weight = (
                group_config["weight"] * coverage
            )

            mtf_group_details[group_name] = {
                "score": (
                    round(normalized_group_score, 3)
                    if normalized_group_score is not None
                    else None
                ),
                "available_timeframes": group_count,
                "expected_timeframes": expected_count,
                "coverage": round(coverage, 3),
                "weight": group_config["weight"],
                "effective_weight": round(
                    effective_weight, 3
                )
            }

            if normalized_group_score is not None:
                mtf_weighted_total += (
                    normalized_group_score
                    * effective_weight
                )

        mtf_weighted_score = (
            mtf_weighted_total / mtf_total_possible_weight
            if mtf_total_possible_weight > 0 else 0
        )

        if mtf_weighted_score >= 0.20:
            mtf_direction = "LONG"

        elif mtf_weighted_score <= -0.20:
            mtf_direction = "SHORT"

        else:
            mtf_direction = "NEUTRAL"

        impulse_score = mtf_group_details["impulse"]["score"]
        global_score = mtf_group_details["global"]["score"]

        mtf_trend_conflict = (
            impulse_score is not None
            and global_score is not None
            and (
                (
                    impulse_score > 0
                    and global_score < 0
                )
                or
                (
                    impulse_score < 0
                    and global_score > 0
                )
            )
        )

        mtf_warnings = []

        if mtf_trend_conflict:
            mtf_warnings.append(
                "Краткосрочный импульс противоречит глобальному тренду"
            )

        if mtf_high_volatility:
            mtf_warnings.append(
                "Обнаружена высокая волатильность"
            )

        if mtf_elevated_volatility:
            mtf_warnings.append(
                "Обнаружена повышенная волатильность"
            )

        if mtf_missing_timeframes:
            mtf_warnings.append(
                "Не все таймфреймы загружены"
            )

        if mtf_unknown_regime_timeframes:
            mtf_warnings.append(
                "Для некоторых таймфреймов режим рынка неизвестен"
            )

        multi_timeframe_intelligence = {
            "version": "1.0",
            "direction": mtf_direction,
            "weighted_score": round(mtf_weighted_score, 3),
            "alignment_score": round(
                abs(mtf_weighted_score) * 100
            ),
            "trend_conflict": mtf_trend_conflict,
            "groups": mtf_group_details,
            "regime_counts": mtf_regime_counts,
            "volatility": {
                "high": mtf_high_volatility,
                "elevated": mtf_elevated_volatility,
                "unknown": mtf_unknown_volatility
            },
            "timeframes_loaded": mtf_loaded_timeframes,
            "timeframes_with_valid_regime": mtf_valid_timeframes,
            "timeframes_missing": mtf_missing_timeframes,
            "timeframes_unknown_regime": mtf_unknown_regime_timeframes,
            "warnings": mtf_warnings
        }

        signals[current_market][
            "multi_timeframe_intelligence"
        ] = multi_timeframe_intelligence
        # MTF SIGNAL QUALITY INTEGRATION 1.0

        mtf_quality_adjustment = 0
        mtf_quality_reason = "Недостаточно данных MTF для корректировки"

        signal_direction = signals[current_market].get(
            "direction", "WAIT"
        )

        signal_quality_before_mtf = signals[current_market].get(
            "signal_quality", 0
        )

        if mtf_valid_timeframes >= 10:

            if signal_direction in ("LONG", "SHORT"):

                if mtf_direction == signal_direction:
                    mtf_quality_adjustment += 5
                    mtf_quality_reason = (
                        "MTF подтверждает направление сигнала"
                    )

                elif mtf_direction in ("LONG", "SHORT"):
                    mtf_quality_adjustment -= 10
                    mtf_quality_reason = (
                        "MTF противоречит направлению сигнала"
                    )

                else:
                    mtf_quality_reason = (
                        "MTF не показывает выраженного направления"
                    )

                if mtf_trend_conflict:
                    mtf_quality_adjustment -= 5
                    mtf_quality_reason += (
                        "; краткосрочный и глобальный тренды конфликтуют"
                    )

            else:
                mtf_quality_reason = (
                    "Основной сигнал WAIT — корректировка не применяется"
                )

        else:
            mtf_quality_reason = (
                "Недостаточно подтверждённых таймфреймов MTF"
            )

        signal_quality_after_mtf = max(
            0,
            min(
                100,
                signal_quality_before_mtf
                + mtf_quality_adjustment
            )
        )

        signals[current_market]["signal_quality"] = (
            signal_quality_after_mtf
        )

        signals[current_market]["multi_timeframe_intelligence"][
            "quality_integration"
        ] = {
            "version": "1.0",
            "applied": mtf_valid_timeframes >= 10
            and signal_direction in ("LONG", "SHORT"),
            "signal_direction": signal_direction,
            "mtf_direction": mtf_direction,
            "quality_before": signal_quality_before_mtf,
            "adjustment": mtf_quality_adjustment,
            "quality_after": signal_quality_after_mtf,
            "reason": mtf_quality_reason
        }

        
        # RISK DIAGNOSTICS 2.2 — LONG / SHORT TEST

        risk_diagnostics = {
            "timeframe": "4h",
            "method": "ATR + STRUCTURAL RISK CONTROL 2.2",
            "directions": {}
        }

        diagnostic_data = timeframe_data.get("4h")

        if isinstance(diagnostic_data, dict):
            diagnostic_indicators = diagnostic_data.get(
                "indicators", {}
            )

            if not isinstance(diagnostic_indicators, dict):
                diagnostic_indicators = {}

            diagnostic_ema = diagnostic_indicators.get("ema", {})

            if not isinstance(diagnostic_ema, dict):
                diagnostic_ema = {}

            diagnostic_entry = safe_float(
                current_market_prices.get(current_market),
                default=None
            )
            diagnostic_atr = safe_float(
                diagnostic_indicators.get("atr14"),
                default=None
            )
                        
            diagnostic_support = safe_float(
                diagnostic_indicators.get("support"),
                default=None
            )

            diagnostic_resistance = safe_float(
                diagnostic_indicators.get("resistance"),
                default=None
            )

            diagnostic_ema20 = safe_float(
                diagnostic_ema.get("ema20"),
                default=None
            )
            diagnostic_ema50 = safe_float(
                diagnostic_ema.get("ema50"),
                default=None
            )
            diagnostic_ema200 = safe_float(
                diagnostic_ema.get("ema200"),
                default=None
            )
    
            diagnostic_swing_support = safe_float(
                diagnostic_indicators.get("swing_support"),
                default=None
            )

            diagnostic_swing_resistance = safe_float(
                diagnostic_indicators.get("swing_resistance"),
                default=None
            )

            if (
                diagnostic_entry is not None
                and diagnostic_atr is not None
                and diagnostic_entry > 0
                and diagnostic_atr > 0
            ):
                for test_direction in ("LONG", "SHORT"):

                    direction_sign = (
                        1 if test_direction == "LONG" else -1
                    )
                    ema_alignment = "UNAVAILABLE"

                    if (
                        diagnostic_ema20 is not None
                        and diagnostic_ema50 is not None
                        and diagnostic_ema200 is not None
                    ):

                        if test_direction == "LONG":
                            if (
                                diagnostic_ema20 > diagnostic_ema50
                                and diagnostic_ema50 > diagnostic_ema200
                            ):
                                ema_alignment = "BULLISH"
                            else:
                                ema_alignment = "MIXED"

                        else:
                            if (
                                diagnostic_ema20 < diagnostic_ema50
                                and diagnostic_ema50 < diagnostic_ema200
                            ):
                                ema_alignment = "BEARISH"
                            else:
                                ema_alignment = "MIXED"
                    ema20_distance_pct = None
                    ema50_distance_pct = None

                    if (
                        diagnostic_entry is not None
                        and diagnostic_entry > 0
                        and diagnostic_ema20 is not None
                        and diagnostic_ema50 is not None
                    ):
                        ema20_distance_pct = (
                            abs(diagnostic_entry - diagnostic_ema20)
                            / diagnostic_entry
                        ) * 100

                        ema50_distance_pct = (
                            abs(diagnostic_entry - diagnostic_ema50)
                            / diagnostic_entry
                        ) * 100
                    entry_score = 0
                    entry_score_reasons = []

                    if (
                        (test_direction == "LONG" and ema_alignment == "BULLISH")
                        or
                        (test_direction == "SHORT" and ema_alignment == "BEARISH")
                    ):
                        entry_score += 40
                        entry_score_reasons.append(
                            "EMA alignment confirmed"
                        )

                    elif ema_alignment == "MIXED":
                        entry_score += 20
                        entry_score_reasons.append(
                            "EMA alignment mixed"
                        )

                    if ema20_distance_pct is not None:
                        if ema20_distance_pct <= 0.3:
                            entry_score += 30
                            entry_score_reasons.append(
                                "Price close to EMA20"
                            )
                        elif ema20_distance_pct <= 0.7:
                            entry_score += 20
                            entry_score_reasons.append(
                                "Price moderately close to EMA20"
                            )
                        elif ema20_distance_pct <= 1.5:
                            entry_score += 10
                            entry_score_reasons.append(
                                "Price distant from EMA20"
                            )

                    if ema50_distance_pct is not None:
                        if ema50_distance_pct <= 0.5:
                            entry_score += 30
                            entry_score_reasons.append(
                                "Price close to EMA50"
                            )
                        elif ema50_distance_pct <= 1.0:
                            entry_score += 20
                            entry_score_reasons.append(
                                "Price moderately close to EMA50"
                            )
                        elif ema50_distance_pct <= 2.0:
                            entry_score += 10
                            entry_score_reasons.append(
                                "Price distant from EMA50"
                            )

                    entry_score = min(entry_score, 100)
                    if entry_score >= 80:
                        entry_grade = "A"
                        entry_grade_label = "STRONG"

                    elif entry_score >= 60:
                        entry_grade = "B"
                        entry_grade_label = "GOOD"

                    elif entry_score >= 40:
                        entry_grade = "C"
                        entry_grade_label = "MODERATE"

                    else:
                        entry_grade = "D"
                        entry_grade_label = "WEAK"
                    entry_quality = "UNAVAILABLE"
                    entry_warning = []

                    if (
                        diagnostic_ema20 is not None
                        and diagnostic_ema50 is not None
                        and diagnostic_atr > 0
                    ):
                        ema20_distance = (
                            abs(diagnostic_entry - diagnostic_ema20)
                            / diagnostic_atr
                        )

                        ema50_distance = (
                            abs(diagnostic_entry - diagnostic_ema50)
                            / diagnostic_atr
                        )

                        if test_direction == "LONG":
                            if diagnostic_entry < diagnostic_ema50:
                                entry_warning.append(
                                    "Цена ниже EMA50 для LONG"
                                )

                            if diagnostic_entry > diagnostic_ema20:
                                if ema20_distance > 1.5:
                                    entry_warning.append(
                                        "Цена слишком удалена выше EMA20"
                                    )

                        else:
                            if diagnostic_entry > diagnostic_ema50:
                                entry_warning.append(
                                    "Цена выше EMA50 для SHORT"
                                )

                            if diagnostic_entry < diagnostic_ema20:
                                if ema20_distance > 1.5:
                                    entry_warning.append(
                                        "Цена слишком удалена ниже EMA20"
                                    )

                        if entry_warning:
                            entry_quality = "POOR"
                        elif ema20_distance <= 0.5:
                            entry_quality = "GOOD"
                        elif ema20_distance <= 1.5:
                            entry_quality = "ACCEPTABLE"
                        else:
                            entry_quality = "POOR"
                    entry_quality_label = {
                        "GOOD": "GOOD ENTRY",
                        "ACCEPTABLE": "ACCEPTABLE ENTRY",
                        "POOR": "POOR ENTRY",
                        "UNAVAILABLE": "UNAVAILABLE"
                    }.get(
                        entry_quality,
                        "UNAVAILABLE"
                    ) 

                    diagnostic_stop_distance = diagnostic_atr * 1.5
                    diagnostic_max_distance = diagnostic_atr * 2.0
                    diagnostic_buffer = diagnostic_atr * 0.2

                    diagnostic_atr_stop = (
                        diagnostic_entry
                        - direction_sign * diagnostic_stop_distance
                    )

                    diagnostic_targets = [
                        diagnostic_entry
                        + direction_sign * diagnostic_atr * multiplier
                        for multiplier in (1, 2, 3)
                    ]

                    if test_direction == "LONG":

                        diagnostic_structural_stop = (
                            diagnostic_swing_support - diagnostic_buffer
                            if diagnostic_swing_support is not None
                            and 0 < diagnostic_swing_support < diagnostic_entry
                            else None
                        )

                        diagnostic_structural_target = (
                            diagnostic_resistance
                            if diagnostic_resistance is not None
                            and diagnostic_resistance > diagnostic_entry
                            else None
                        )

                    else:

                        diagnostic_structural_stop = (
                            diagnostic_swing_resistance + diagnostic_buffer
                            if diagnostic_swing_resistance is not None
                            and diagnostic_swing_resistance > diagnostic_entry
                            else None
                        )

                        diagnostic_structural_target = (
                            diagnostic_support
                            if diagnostic_support is not None
                            and 0 < diagnostic_support < diagnostic_entry
                            else None
                        )

                    structural_stop_eligible = (
                        diagnostic_structural_stop is not None
                        and abs(
                            diagnostic_entry - diagnostic_structural_stop
                        ) <= diagnostic_max_distance
                        and (
                            (
                                test_direction == "LONG"
                                and diagnostic_structural_stop > diagnostic_atr_stop
                            )
                            or
                            (
                                test_direction == "SHORT"
                                and diagnostic_structural_stop < diagnostic_atr_stop
                            )
                        )
                    )

                    if structural_stop_eligible:
                        diagnostic_stop = diagnostic_structural_stop
                    else:
                        diagnostic_stop = diagnostic_atr_stop

                    if diagnostic_structural_target is not None:
                        if test_direction == "LONG":
                            diagnostic_targets[0] = min(
                                diagnostic_targets[0],
                                diagnostic_structural_target
                            )
                        else:
                            diagnostic_targets[0] = max(
                                diagnostic_targets[0],
                                diagnostic_structural_target
                            )

                    diagnostic_risk = abs(
                        diagnostic_entry - diagnostic_stop
                    )
                    stop_within_limit = (
                        diagnostic_risk <= diagnostic_max_distance
                    )

                    targets_correct_side = all(
                        target > diagnostic_entry
                        if test_direction == "LONG"
                        else target < diagnostic_entry
                        for target in diagnostic_targets
                    )

                    diagnostic_rewards = [
                        abs(target - diagnostic_entry)
                        for target in diagnostic_targets
                    ]

                    stop_correct_side = (
                        diagnostic_stop < diagnostic_entry
                        if test_direction == "LONG"
                        else diagnostic_stop > diagnostic_entry
                    )

                    targets_ordered = (
                        diagnostic_targets[0]
                        < diagnostic_targets[1]
                        < diagnostic_targets[2]
                        if test_direction == "LONG"
                        else diagnostic_targets[0]
                        > diagnostic_targets[1]
                        > diagnostic_targets[2]
                    )

                    duplicate_targets = (
                        len(set(diagnostic_targets)) < 3
                    )

                    diagnostic_rr1 = (
                        diagnostic_rewards[0] / diagnostic_risk
                        if diagnostic_risk > 0 else None
                    )

                    diagnostic_rr2 = (
                        diagnostic_rewards[1] / diagnostic_risk
                        if diagnostic_risk > 0 else None
                    )

                    diagnostic_rr3 = (
                        diagnostic_rewards[2] / diagnostic_risk
                        if diagnostic_risk > 0 else None
                    )

                    minimum_rr1_passed = (
                        diagnostic_rr1 is not None
                        and diagnostic_rr1 >= 0.5
                    )

                    minimum_rr2_passed = (
                        diagnostic_rr2 is not None
                        and diagnostic_rr2 >= 1.0
                    )

                    minimum_rr3_passed = (
                        diagnostic_rr3 is not None
                        and diagnostic_rr3 >= 1.5
                    )

                    risk_atr_ratio = (
                        diagnostic_risk / diagnostic_atr
                        if diagnostic_atr > 0 else None
                    )

                    stop_quality = (
                        "GOOD"
                        if risk_atr_ratio is not None
                        and risk_atr_ratio <= 1.50000001
                        else "ACCEPTABLE"
                        if risk_atr_ratio is not None
                        and risk_atr_ratio <= 2.0
                        else "POOR"
                    )

                    distance_to_structural_target_pct = (
                        abs(
                            diagnostic_structural_target
                            - diagnostic_entry
                        ) / diagnostic_entry * 100
                        if diagnostic_structural_target is not None
                        and diagnostic_entry > 0
                        else None
                    )

                    stop_positive = (
                        diagnostic_stop is not None
                        and diagnostic_stop > 0
                    )

                    targets_positive = all(
                        target is not None and target > 0
                        for target in diagnostic_targets
                    )

                    diagnostic_passed = all([
                        stop_positive,
                        targets_positive,
                        stop_correct_side,
                        targets_correct_side,
                        targets_ordered,
                        stop_within_limit,
                        diagnostic_risk > 0
                    ])

                    diagnostic_warning = any([
                        duplicate_targets,
                        not targets_ordered,
                        not minimum_rr1_passed,
                        not minimum_rr2_passed,
                        not minimum_rr3_passed,
                        stop_quality == "POOR",
                        entry_quality in ("POOR", "UNAVAILABLE")
                    ])

                    structural_stop_used = (
                        abs(
                            diagnostic_stop - diagnostic_atr_stop
                        ) > 0.00000001
                    )
                    structural_stop_distance = (
                        abs(
                            diagnostic_entry - diagnostic_structural_stop
                        )
                        if diagnostic_structural_stop is not None
                        else None
                    )

                    structural_stop_distance_atr = (
                        structural_stop_distance / diagnostic_atr
                        if structural_stop_distance is not None
                        and diagnostic_atr > 0
                        else None
                    )

                    if diagnostic_structural_stop is None:
                        structural_stop_rejection_reason = (
                            "NO_VALID_SWING_LEVEL"
                        )
                    elif (
                        structural_stop_distance is not None
                        and structural_stop_distance > diagnostic_max_distance
                    ):
                        structural_stop_rejection_reason = (
                            "EXCEEDS_2_ATR"
                        )
                    elif not structural_stop_eligible:
                        structural_stop_rejection_reason = (
                            "STRUCTURAL_STOP_FARTHER_THAN_ATR"
                        )
                    else:
                        structural_stop_rejection_reason = None

                    structural_stop_source = (
                        "SWING_SUPPORT"
                        if test_direction == "LONG"
                        else "SWING_RESISTANCE"
                    )

                    structural_level_price = (
                        diagnostic_swing_support
                        if test_direction == "LONG"
                        else diagnostic_swing_resistance
                    )

                    if structural_stop_used:
                        structural_stop_selection_reason = (
                            "STRUCTURAL_STOP_APPLIED"
                        )
                    elif (
                        structural_stop_rejection_reason
                        == "STRUCTURAL_STOP_FARTHER_THAN_ATR"
                    ):
                        structural_stop_selection_reason = (
                            "ATR_STOP_CLOSER_TO_ENTRY"
                        )
                    elif (
                        structural_stop_rejection_reason
                        == "EXCEEDS_2_ATR"
                    ):
                        structural_stop_selection_reason = (
                            "ATR_FALLBACK_EXCEEDS_STRUCTURAL_LIMIT"
                        )
                    else:
                        structural_stop_selection_reason = (
                            "ATR_FALLBACK"
                        )

                    # RISK CLASSIFICATION 2.3
                    # Independent critical validation and stop risk

                    critical_validation_passed = all([
                        stop_positive,
                        targets_positive,
                        stop_correct_side,
                        targets_correct_side,
                        targets_ordered,
                        diagnostic_risk > 0
                    ])
                                        
                    if critical_validation_passed:
                        critical_validation_status = "PASS"
                    else:
                        critical_validation_status = "FAIL"

                    if not critical_validation_passed:
                        risk_level = "HIGH"
                        risk_level_basis = "CRITICAL_VALIDATION_FAILURE"

                    elif (
                        not isinstance(risk_atr_ratio, (int, float))
                        or risk_atr_ratio != risk_atr_ratio
                        or risk_atr_ratio in (
                            float("inf"),
                            float("-inf")
                        )
                    ):
                        risk_level = "UNAVAILABLE"
                        risk_level_basis = "UNAVAILABLE"

                    elif risk_atr_ratio <= 1.50000001:
                        risk_level = "LOW"
                        risk_level_basis = "STOP_DISTANCE_ATR"

                    elif risk_atr_ratio <= 2.0:
                        risk_level = "MEDIUM"
                        risk_level_basis = "STOP_DISTANCE_ATR"

                    else:
                        risk_level = "HIGH"
                        risk_level_basis = "STOP_DISTANCE_ATR"

                    # REWARD / RISK STATUS 1.0

                    if (
                        diagnostic_rr1 is None
                        or diagnostic_rr2 is None
                        or diagnostic_rr3 is None
                    ):
                        reward_risk_status = "UNAVAILABLE"

                    elif duplicate_targets:
                        reward_risk_status = "WEAK"

                    elif (
                        diagnostic_rr1 >= 0.8
                        and diagnostic_rr2 >= 1.0
                        and diagnostic_rr3 >= 1.5
                    ):
                        reward_risk_status = "PASS"

                    elif (
                        diagnostic_rr1 >= 0.5
                        and diagnostic_rr2 >= 1.0
                        and diagnostic_rr3 >= 1.5
                    ):
                        reward_risk_status = "CAUTION"

                    else:
                        reward_risk_status = "WEAK"

                    # LEGACY DIAGNOSTIC STATUS — PRESERVED

                    if not diagnostic_passed:
                        diagnostic_status = "failed"
                    elif diagnostic_warning:
                        diagnostic_status = "warning"
                    else:
                        diagnostic_status = "passed"
                    # FINAL TRADE QUALITY 2.9

                    final_trade_score = 0
                    if entry_quality in ("GOOD", "ACCEPTABLE"):
                        final_trade_score += entry_score * 0.4


                    if stop_quality == "GOOD":
                        final_trade_score += 20
                    elif stop_quality == "ACCEPTABLE":
                        final_trade_score += 10

                    if diagnostic_rr3 is not None:
                        diagnostic_rr3_score = round(
                            diagnostic_rr3, 2
                        )

                        if diagnostic_rr3_score >= 2.0:
                            final_trade_score += 30
                        elif diagnostic_rr3_score >= 1.5:
                            final_trade_score += 20
                        elif diagnostic_rr3_score >= 1.0:
                            final_trade_score += 10

                    if critical_validation_passed:
                        final_trade_score += 10

                    if entry_quality == "POOR":
                        final_trade_score -= 10

                    if ema_alignment == "MIXED":
                        final_trade_score -= 5

                    final_trade_score = round(
                        max(0, min(100, final_trade_score))
                    )

                    if final_trade_score >= 80:
                        final_trade_grade = "A"
                        final_trade_label = "EXCELLENT"
                    elif final_trade_score >= 65:
                        final_trade_grade = "B"
                        final_trade_label = "GOOD"
                    elif final_trade_score >= 50:
                        final_trade_grade = "C"
                        final_trade_label = "MODERATE"
                    elif final_trade_score >= 35:
                        final_trade_grade = "D"
                        final_trade_label = "WEAK"
                    else:
                        final_trade_grade = "F"
                        final_trade_label = "VERY WEAK"
                        
                   
                    # TRADE DECISION ENGINE 3.0
                    # MTF Confirmation + Independent Risk Validation

                    trade_decision = "CAUTION"
                    trade_decision_reasons = []

                    if critical_validation_status == "FAIL":
                        trade_decision = "REJECTED"
                        trade_decision_reasons.append(
                            "Critical risk validation failed"
                        )

                    elif risk_level == "HIGH":
                        trade_decision = "REJECTED"
                        trade_decision_reasons.append(
                            "High risk level"
                        )

                    else:
                        mtf_confirmed = (
                            mtf_direction == test_direction
                            and not mtf_trend_conflict
                            and isinstance(mtf_valid_timeframes, int)
                            and mtf_valid_timeframes >= 10
                        )

                        ema_confirmed = (
                            (
                                test_direction == "LONG"
                                and ema_alignment == "BULLISH"
                            )
                            or
                            (
                                test_direction == "SHORT"
                                and ema_alignment == "BEARISH"
                            )
                        )

                        if (
                            critical_validation_status == "PASS"
                            and risk_level == "LOW"
                            and reward_risk_status == "PASS"
                            and entry_quality in ("GOOD", "ACCEPTABLE")
                            and final_trade_score >= 65
                            and ema_confirmed
                            and mtf_confirmed
                            and not mtf_high_volatility
                            and not mtf_unknown_volatility
                        ):
                            trade_decision = "APPROVED"
                            trade_decision_reasons.append(
                                "All technical, risk, reward-risk and MTF conditions satisfied"
                            )

                        else:
                            trade_decision = "CAUTION"

                            if risk_level == "UNAVAILABLE":
                                trade_decision_reasons.append(
                                    "Risk level unavailable"
                                )

                            if risk_level not in ("LOW", "UNAVAILABLE"):
                                trade_decision_reasons.append(
                                    "Risk level is not LOW"
                                )

                            if reward_risk_status != "PASS":
                                trade_decision_reasons.append(
                                    "Reward-risk conditions not fully satisfied"
                                )

                            if entry_quality not in ("GOOD", "ACCEPTABLE"):
                                trade_decision_reasons.append(
                                    "Entry quality requires additional confirmation"
                                )

                            if final_trade_score < 65:
                                trade_decision_reasons.append(
                                    "Trade score below approval threshold"
                                )

                            if not ema_confirmed:
                                trade_decision_reasons.append(
                                    "EMA direction is not confirmed"
                                )

                            if mtf_direction != test_direction:
                                trade_decision_reasons.append(
                                    "MTF direction does not match trade direction"
                                )

                            if mtf_trend_conflict:
                                trade_decision_reasons.append(
                                    "MTF trend conflict detected"
                                )

                            if mtf_unknown_volatility:
                                trade_decision_reasons.append(
                                    "Unknown MTF volatility detected"
                                )

                            if (
                                not isinstance(mtf_valid_timeframes, int)
                                or mtf_valid_timeframes < 10
                            ):
                                trade_decision_reasons.append(
                                    "Insufficient valid MTF timeframes"
                                )

                            if mtf_high_volatility:
                                trade_decision_reasons.append(
                                    "High volatility detected — approval blocked"
                                )

                  

                    # RISK EXPLANATION 3.0

                    risk_explanation = []

                    if critical_validation_status == "FAIL":
                        risk_explanation.append(
                            "Critical risk checks failed"
                        )

                    if risk_level == "HIGH":
                        risk_explanation.append(
                            "High risk level"
                        )
                    elif risk_level == "MEDIUM":
                        risk_explanation.append(
                            "Medium risk level"
                        )
                    elif risk_level == "LOW":
                        risk_explanation.append(
                            "Low risk level"
                        )
                    else:
                        risk_explanation.append(
                            "Risk level unavailable"
                        )

                    if entry_quality == "POOR":
                        risk_explanation.append(
                            "Poor entry quality"
                        )
                    elif entry_quality == "ACCEPTABLE":
                        risk_explanation.append(
                            "Entry quality is acceptable"
                        )
                    elif entry_quality == "UNAVAILABLE":
                        risk_explanation.append(
                            "Entry quality unavailable — EMA data missing"
                        )

                    if ema_alignment == "MIXED":
                        risk_explanation.append(
                            "Mixed EMA alignment"
                        )
                    elif (
                        (test_direction == "LONG" and ema_alignment == "BULLISH")
                        or
                        (test_direction == "SHORT" and ema_alignment == "BEARISH")
                    ):
                        risk_explanation.append(
                            "EMA alignment supports trade direction"
                        )
                    else:
                        risk_explanation.append(
                            "EMA alignment does not confirm trade direction"
                        )

                    if diagnostic_rr1 is not None and diagnostic_rr1 < 0.8:
                        risk_explanation.append(
                            "First target reward-risk ratio is too low"
                        )

                    if diagnostic_rr2 is not None and diagnostic_rr2 < 1.0:
                        risk_explanation.append(
                            "Second target reward-risk ratio is too low"
                        )

                    if diagnostic_rr3 is not None and diagnostic_rr3 < 1.5:
                        risk_explanation.append(
                            "Third target reward-risk ratio is too low"
                        )

                    if final_trade_score < 65:
                        risk_explanation.append(
                            "Final trade score below approval threshold"
                        )

                    if trade_decision == "CAUTION":
                        risk_explanation.append(
                            "Trade requires additional confirmation"
                        )

                    if trade_decision == "REJECTED":
                        risk_explanation.append(
                            "Trade rejected by risk control"
                        )

                    if diagnostic_warning:
                        risk_explanation.append(
                            "Additional diagnostic warnings present"
                        )

                    risk_diagnostics["directions"][test_direction] = {
                        "status": diagnostic_status,

                        "critical_validation_status": critical_validation_status,
                        "risk_level": risk_level,
                        "risk_level_basis": risk_level_basis,
                        "reward_risk_status": reward_risk_status,

                        "trade_decision": trade_decision,
                        "trade_decision_reasons": trade_decision_reasons,
                        "risk_explanation": risk_explanation,

                        "final_trade_score": final_trade_score,
                        "final_trade_grade": final_trade_grade,
                        "final_trade_label": final_trade_label,

                        "trade_quality_status": (
                            "REJECTED" if trade_decision == "REJECTED"
                            else "EXCELLENT" if final_trade_grade == "A"
                            else "GOOD" if final_trade_grade == "B"
                            else "MODERATE" if final_trade_grade == "C"
                            else "WEAK"
                        ),

                        "trade_quality_explanation": (
                            ["Trade rejected by risk control"]
                            if trade_decision == "REJECTED"
                            else ["Excellent trade quality"]
                            if final_trade_grade == "A"
                            else ["Good trade quality"]
                            if final_trade_grade == "B"
                            else ["Moderate trade quality; additional confirmation recommended"]
                            if final_trade_grade == "C"
                            else ["Weak trade quality; trade conditions are insufficient"]
                        ),
                        
                        "entry_quality": entry_quality,
                        "entry_quality_label": entry_quality_label,
                        "entry_warning": entry_warning,

                        "ema20_distance_pct": round(
                            ema20_distance_pct, 3
                        ) if ema20_distance_pct is not None else None,

                        "ema50_distance_pct": round(
                            ema50_distance_pct, 3
                        ) if ema50_distance_pct is not None else None,

                        "entry_score": entry_score,
                        "entry_grade": entry_grade,
                        "entry_grade_label": entry_grade_label,
                        "entry_score_reasons": entry_score_reasons,

                        "entry_price": round(diagnostic_entry, 8),
                        "stop_loss": round(diagnostic_stop, 8),
                        "atr_stop_loss": round(diagnostic_atr_stop, 8),

                        "structural_stop_eligible": structural_stop_eligible,
                        "structural_stop_used": structural_stop_used,
                        "structural_stop_source": structural_stop_source,
                        "structural_level_price": (
                            round(structural_level_price, 8)
                            if structural_level_price is not None
                            else None
                        ),
                        "structural_stop_candidate": (
                            round(diagnostic_structural_stop, 8)
                            if diagnostic_structural_stop is not None
                            else None
                        ),
                        "structural_stop_distance": (
                            round(structural_stop_distance, 8)
                            if structural_stop_distance is not None
                            else None
                        ),
                        "structural_stop_distance_atr": (
                            round(structural_stop_distance_atr, 2)
                            if structural_stop_distance_atr is not None
                            else None
                        ),
                        "structural_stop_rejection_reason": structural_stop_rejection_reason,
                        "structural_stop_selection_reason": structural_stop_selection_reason,

                        "actual_risk": round(diagnostic_risk, 8),

                        "risk_atr_ratio": round(
                            risk_atr_ratio, 2
                        ) if risk_atr_ratio is not None else None,

                        "stop_quality": stop_quality,

                        "take_profit_1": round(diagnostic_targets[0], 8),
                        "take_profit_2": round(diagnostic_targets[1], 8),
                        "take_profit_3": round(diagnostic_targets[2], 8),

                        "risk_reward_1": round(
                            diagnostic_rr1, 2
                        ) if diagnostic_rr1 is not None else None,

                        "risk_reward_2": round(
                            diagnostic_rr2, 2
                        ) if diagnostic_rr2 is not None else None,

                        "risk_reward_3": round(
                            diagnostic_rr3, 2
                        ) if diagnostic_rr3 is not None else None,

                        "distance_to_structural_target_pct": round(
                            distance_to_structural_target_pct, 2
                        ) if distance_to_structural_target_pct is not None else None,

                        "checks": {
                            "stop_positive": stop_positive,
                            "targets_positive": targets_positive,
                            "stop_correct_side": stop_correct_side,
                            "targets_correct_side": targets_correct_side,
                            "targets_ordered": targets_ordered,
                            "stop_within_2_atr": stop_within_limit,
                            "duplicate_targets_warning": duplicate_targets,
                            "minimum_rr1_0_5": minimum_rr1_passed,
                            "minimum_rr2_1_0": minimum_rr2_passed,
                            "minimum_rr3_1_5": minimum_rr3_passed
                        }
                    }


            else:
                risk_diagnostics["status"] = "unavailable"
                risk_diagnostics["reason"] = (
                    "Missing or invalid 4h price / ATR data"
                )

        else:
            risk_diagnostics["status"] = "unavailable"
            risk_diagnostics["reason"] = (
                "Missing 4h diagnostic data"
            )

        if risk_diagnostics["directions"]:
            risk_diagnostics["status"] = "available"

        signals[current_market]["risk_diagnostics"] = risk_diagnostics

        # RISK OUTPUT — LONG / SHORT 2.8


        risk_directions = risk_diagnostics.get("directions") or {}

        risk_diagnostics["risk_long"] = risk_directions.get("LONG")
        risk_diagnostics["risk_short"] = risk_directions.get("SHORT")

        signals[current_market]["risk_diagnostics"] = risk_diagnostics
        signals[current_market]["risk_long"] = risk_directions.get("LONG")
        signals[current_market]["risk_short"] = risk_directions.get("SHORT")
        
        # SIGNAL & RISK INTEGRATION 4.1

        selected_risk = (
            risk_directions.get(direction)
            if direction in ("LONG", "SHORT")
            else None
        )

        risk_decision = (
            selected_risk.get("trade_decision")
            if selected_risk else None
        )

        entry_ready = (
            long_entry_ready if direction == "LONG"
            else short_entry_ready if direction == "SHORT"
            else False
        )

        if direction not in ("LONG", "SHORT"):
            integrated_trade_decision = "WAIT"
            integrated_trade_reasons = [
                "No confirmed LONG or SHORT signal"
            ]

        elif selected_risk is None:
            integrated_trade_decision = "UNAVAILABLE"
            integrated_trade_reasons = [
                "Risk diagnostics unavailable for selected direction"
            ]

        elif risk_decision == "REJECTED":
            integrated_trade_decision = "REJECTED"

            integrated_trade_reasons = list(
                selected_risk.get("trade_decision_reasons") or []
            )

            if not integrated_trade_reasons:
                integrated_trade_reasons.append(
                    "Risk diagnostics rejected the trade"
                )

        elif risk_decision == "APPROVED" and entry_ready:
            integrated_trade_decision = "APPROVED"
            integrated_trade_reasons = [
                "Signal, entry checks and risk control are aligned"
            ]

        elif risk_decision in ("APPROVED", "CAUTION"):
            integrated_trade_decision = "CAUTION"

            integrated_trade_reasons = list(
                selected_risk.get("trade_decision_reasons") or []
            )

            if not entry_ready:
                integrated_trade_reasons.append(
                    "Entry conditions are not fully confirmed"
                )

                missing_conditions = (
                    long_missing_conditions
                    if direction == "LONG"
                    else short_missing_conditions
                ) or []

                integrated_trade_reasons.extend(
                    item for item in missing_conditions
                    if item not in integrated_trade_reasons
                )

            if not integrated_trade_reasons:
                integrated_trade_reasons.append(
                    "Trade requires additional confirmation"
                )

        else:
            integrated_trade_decision = "UNAVAILABLE"
            integrated_trade_reasons = [
                "Risk decision could not be confirmed"
            ]

        integrated_direction = (
            direction
            if integrated_trade_decision == "APPROVED"
            else "WAIT"
        )

        signals[current_market]["integrated_direction"] = integrated_direction
        signals[current_market]["integrated_trade_decision"] = integrated_trade_decision
        signals[current_market]["integrated_trade_reasons"] = integrated_trade_reasons
        # INTEGRATED ENTRY STATUS 1.0

        if integrated_trade_decision == "APPROVED":
            integrated_entry_status = "READY"
        elif integrated_trade_decision == "CAUTION":
            integrated_entry_status = "CAUTION"
        elif integrated_trade_decision == "REJECTED":
            integrated_entry_status = "REJECTED"
        elif integrated_trade_decision == "WAIT":
            integrated_entry_status = "WAIT"
        else:
            integrated_entry_status = "UNAVAILABLE"

        signals[current_market]["integrated_entry_status"] = (
            integrated_entry_status
        )
        
    expected_timeframes = (
        len(markets_to_check) * len(ANALYSIS_TIMEFRAMES)
    )

    loaded_timeframes = 0

    risk_ready_markets = 0

    for checked_market in markets_to_check:

        market_signal = signals.get(
            checked_market, {}
        )

        if not isinstance(market_signal, dict):
            market_signal = {}

        analyzed_count = safe_float(
            market_signal.get("timeframes_analyzed"),
            default=0
        )

        loaded_timeframes += max(
            0, int(analyzed_count)
        )

        market_price = safe_float(
            current_market_prices.get(checked_market),
            default=None
        )

        market_data = results.get(
            checked_market, {}
        )

        if not isinstance(market_data, dict):
            market_data = {}

        market_4h = market_data.get("4h")

        if not isinstance(market_4h, dict):
            market_4h = {}

        market_indicators = market_4h.get(
            "indicators", {}
        )

        if not isinstance(market_indicators, dict):
            market_indicators = {}

        market_atr = safe_float(
            market_indicators.get("atr14"),
            default=None
        )

        if (
            market_price is not None
            and market_price > 0
            and market_atr is not None
            and market_atr > 0
        ):
            risk_ready_markets += 1

    if loaded_timeframes == 0:
        analysis_status = "error"

    elif (
        loaded_timeframes < expected_timeframes
        or risk_ready_markets < len(markets_to_check)
    ):
        analysis_status = "partial"

    else:
        analysis_status = "success"


    return {
        "status": analysis_status,
        "results": results,
        "errors": errors,
        "signals": signals
    }
# ==========================================
# TOP 100 BATCH ANALYSIS
# ==========================================


def extract_batch_score(data):
    """
    Extract signal quality without mixing it with Risk Diagnostics scores.
    """

    signal_scores = []
    trade_quality_scores = []

    def collect(obj):
        if isinstance(obj, dict):
            for key, value in obj.items():
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    if key == "signal_quality":
                        signal_scores.append(float(value))
                    elif key == "trade_quality_score":
                        trade_quality_scores.append(float(value))

                elif isinstance(value, (dict, list)):
                    collect(value)

        elif isinstance(obj, list):
            for item in obj:
                collect(item)

    collect(data)

    if signal_scores:
        return round(sum(signal_scores) / len(signal_scores), 2)

    if trade_quality_scores:
        return round(sum(trade_quality_scores) / len(trade_quality_scores), 2)

    return 0.0



@app.get("/scanner/analyze-top100")
async def scanner_analyze_top100(
    batch_size: int = Query(default=5, ge=1, le=10),
    offset: int = Query(default=0, ge=0),
    min_volume_usdt: float = Query(default=1000000, ge=0)
):
    try:
        # Load available TOP 100 markets
        scanner_data = await scanner_top100(
            limit=100,
            min_volume_usdt=min_volume_usdt,
            market="both"
        )

        # Collect available markets by symbol
        available_symbols = {}

        scanner_results = scanner_data.get("results", {})

        for market_name in ("spot", "swap"):
            market_data = scanner_results.get(
                market_name, {}
            )

            coins = market_data.get("coins", [])

            for coin in coins:
                symbol = str(
                    coin.get("symbol", "")
                ).upper().strip()

                if not symbol:
                    continue

                if symbol not in available_symbols:
                    available_symbols[symbol] = set()

                available_symbols[symbol].add(market_name)

        all_symbols = list(available_symbols.keys())

        total_available = len(all_symbols)

        # Select current batch
        selected_symbols = all_symbols[
            offset:offset + batch_size
        ]

        analyzed = []
        errors = {}

        # Analyze symbols sequentially to protect OKX and Render
        for symbol in selected_symbols:

            markets = available_symbols[symbol]

            if markets == {"spot", "swap"}:
                market_filter = "both"
            elif "spot" in markets:
                market_filter = "spot"
            else:
                market_filter = "swap"

            try:
                analysis_result = await ai_market_analysis(
                    symbol=symbol,
                    market=market_filter
                )

                if not isinstance(analysis_result, dict):
                    raise ValueError(
                        "Invalid analysis response"
                    )

                signals = analysis_result.get(
                    "signals", {}
                )

                rank_score = extract_batch_score(
                    signals
                )

                analyzed.append({
                    "symbol": symbol,
                    "available_markets": sorted(markets),
                    "analysis_status": analysis_result.get(
                        "status", "unknown"
                    ),
                    "rank_score": round(rank_score, 2),
                    "signals": signals
                })

            except Exception as e:
                errors[symbol] = str(e)

        # Sort by available signal quality score
        analyzed.sort(
            key=lambda item: item["rank_score"],
            reverse=True
        )

        next_offset = offset + len(selected_symbols)

        return {
            "status": (
                "success" if not errors else "partial"
            ),
            "scanner": "TRADE MASTER AI",
            "version": "1.0",
            "analysis_type": "TOP 100 BATCH",
            "total_available": total_available,
            "batch_size": batch_size,
            "offset": offset,
            "processed": len(analyzed),
            "failed": len(errors),
            "next_offset": (
                next_offset
                if next_offset < total_available
                else None
            ),
            "ranking": (
                "Available final trade score / signal quality"
            ),
            "results": analyzed,
            "errors": errors
        }

    except HTTPException:
        raise

    except Exception as e:
        raise HTTPException(
            status_code=502,
            detail=f"TOP 100 batch analysis error: {str(e)}"
        )
    

