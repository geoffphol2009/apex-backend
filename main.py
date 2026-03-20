"""
APEX AI Trading System - Backend Server
FastAPI + Python backend that connects to Alpha Vantage and Alpaca
Deploy this to Render.com for free
"""

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
import httpx
import os
import json
from datetime import datetime, timedelta
from typing import Optional
import asyncio

app = FastAPI(title="APEX Trading System", version="1.0.0")

# Allow your frontend to talk to this backend
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # In production, replace * with your Vercel URL
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── CONFIG FROM ENVIRONMENT VARIABLES ─────────────────────────────────────────
AV_KEY       = os.getenv("ALPHA_VANTAGE_KEY", "")
ALPACA_KEY   = os.getenv("ALPACA_KEY", "")
ALPACA_SECRET= os.getenv("ALPACA_SECRET", "")
ALPACA_MODE  = os.getenv("ALPACA_MODE", "paper")  # "paper" or "live"
SUPABASE_URL = os.getenv("SUPABASE_URL", "")
SUPABASE_KEY = os.getenv("SUPABASE_KEY", "")

ALPACA_BASE  = (
    "https://paper-api.alpaca.markets/v2"
    if ALPACA_MODE == "paper"
    else "https://api.alpaca.markets/v2"
)
AV_BASE = "https://www.alphavantage.co/query"

# Simple in-memory cache to protect free API limits
_cache = {}

def cache_get(key: str, ttl_minutes: int = 15):
    if key in _cache:
        data, ts = _cache[key]
        if datetime.now() - ts < timedelta(minutes=ttl_minutes):
            return data
    return None

def cache_set(key: str, data):
    _cache[key] = (data, datetime.now())

# ── ALPACA HEADERS ─────────────────────────────────────────────────────────────
def alpaca_headers():
    return {
        "APCA-API-KEY-ID": ALPACA_KEY,
        "APCA-API-SECRET-KEY": ALPACA_SECRET,
        "Content-Type": "application/json",
    }

# ── HEALTH CHECK ──────────────────────────────────────────────────────────────
@app.get("/")
async def root():
    return {
        "status": "APEX backend running",
        "mode": ALPACA_MODE,
        "av_configured": bool(AV_KEY),
        "alpaca_configured": bool(ALPACA_KEY and ALPACA_SECRET),
        "timestamp": datetime.now().isoformat()
    }

@app.get("/health")
async def health():
    return {"status": "ok", "timestamp": datetime.now().isoformat()}

# ── STOCK PRICE DATA ──────────────────────────────────────────────────────────
@app.get("/price/{symbol}")
async def get_price(symbol: str):
    """Get daily OHLCV data for a symbol from Alpha Vantage"""
    cache_key = f"price_{symbol}"
    cached = cache_get(cache_key, ttl_minutes=15)
    if cached:
        return cached

    if not AV_KEY:
        raise HTTPException(status_code=400, detail="Alpha Vantage API key not configured")

    async with httpx.AsyncClient() as client:
        resp = await client.get(AV_BASE, params={
            "function": "TIME_SERIES_DAILY",
            "symbol": symbol,
            "outputsize": "compact",
            "apikey": AV_KEY,
        }, timeout=15)
        data = resp.json()

    if "Time Series (Daily)" not in data:
        raise HTTPException(status_code=404, detail=f"No price data for {symbol}: {data.get('Note', data.get('Information', 'Unknown error'))}")

    ts = data["Time Series (Daily)"]
    dates = sorted(ts.keys(), reverse=True)[:60]  # last 60 trading days
    closes = [float(ts[d]["4. close"]) for d in dates]
    volumes = [int(ts[d]["5. volume"]) for d in dates]

    result = {
        "symbol": symbol,
        "dates": dates,
        "closes": closes,
        "volumes": volumes,
        "latest_price": closes[0],
        "prev_close": closes[1] if len(closes) > 1 else closes[0],
        "change_pct": ((closes[0] - closes[1]) / closes[1] * 100) if len(closes) > 1 else 0,
    }
    cache_set(cache_key, result)
    return result

# ── FUNDAMENTALS ──────────────────────────────────────────────────────────────
@app.get("/fundamentals/{symbol}")
async def get_fundamentals(symbol: str):
    """Get company overview / fundamentals from Alpha Vantage"""
    cache_key = f"fundamentals_{symbol}"
    cached = cache_get(cache_key, ttl_minutes=60)  # cache 1 hour
    if cached:
        return cached

    if not AV_KEY:
        raise HTTPException(status_code=400, detail="Alpha Vantage API key not configured")

    async with httpx.AsyncClient() as client:
        resp = await client.get(AV_BASE, params={
            "function": "OVERVIEW",
            "symbol": symbol,
            "apikey": AV_KEY,
        }, timeout=15)
        data = resp.json()

    if not data or "Symbol" not in data:
        raise HTTPException(status_code=404, detail=f"No fundamentals for {symbol}")

    result = {
        "symbol": symbol,
        "name": data.get("Name", symbol),
        "sector": data.get("Sector", ""),
        "industry": data.get("Industry", ""),
        "PERatio": data.get("PERatio", "0"),
        "PEGRatio": data.get("PEGRatio", "0"),
        "PriceToBookRatio": data.get("PriceToBookRatio", "0"),
        "EPS": data.get("EPS", "0"),
        "QuarterlyEarningsGrowthYOY": data.get("QuarterlyEarningsGrowthYOY", "0"),
        "QuarterlyRevenueGrowthYOY": data.get("QuarterlyRevenueGrowthYOY", "0"),
        "ProfitMargin": data.get("ProfitMargin", "0"),
        "OperatingMarginTTM": data.get("OperatingMarginTTM", "0"),
        "ReturnOnEquityTTM": data.get("ReturnOnEquityTTM", "0"),
        "DebtToEquityRatio": data.get("DebtToEquityRatio", "0"),
        "52WeekHigh": data.get("52WeekHigh", "0"),
        "52WeekLow": data.get("52WeekLow", "0"),
        "50DayMovingAverage": data.get("50DayMovingAverage", "0"),
        "200DayMovingAverage": data.get("200DayMovingAverage", "0"),
        "AnalystTargetPrice": data.get("AnalystTargetPrice", "0"),
    }
    cache_set(cache_key, result)
    return result

# ── NEWS SENTIMENT ────────────────────────────────────────────────────────────
@app.get("/sentiment/{symbol}")
async def get_sentiment(symbol: str):
    """Get news sentiment from Alpha Vantage"""
    cache_key = f"sentiment_{symbol}"
    cached = cache_get(cache_key, ttl_minutes=30)
    if cached:
        return cached

    if not AV_KEY:
        return {"symbol": symbol, "score": 0.5, "articleCount": 0, "label": "neutral"}

    async with httpx.AsyncClient() as client:
        resp = await client.get(AV_BASE, params={
            "function": "NEWS_SENTIMENT",
            "tickers": symbol,
            "limit": 20,
            "apikey": AV_KEY,
        }, timeout=15)
        data = resp.json()

    feed = data.get("feed", [])
    if not feed:
        return {"symbol": symbol, "score": 0.5, "articleCount": 0, "label": "neutral"}

    scores = []
    for article in feed[:20]:
        for ts in article.get("ticker_sentiment", []):
            if ts.get("ticker") == symbol:
                try:
                    scores.append(float(ts.get("ticker_sentiment_score", 0)))
                except:
                    pass

    avg_score = sum(scores) / len(scores) if scores else 0
    # Normalize from [-1,1] to [0,1]
    normalized = (avg_score + 1) / 2

    label = "bullish" if normalized > 0.6 else "bearish" if normalized < 0.4 else "neutral"
    result = {
        "symbol": symbol,
        "score": round(normalized, 3),
        "rawScore": round(avg_score, 3),
        "articleCount": len(scores),
        "label": label,
    }
    cache_set(cache_key, result)
    return result

# ── SCORE A SINGLE STOCK ──────────────────────────────────────────────────────
@app.get("/score/{symbol}")
async def score_symbol(symbol: str):
    """Run full 7-factor scoring on a symbol"""
    try:
        price_data, fundamentals, sentiment = await asyncio.gather(
            get_price(symbol),
            get_fundamentals(symbol),
            get_sentiment(symbol),
            return_exceptions=True
        )

        scores = {}
        closes = price_data.get("closes", []) if not isinstance(price_data, Exception) else []

        # ── Technical signals ──
        if len(closes) >= 20:
            recent = closes[0]
            sma20 = sum(closes[:20]) / 20
            sma50 = sum(closes[:50]) / 50 if len(closes) >= 50 else sma20

            scores["trend"] = 8 if recent > sma20 > sma50 else 5 if recent > sma20 else 2

            gains, losses = [], []
            for i in range(1, min(15, len(closes))):
                d = closes[i-1] - closes[i]
                (gains if d >= 0 else losses).append(abs(d))
            avg_g = sum(gains)/14 if gains else 0
            avg_l = sum(losses)/14 if losses else 0.001
            rsi = 100 - 100 / (1 + avg_g / avg_l)
            scores["rsi"] = 9 if rsi < 30 else 7 if rsi < 45 else 5 if rsi < 60 else 3 if rsi < 70 else 1

            mom = (closes[0] - closes[9]) / closes[9] * 100 if len(closes) >= 10 else 0
            scores["momentum"] = 9 if mom > 5 else 7 if mom > 2 else 5 if mom > 0 else 3 if mom > -2 else 1

            atr_returns = [abs(closes[i]-closes[i+1])/closes[i+1] for i in range(min(13, len(closes)-1))]
            atr = sum(atr_returns)/len(atr_returns) if atr_returns else 0
            scores["volatility"] = 8 if atr < 0.01 else 6 if atr < 0.02 else 4 if atr < 0.04 else 2

        # ── Fundamental signals ──
        if not isinstance(fundamentals, Exception):
            pe = float(fundamentals.get("PERatio", 0) or 0)
            scores["value"] = 9 if 0 < pe < 20 else 7 if pe < 30 else 5 if pe < 40 else 3 if pe < 60 else 2

            eps_g = float(fundamentals.get("QuarterlyEarningsGrowthYOY", 0) or 0)
            scores["growth"] = 9 if eps_g > 0.2 else 7 if eps_g > 0.1 else 5 if eps_g > 0 else 2

            pm = float(fundamentals.get("ProfitMargin", 0) or 0)
            scores["profitability"] = 9 if pm > 0.2 else 7 if pm > 0.1 else 5 if pm > 0.05 else 2

        # ── Sentiment signals ──
        if not isinstance(sentiment, Exception):
            s = sentiment.get("score", 0.5)
            scores["sentiment"] = 9 if s > 0.7 else 7 if s > 0.55 else 5 if s > 0.45 else 3 if s > 0.3 else 1
            scores["news_volume"] = 8 if sentiment.get("articleCount", 0) > 10 else 6 if sentiment.get("articleCount", 0) > 5 else 4

        composite = round(sum(scores.values()) / len(scores), 1) if scores else 5.0
        action = "BUY" if composite >= 7 else "WATCH" if composite >= 5 else "AVOID"

        reasons = []
        exits = []
        if scores.get("trend", 0) >= 7: reasons.append("price trending above 20-day and 50-day averages")
        if scores.get("rsi", 0) >= 7: reasons.append("RSI indicates oversold — momentum reversal likely")
        if scores.get("momentum", 0) >= 7: reasons.append("strong upward momentum over last 10 days")
        if scores.get("growth", 0) >= 7: reasons.append("earnings growth is strong year-over-year")
        if scores.get("sentiment", 0) >= 7: reasons.append("news sentiment has turned strongly positive")
        if scores.get("value", 0) >= 7: reasons.append("stock is trading at an attractive valuation")
        if not reasons: reasons = ["Signals present but below strong buy threshold — monitoring"]
        if scores.get("trend", 5) < 4: exits.append("trend breaks below 20-day moving average")
        exits += ["price drops 6% from entry (automatic stop-loss)", "composite score falls below 4.0", "10 trading days elapse (time-based exit)"]

        return {
            "symbol": symbol,
            "composite": composite,
            "action": action,
            "confidence": min(100, round(len(scores) / 10 * 100)),
            "breakdown": scores,
            "reasons": reasons,
            "exits": exits[:3],
            "price": price_data.get("latest_price", 0) if not isinstance(price_data, Exception) else 0,
            "change_pct": price_data.get("change_pct", 0) if not isinstance(price_data, Exception) else 0,
            "name": fundamentals.get("name", symbol) if not isinstance(fundamentals, Exception) else symbol,
            "sector": fundamentals.get("sector", "") if not isinstance(fundamentals, Exception) else "",
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# ── SCAN ENTIRE WATCHLIST ──────────────────────────────────────────────────────
@app.post("/scan")
async def scan_watchlist(body: dict):
    """Score all symbols in the watchlist"""
    symbols = body.get("symbols", [])
    if not symbols:
        raise HTTPException(status_code=400, detail="No symbols provided")

    results = []
    # Process in batches to respect rate limits
    for symbol in symbols[:15]:  # cap at 15 for free tier
        try:
            scored = await score_symbol(symbol)
            results.append(scored)
            await asyncio.sleep(0.5)  # respect AV rate limit
        except Exception as e:
            results.append({"symbol": symbol, "composite": 5.0, "action": "WATCH", "error": str(e)})

    results.sort(key=lambda x: x.get("composite", 0), reverse=True)
    return {"signals": results, "scanned_at": datetime.now().isoformat(), "count": len(results)}

# ── ALPACA ACCOUNT ─────────────────────────────────────────────────────────────
@app.get("/account")
async def get_account():
    """Get Alpaca account info"""
    if not ALPACA_KEY:
        raise HTTPException(status_code=400, detail="Alpaca not configured")

    async with httpx.AsyncClient() as client:
        resp = await client.get(f"{ALPACA_BASE}/account", headers=alpaca_headers(), timeout=10)
        if resp.status_code != 200:
            raise HTTPException(status_code=resp.status_code, detail=resp.text)
        data = resp.json()

    return {
        "portfolio_value": float(data.get("portfolio_value", 0)),
        "cash": float(data.get("cash", 0)),
        "equity": float(data.get("equity", 0)),
        "buying_power": float(data.get("buying_power", 0)),
        "status": data.get("status", ""),
        "mode": ALPACA_MODE,
        "currency": data.get("currency", "USD"),
    }

# ── ALPACA POSITIONS ──────────────────────────────────────────────────────────
@app.get("/positions")
async def get_positions():
    """Get current open positions from Alpaca"""
    if not ALPACA_KEY:
        raise HTTPException(status_code=400, detail="Alpaca not configured")

    async with httpx.AsyncClient() as client:
        resp = await client.get(f"{ALPACA_BASE}/positions", headers=alpaca_headers(), timeout=10)
        if resp.status_code != 200:
            raise HTTPException(status_code=resp.status_code, detail=resp.text)
        positions = resp.json()

    return [{
        "symbol": p.get("symbol"),
        "qty": float(p.get("qty", 0)),
        "entryPrice": float(p.get("avg_entry_price", 0)),
        "currentPrice": float(p.get("current_price", 0)),
        "marketValue": float(p.get("market_value", 0)),
        "unrealizedPL": float(p.get("unrealized_pl", 0)),
        "unrealizedPLpct": float(p.get("unrealized_plpc", 0)) * 100,
        "side": p.get("side", "long"),
    } for p in positions]

# ── ALPACA ORDERS ─────────────────────────────────────────────────────────────
@app.get("/orders")
async def get_orders():
    """Get recent orders from Alpaca"""
    if not ALPACA_KEY:
        raise HTTPException(status_code=400, detail="Alpaca not configured")

    async with httpx.AsyncClient() as client:
        resp = await client.get(
            f"{ALPACA_BASE}/orders",
            headers=alpaca_headers(),
            params={"status": "all", "limit": 50},
            timeout=10
        )
        if resp.status_code != 200:
            raise HTTPException(status_code=resp.status_code, detail=resp.text)
        orders = resp.json()

    return [{
        "id": o.get("id"),
        "symbol": o.get("symbol"),
        "qty": float(o.get("qty", 0)),
        "side": o.get("side"),
        "type": o.get("type"),
        "status": o.get("status"),
        "filled_avg_price": float(o.get("filled_avg_price") or 0),
        "submitted_at": o.get("submitted_at"),
        "filled_at": o.get("filled_at"),
    } for o in orders]

# ── PLACE ORDER ───────────────────────────────────────────────────────────────
@app.post("/order")
async def place_order(body: dict):
    """Place a buy or sell order through Alpaca"""
    if not ALPACA_KEY:
        raise HTTPException(status_code=400, detail="Alpaca not configured")

    symbol = body.get("symbol")
    qty = body.get("qty")
    side = body.get("side", "buy")  # "buy" or "sell"
    order_type = body.get("type", "market")
    time_in_force = body.get("time_in_force", "day")

    if not symbol or not qty:
        raise HTTPException(status_code=400, detail="symbol and qty required")

    order_data = {
        "symbol": symbol,
        "qty": str(qty),
        "side": side,
        "type": order_type,
        "time_in_force": time_in_force,
    }

    # Add stop-loss if provided
    if body.get("stop_loss"):
        order_data["order_class"] = "oto"
        order_data["stop_loss"] = {"stop_price": str(body["stop_loss"])}

    async with httpx.AsyncClient() as client:
        resp = await client.post(
            f"{ALPACA_BASE}/orders",
            headers=alpaca_headers(),
            json=order_data,
            timeout=10
        )
        if resp.status_code not in [200, 201]:
            raise HTTPException(status_code=resp.status_code, detail=resp.text)
        return resp.json()

# ── CANCEL ORDER ──────────────────────────────────────────────────────────────
@app.delete("/order/{order_id}")
async def cancel_order(order_id: str):
    """Cancel a pending order"""
    if not ALPACA_KEY:
        raise HTTPException(status_code=400, detail="Alpaca not configured")

    async with httpx.AsyncClient() as client:
        resp = await client.delete(
            f"{ALPACA_BASE}/orders/{order_id}",
            headers=alpaca_headers(),
            timeout=10
        )
        if resp.status_code not in [200, 204]:
            raise HTTPException(status_code=resp.status_code, detail=resp.text)
        return {"status": "cancelled", "order_id": order_id}

# ── MARKET REGIME DETECTION ───────────────────────────────────────────────────
@app.get("/regime")
async def get_regime():
    """Detect current market regime using SPY ETF"""
    try:
        spy_data = await get_price("SPY")
        closes = spy_data.get("closes", [])
        if len(closes) < 20:
            return {"regime": "unknown", "description": "Insufficient data", "color": "#94a3b8"}

        returns = [(closes[i] - closes[i+1]) / closes[i+1] for i in range(min(19, len(closes)-1))]
        avg = sum(returns) / len(returns)
        variance = sum((r - avg)**2 for r in returns) / len(returns)
        vol = variance ** 0.5

        if avg > 0.001 and vol < 0.015:
            return {"regime": "bull", "description": "Trending upward, low volatility — full signals active", "color": "#10b981"}
        elif avg < -0.001 and vol > 0.015:
            return {"regime": "bear", "description": "Declining, high volatility — defensive mode, reduced sizing", "color": "#ef4444"}
        elif abs(avg) < 0.0005:
            return {"regime": "sideways", "description": "Ranging market — mean-reversion signals preferred", "color": "#f59e0b"}
        else:
            return {"regime": "transitional", "description": "Market in transition — monitoring closely", "color": "#8b5cf6"}
    except:
        return {"regime": "unknown", "description": "Unable to detect — check API key", "color": "#94a3b8"}
