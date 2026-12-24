async def okx_fallback(limit=100, symbol="BTC-USDT", timeframe="1m"):
    url = "https://www.okx.com/api/v5/market/candles"

    params = {
        "instId": symbol,
        "bar": timeframe,
        "limit": str(min(int(limit), 300))
    }

    async with httpx.AsyncClient(timeout=15) as client:
        response = await client.get(url, params=params)
        response.raise_for_status()
        result = response.json()

    if result.get("code") != "0":
        raise Exception(f"OKX API error: {result.get('msg')}")

    candles = []

    for item in reversed(result.get("data", [])):
        candles.append({
            "time": int(item[0]),
            "open": float(item[1]),
            "high": float(item[2]),
            "low": float(item[3]),
            "close": float(item[4]),
            "volume": float(item[5]),
            "confirmed": item[8] == "1"
        })

    return candles

