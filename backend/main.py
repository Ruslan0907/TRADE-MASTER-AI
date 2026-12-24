
        def make_market_item(ticker, market_type):
            inst_id = str(ticker.get("instId", "")).upper()

            if market_type == "SPOT":
                if not inst_id.endswith("-USDT"):
                    return None
                symbol = inst_id[:-5]
            else:
                if not inst_id.endswith("-USDT-SWAP"):
                    return None
                symbol = inst_id[:-9]

            coin = top_coins.get(symbol)
            if not coin:
                return None

            try:
                last = float(ticker.get("last") or 0)
                open24h = float(ticker.get("open24h") or 0)
                volume_currency = float(ticker.get("volCcy24h") or 0)
                volume_base = float(ticker.get("vol24h") or 0)

                if market_type == "SPOT":
                    volume_usdt = (
                        volume_currency
                        if volume_currency > 0
                        else volume_base * last
                    )
                else:
                    volume_usdt = volume_currency * last

                if last <= 0 or volume_usdt < min_volume_usdt:
                    return None

                change_percent = (
                    ((last - open24h) / open24h) * 100
                    if open24h > 0 else 0
                )

                return {
                    "name": coin["name"],
                    "coingecko_id": coin["id"],
                    "market_cap_rank": coin["rank"],
                    "symbol": symbol,
                    "instId": inst_id,
                    "market": market_type,
                    "price": last,
                    "volume_24h_usdt": round(volume_usdt, 2),
                    "change_24h_percent": round(change_percent, 2),
                    "high_24h": float(ticker.get("high24h") or 0),
                    "low_24h": float(ticker.get("low24h") or 0)
                }

            except (TypeError, ValueError):
                return None

        spot_coins = []
        swap_coins = []

        for ticker in spot_tickers:
            item = make_market_item(ticker, "SPOT")
            if item:
                spot_coins.append(item)

        for ticker in swap_tickers:
            item = make_market_item(ticker, "SWAP")
            if item:
                swap_coins.append(item)

        spot_coins.sort(
            key=lambda item: item["volume_24h_usdt"],
            reverse=True
        )

        swap_coins.sort(
            key=lambda item: item["volume_24h_usdt"],
            reverse=True
        )

        return {
            "status": "success",
            "scanner": "TRADE MASTER AI",
            "version": APP_VERSION,
            "source": {
                "ranking": "CoinGecko",
                "markets": "OKX"
            },
            "top_coins_checked": len(coins),
            "mapping": {
                "method": "unique CoinGecko symbol",
                "unique_symbols": len(top_coins),
                "ambiguous_symbols_skipped": len(ambiguous_symbols),
                "ambiguous_symbols": sorted(ambiguous_symbols.keys())
            },
            "minimum_volume_usdt": min_volume_usdt,
            "market_filter": market,
            "quote_currency": "USDT",
            "results": {
                "spot": {
                    "count": len(spot_coins),
                    "coins": spot_coins
                },
                "swap": {
                    "count": len(swap_coins),
                    "coins": swap_coins
                }
            },
            "total_results": len(spot_coins) + len(swap_coins)
        }

    except HTTPException:
        raise

    except httpx.HTTPStatusError as e:
        raise HTTPException(
            status_code=502,
            detail=f"Market source HTTP error: {e.response.status_code}"
        )

    except httpx.HTTPError as e:
        raise HTTPException(
            status_code=502,
            detail=f"Market source connection error: {str(e)}"
        )

    except Exception as e:
        raise HTTPException(
            status_code=502,
            detail=f"Scanner error: {str(e)}"
        )


@app.get("/scanner/health")
async def scanner_health():
    return {
        "status": "healthy",
        "scanner": "TRADE MASTER AI",
        "version": APP_VERSION,
        "coingecko_key_configured": bool(COINGECKO_API_KEY),
        "sources": ["CoinGecko", "OKX"],
        "markets": ["SPOT", "SWAP"]
    }
