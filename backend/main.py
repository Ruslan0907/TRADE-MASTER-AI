
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
import ccxt
import httpx

app = FastAPI(title="TRADE MASTER AI")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

EXCHANGES = [
    "binance", "bybit", "okx", "bitget",
    "kucoin", "gateio", "kraken", "coinbase"
]

TIMEFRAMES = [
    "1m", "5m", "15m", "30m",
    "1h", "4h", "1d", "1w"
]

@app.get("/")
def home():
    return {
        "name": "TRADE MASTER AI",
        "status": "online",
        "version": "1.0"
    }

@app.get("/health")
def health():
    return {"status": "ok"}

@app.get("/exchanges")
def exchanges():
    return {"exchanges": EXCHANGES}

@app.get("/settings")
def settings():
    return {
        "timeframes": TIMEFRAMES,
        "exchanges": EXCHANGES
    }

async def binance_fallback(limit):
    url = "https://api.binance.com/api/v3/ticker/24hr"

    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.get(url)
        response.raise_for_status()
        tickers = response.json()

    excluded = ("UPUSDT", "DOWNUSDT", "BULLUSDT", "BEARUSDT")

    coins = []
    for item in tickers:
        symbol = item["symbol"]

        if not symbol.endswith("USDT"):
            continue
        if symbol.endswith(excluded):
            continue

        base = symbol[:-4]

        coins.append({
            "id": base.lower(),
            "symbol": base.lower(),
            "name": base,
            "current_price": float(item["lastPrice"]),
            "market_cap": None,
            "total_volume": float(item["quoteVolume"]),
            "price_change_percentage_24h": float(
                item["priceChangePercent"]
            )
        })

    coins.sort(
        key=lambda coin: coin["total_volume"],
        reverse=True
    )

    return {
        "source": "Binance",
        "ranking": "24h trading volume, not market capitalization",
        "coins": coins[:limit]
    }

@app.get("/markets/universe")
async def markets_universe(limit: int = 100):
    limit = max(1, min(limit, 100))

    url = "https://api.coingecko.com/api/v3/coins/markets"
    params = {
        "vs_currency": "usd",
        "order": "market_cap_desc",
        "per_page": limit,
        "page": 1
    }

    try:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.get(url, params=params)

        if response.status_code == 200:
            return {
                "source": "CoinGecko",
                "ranking": "market capitalization",
                "coins": response.json()
            }

    except httpx.HTTPError:
        pass

    try:
        return await binance_fallback(limit)
    except Exception as error:
        raise HTTPException(
            status_code=502,
            detail=f"Market data unavailable: {str(error)}"
        )

@app.get("/market/ohlcv")
def market_ohlcv(
    exchange_id: str = "binance",
    symbol: str = "BTC/USDT",
    timeframe: str = "15m",
    limit: int = 200
):
    if exchange_id not in EXCHANGES:
        raise HTTPException(400, "Unsupported exchange")

    if timeframe not in TIMEFRAMES:
        raise HTTPException(400, "Unsupported timeframe")

    try:
        exchange_class = getattr(ccxt, exchange_id)
        exchange = exchange_class({"enableRateLimit": True})
        exchange.load_markets()

        if symbol not in exchange.markets:
            raise HTTPException(404, "Trading pair not found")

        if timeframe not in exchange.timeframes:
            raise HTTPException(400, "Timeframe not supported")

        candles = exchange.fetch_ohlcv(
            symbol,
            timeframe=timeframe,
            limit=min(limit, 500)
        )

        return {
            "exchange": exchange_id,
            "symbol": symbol,
            "timeframe": timeframe,
            "candles": candles
        }

    except HTTPException:
        raise
    except Exception as error:
        raise HTTPException(502, str(error))
