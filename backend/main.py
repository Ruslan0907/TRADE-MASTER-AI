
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

@app.get("/markets/universe")
async def markets_universe(limit: int = 100):
    url = "https://api.coingecko.com/api/v3/coins/markets"
    params = {
        "vs_currency": "usd",
        "order": "market_cap_desc",
        "per_page": min(limit, 100),
        "page": 1
    }

    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.get(url, params=params)
        response.raise_for_status()
        coins = response.json()

    return {"coins": coins}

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
