"""Supported ticker universe: seed prices and per-ticker parameters for the simulator.

In simulator mode only these tickers can be watched or traded (see is_supported_ticker).
"""

# ticker: (seed price, sigma = annualized volatility, mu = annualized drift, correlation group)
_UNIVERSE: dict[str, tuple[float, float, float, str]] = {
    # Tech / internet
    "AAPL": (190.00, 0.22, 0.05, "tech"),
    "GOOGL": (175.00, 0.25, 0.05, "tech"),
    "MSFT": (420.00, 0.20, 0.05, "tech"),
    "AMZN": (185.00, 0.28, 0.05, "tech"),
    "META": (500.00, 0.30, 0.05, "tech"),
    "NVDA": (800.00, 0.40, 0.08, "tech"),
    "NFLX": (600.00, 0.35, 0.05, "tech"),
    "TSLA": (250.00, 0.50, 0.03, "tech"),  # Correlation override: does its own thing
    "AMD": (160.00, 0.45, 0.06, "tech"),
    "INTC": (35.00, 0.35, 0.01, "tech"),
    "ORCL": (140.00, 0.28, 0.05, "tech"),
    "CRM": (280.00, 0.30, 0.05, "tech"),
    "ADBE": (520.00, 0.30, 0.04, "tech"),
    "AVGO": (170.00, 0.35, 0.07, "tech"),
    "QCOM": (170.00, 0.32, 0.04, "tech"),
    "CSCO": (50.00, 0.20, 0.03, "tech"),
    "IBM": (190.00, 0.20, 0.03, "tech"),
    "TXN": (180.00, 0.25, 0.03, "tech"),
    "MU": (110.00, 0.45, 0.05, "tech"),
    "AMAT": (210.00, 0.38, 0.05, "tech"),
    "NOW": (780.00, 0.32, 0.06, "tech"),
    "UBER": (75.00, 0.38, 0.06, "tech"),
    "SHOP": (75.00, 0.50, 0.06, "tech"),
    "PLTR": (25.00, 0.60, 0.08, "tech"),
    "SNOW": (160.00, 0.50, 0.04, "tech"),
    "ABNB": (150.00, 0.40, 0.04, "tech"),
    "SPOT": (300.00, 0.40, 0.06, "tech"),
    "COIN": (220.00, 0.70, 0.06, "tech"),
    # Financials / payments
    "JPM": (195.00, 0.18, 0.04, "finance"),
    "V": (280.00, 0.17, 0.04, "finance"),
    "MA": (460.00, 0.18, 0.04, "finance"),
    "BAC": (38.00, 0.25, 0.04, "finance"),
    "WFC": (58.00, 0.25, 0.04, "finance"),
    "GS": (460.00, 0.25, 0.04, "finance"),
    "MS": (98.00, 0.25, 0.04, "finance"),
    "C": (62.00, 0.28, 0.03, "finance"),
    "AXP": (230.00, 0.24, 0.04, "finance"),
    "BLK": (800.00, 0.22, 0.04, "finance"),
    "SCHW": (72.00, 0.30, 0.04, "finance"),
    "PYPL": (65.00, 0.35, 0.02, "finance"),
    # Healthcare
    "JNJ": (155.00, 0.15, 0.03, "healthcare"),
    "UNH": (520.00, 0.22, 0.04, "healthcare"),
    "PFE": (28.00, 0.22, 0.01, "healthcare"),
    "MRK": (125.00, 0.18, 0.03, "healthcare"),
    "ABBV": (170.00, 0.20, 0.04, "healthcare"),
    "LLY": (780.00, 0.30, 0.08, "healthcare"),
    "TMO": (570.00, 0.22, 0.04, "healthcare"),
    "ABT": (105.00, 0.18, 0.03, "healthcare"),
    "AMGN": (300.00, 0.20, 0.03, "healthcare"),
    "CVS": (60.00, 0.28, 0.02, "healthcare"),
    # Consumer
    "WMT": (65.00, 0.15, 0.04, "consumer"),
    "KO": (62.00, 0.13, 0.03, "consumer"),
    "PEP": (170.00, 0.14, 0.03, "consumer"),
    "PG": (165.00, 0.14, 0.03, "consumer"),
    "COST": (850.00, 0.20, 0.05, "consumer"),
    "MCD": (290.00, 0.16, 0.03, "consumer"),
    "NKE": (95.00, 0.28, 0.02, "consumer"),
    "SBUX": (95.00, 0.26, 0.03, "consumer"),
    "HD": (360.00, 0.20, 0.04, "consumer"),
    "DIS": (110.00, 0.26, 0.03, "consumer"),
    "TGT": (150.00, 0.28, 0.03, "consumer"),
    "LOW": (240.00, 0.22, 0.04, "consumer"),
    # Energy
    "XOM": (115.00, 0.22, 0.03, "energy"),
    "CVX": (160.00, 0.22, 0.03, "energy"),
    "COP": (115.00, 0.26, 0.03, "energy"),
    "SLB": (48.00, 0.30, 0.03, "energy"),
    "OXY": (60.00, 0.32, 0.03, "energy"),
    # Industrials / aerospace
    "BA": (180.00, 0.32, 0.02, "industrial"),
    "CAT": (340.00, 0.25, 0.04, "industrial"),
    "GE": (160.00, 0.28, 0.05, "industrial"),
    "HON": (205.00, 0.18, 0.03, "industrial"),
    "UPS": (140.00, 0.24, 0.02, "industrial"),
    "LMT": (460.00, 0.18, 0.03, "industrial"),
    "RTX": (100.00, 0.20, 0.03, "industrial"),
    "DE": (390.00, 0.24, 0.04, "industrial"),
    # Telecom
    "T": (17.00, 0.20, 0.02, "telecom"),
    "VZ": (40.00, 0.18, 0.02, "telecom"),
    "TMUS": (160.00, 0.20, 0.04, "telecom"),
}

SEED_PRICES: dict[str, float] = {t: v[0] for t, v in _UNIVERSE.items()}

# Per-ticker GBM parameters
TICKER_PARAMS: dict[str, dict[str, float]] = {
    t: {"sigma": v[1], "mu": v[2]} for t, v in _UNIVERSE.items()
}

# Default parameters for tickers not in the universe (e.g. Massive-only tickers in tests)
DEFAULT_PARAMS: dict[str, float] = {"sigma": 0.25, "mu": 0.05}

# Correlation groups for the simulator's Cholesky decomposition
CORRELATION_GROUPS: dict[str, set[str]] = {}
for _ticker, (_, _, _, _group) in _UNIVERSE.items():
    CORRELATION_GROUPS.setdefault(_group, set()).add(_ticker)

# Intra-group correlation coefficients (all >= CROSS_GROUP_CORR keeps the matrix PSD)
INTRA_GROUP_CORR: dict[str, float] = {
    "tech": 0.6,
    "finance": 0.5,
    "healthcare": 0.4,
    "consumer": 0.4,
    "energy": 0.6,
    "industrial": 0.45,
    "telecom": 0.5,
}
CROSS_GROUP_CORR = 0.3  # Between sectors / unknown tickers
TSLA_CORR = 0.3  # TSLA does its own thing


def is_supported_ticker(ticker: str) -> bool:
    """True if the ticker is in the simulator's supported universe."""
    return ticker.upper().strip() in SEED_PRICES
