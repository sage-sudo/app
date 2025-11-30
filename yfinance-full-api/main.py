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
from fastapi.responses import StreamingResponse
import plotly.graph_objects as go

app = FastAPI(title="Yahoo Finance Extraction Service", description="Fetch historical stock data using yfinance", version="2.0")


# Mount frontend under /static to avoid overshadowing API routes
app.mount("/static", StaticFiles(directory="frontend", html=True), name="frontend_static")


ALLOWED_INTERVALS = {"1m","2m","5m","15m","30m","60m","90m","1d","5d","1wk","1mo","3mo"}
SYMBOL_RE = re.compile(r"^[A-Za-z0-9\.\-=/]{1,40}$")


def normalize_forex_symbol(s: str) -> str:
    """Normalize common forex symbol formats to Yahoo format (e.g. EURUSD or EUR/USD -> EURUSD=X).

    Rules:
    - If symbol already contains '=' (e.g. EURUSD=X) or endswith '=X', return uppercased symbol.
    - If symbol contains '/', remove it and append '=X'.
    - If symbol is 6 letters like EURUSD, append '=X'.
    - Otherwise return the uppercased symbol unchanged.
    """
    s_up = s.strip().upper()
    if "=" in s_up:
        return s_up
    if "/" in s_up:
        base = s_up.replace("/", "")
        if len(base) == 6 and base.isalpha():
            return f"{base}=X"
        return base
    # plain 6-letter codes like EURUSD -> EURUSD=X
    if len(s_up) == 6 and s_up.isalpha():
        return f"{s_up}=X"
    return s_up


def validate_symbols(symbols: str) -> List[str]:
    """Validate and parse comma-separated symbols, returning normalized symbols."""
    parts = [s.strip() for s in symbols.split(",") if s.strip()]
    if not parts:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="symbols must contain at least one ticker")
    normalized: List[str] = []
    for p in parts:
        if not SYMBOL_RE.match(p):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"invalid symbol format: {p}")
        norm = normalize_forex_symbol(p)
        normalized.append(norm)
    return normalized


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


def _build_candlestick_image(df: pd.DataFrame, symbol: str) -> bytes:
    """Synchronous helper to build an interactive candlestick chart HTML and return bytes."""
    # Ensure the DataFrame index is a DatetimeIndex for plotting
    if not isinstance(df.index, pd.DatetimeIndex):
        if 'Date' in df.columns:
            df = df.set_index(pd.to_datetime(df['Date']))
        else:
            df.index = pd.to_datetime(df.index)

    # Create candlestick chart with Plotly
    fig = go.Figure(data=[go.Candlestick(
        x=df.index,
        open=df['Open'],
        high=df['High'],
        low=df['Low'],
        close=df['Close'],
        name='OHLC'
    )])

    # Add volume as a secondary y-axis (if Volume column exists)
    if 'Volume' in df.columns:
        fig.add_trace(go.Bar(
            x=df.index,
            y=df['Volume'],
            name='Volume',
            yaxis='y2',
            marker=dict(color='rgba(0, 100, 200, 0.3)')
        ))

    # Update layout for better visualization
    fig.update_layout(
        title=f'{symbol} Candlestick Chart',
        yaxis_title='Stock Price (USD)',
        yaxis2=dict(title='Volume', overlaying='y', side='right'),
        xaxis_title='Date',
        template='plotly_dark',
        hovermode='x unified',
        height=600,
        xaxis_rangeslider_visible=False
    )

    # Convert to HTML bytes
    html_str = fig.to_html(include_plotlyjs='cdn', config={'responsive': True})
    return html_str.encode('utf-8')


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


@app.get("/plot-candlestick")
async def plot_candlestick(
    symbols: str = Query(..., description="Single stock symbol to plot, e.g., AAPL"),
    start_date: Optional[date] = Query(None, description="Start date YYYY-MM-DD"),
    end_date: Optional[date] = Query(None, description="End date YYYY-MM-DD"),
    interval: str = Query("1d", description="Data interval: 1d, 1wk, 1mo")
):
    """Return an interactive HTML candlestick chart for a single symbol."""
    # Validate and normalize symbol(s) — only first is used for plotting
    symbol_list = validate_symbols(symbols)
    if len(symbol_list) == 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="no valid symbol provided")
    symbol = symbol_list[0]
    validate_interval(interval)
    validate_date_range(start_date, end_date)

    try:
        df = await _fetch_history_with_retries(symbol, start_date, end_date, interval)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"failed to fetch data: {exc}")

    if df is None or getattr(df, 'empty', True):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No data found for symbol")

    # Generate HTML in threadpool to avoid blocking
    html_bytes = await asyncio.to_thread(_build_candlestick_image, df, symbol)

    return StreamingResponse(io.BytesIO(html_bytes), media_type='text/html')
