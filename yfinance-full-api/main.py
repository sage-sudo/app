from fastapi import FastAPI, Query, Response, HTTPException, status
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from typing import Optional, List
import yfinance as yf
import pandas as pd
import io
import asyncio
import re
from datetime import date

app = FastAPI(title="Yahoo Finance Extraction Service", description="Fetch historical stock data using yfinance", version="2.0")


# Mount frontend under /static to avoid overshadowing API routes
app.mount("/static", StaticFiles(directory="frontend", html=True), name="frontend_static")


ALLOWED_INTERVALS = {"1m","2m","5m","15m","30m","60m","90m","1d","5d","1wk","1mo","3mo"}
SYMBOL_RE = re.compile(r"^[A-Za-z0-9\.\-]{1,20}$")


def validate_symbols(symbols: str) -> List[str]:
    """Validate and parse comma-separated symbols."""
    parts = [s.strip() for s in symbols.split(",") if s.strip()]
    if not parts:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="symbols must contain at least one ticker")
    for p in parts:
        if not SYMBOL_RE.match(p):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"invalid symbol format: {p}")
    return parts


def validate_interval(interval: str) -> str:
    """Validate interval is in the allowed set."""
    if interval not in ALLOWED_INTERVALS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"interval must be one of: {', '.join(sorted(ALLOWED_INTERVALS))}"
        )
    return interval


def validate_date_range(start_date: Optional[date], end_date: Optional[date]) -> None:
    """Validate that start_date <= end_date."""
    if start_date and end_date and start_date > end_date:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="start_date must be before or equal to end_date"
        )


async def _fetch_history_with_retries(symbol: str, start_date: Optional[date], end_date: Optional[date], interval: str, retries: int = 3, base_backoff: float = 0.5):
    last_exc = None
    for attempt in range(1, retries + 1):
        try:
            ticker = yf.Ticker(symbol)
            # run blocking call in threadpool to avoid blocking the event loop
            df = await asyncio.to_thread(ticker.history, start=start_date, end=end_date, interval=interval)
            return df
        except Exception as exc:
            last_exc = exc
            # simple exponential backoff
            if attempt < retries:
                await asyncio.sleep(base_backoff * (2 ** (attempt - 1)))
            else:
                break
    raise last_exc


@app.get("/")
async def root():
    # Serve the frontend index at the site root. Static files are available under /static/*
    return FileResponse("frontend/index.html")


@app.get("/historical-data")
async def get_historical_data(
    symbols: str = Query(..., description="Comma-separated stock symbols, e.g., AAPL,MSFT"),
    start_date: Optional[date] = Query(None, description="Start date YYYY-MM-DD"),
    end_date: Optional[date] = Query(None, description="End date YYYY-MM-DD"),
    interval: str = Query("1d", description="Data interval: 1m, 5m, 1d, 1wk, 1mo")
):
    """Fetch historical data for one or more symbols with validation and retries."""
    # Validate inputs
    symbol_list = validate_symbols(symbols)
    validate_interval(interval)
    validate_date_range(start_date, end_date)

    data_dict = {}

    for symbol in symbol_list:
        try:
            df = await _fetch_history_with_retries(symbol, start_date, end_date, interval)
        except Exception as exc:
            # record per-symbol error but continue for others
            data_dict[symbol] = {"error": "failed to fetch data", "detail": str(exc)}
            continue

        if df is None or getattr(df, "empty", True):
            data_dict[symbol] = {"error": "No data found"}
        else:
            df.reset_index(inplace=True)
            data_dict[symbol] = df.to_dict(orient="records")

    return data_dict


@app.get("/download-csv")
async def download_csv(
    symbols: str = Query(..., description="Comma-separated stock symbols, e.g., AAPL,MSFT"),
    start_date: Optional[date] = Query(None, description="Start date YYYY-MM-DD"),
    end_date: Optional[date] = Query(None, description="End date YYYY-MM-DD"),
    interval: str = Query("1d", description="Data interval: 1m, 5m, 1d, 1wk, 1mo")
):
    """Download combined CSV for requested symbols. Uses the same validation and retry logic."""
    # Validate inputs
    symbol_list = validate_symbols(symbols)
    validate_interval(interval)
    validate_date_range(start_date, end_date)

    combined_df = pd.DataFrame()

    for symbol in symbol_list:
        try:
            df = await _fetch_history_with_retries(symbol, start_date, end_date, interval)
        except Exception as exc:
            # skip failed symbol but continue
            continue

        if df is not None and not df.empty:
            df.reset_index(inplace=True)
            df.insert(0, "Symbol", symbol)
            combined_df = pd.concat([combined_df, df], ignore_index=True)

    if combined_df.empty:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No data found for given parameters")

    # Convert DataFrame to CSV
    stream = io.StringIO()
    combined_df.to_csv(stream, index=False)
    response = Response(content=stream.getvalue(), media_type="text/csv")
    response.headers["Content-Disposition"] = "attachment; filename=historical_data.csv"
    return response
