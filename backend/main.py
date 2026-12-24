
import httpx
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

app = FastAPI(
    title="TRADE MASTER AI",
    version="1.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

OKX_URL = "https://www.okx.com/api/v5/market/candles"
COINGECKO_URL = "https://api.coingecko.com/api/v3/coins/markets"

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


@app.get("/")
async def home():
    return {
        "name": "TRADE MASTER AI",
        "status": "online",
        "version": "1.0",
        "exchange": "OKX"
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
        "timeframes": list(TIMEFRAMES.keys())
    }


@app.get("/markets/universe")
async def markets_universe(
    limit: int = Query(default=100, ge=1, le=250)
):
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.get(
                COINGECKO_URL,
                params={
                    "vs_currency": "usd",
                    "order": "market_cap_desc",
                    "per_page": limit,
                    "page": 1,
                    "sparkline": "false"
                }
            )

            response.raise_for_status()
            coins = response.json()

        return {
            "source": "CoinGecko",
            "ranking": "market capitalization",
            "count": len(coins),
            "coins": coins
        }

    except httpx.HTTPError as e:
        raise HTTPException(
            status_code=502,
            detail=f"CoinGecko error: {str(e)}"
        )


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
