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
