# QuantLab

<p align="left">
  <img src="docs/images/alpaca.png" height="65" alt="Alpaca">
  &nbsp;&nbsp;&nbsp;&nbsp;
  <img src="docs/images/webull.png" height="65" alt="Webull">
</p>

### Quantitative Research & Multi-Broker Paper Trading Platform

## Author

**Muhammad Imran, PhD**

Computational Physics | Quantitative Research |
Scientific Computing | Algorithmic Trading

- Website: https://imran1gee.github.io
- GitHub: https://github.com/imran1gee
## Motivation

I developed QuantLab to experiment with real-world financial market data and investigate how different trading strategies perform under changing market conditions.

The platform allows me to develop, backtest, and evaluate quantitative trading models, analyze their risk and return characteristics, and test their performance through paper trading using Alpaca and Webull APIs.

My objective is to bridge mathematical modeling, statistical analysis, and practical algorithmic trading within a single research environment.

## QuantLab Research Goals

- **Explore the market:** Monitor stock prices, trading volumes, volatility, and technical indicators.
- **Find trading opportunities:** Screen thousands of US-listed securities and rank stocks using quantitative models.
- **Develop trading strategies:** Investigate market momentum across different time horizons and generate systematic trading signals.
- **Test before investing:** Evaluate trading strategies using historical market data and compare their performance against the S&P 500 (SPY).
- **Experiment with paper trading:** Place simulated buy and sell orders through supported Alpaca and Webull broker integrations without risking real capital.
- **Monitor portfolio performance:** Track positions, available capital, profits, losses, and investment returns.
- **Manage trade execution:** Preview and validate orders before submission, with safeguards against duplicate transactions.

## Example Application Architecture

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 13, "rankSpacing": 16}, "themeVariables": {"fontSize": "42px"}}}%%
flowchart LR
    A[Market Data] --> B[Screening]
    B --> C[Ranking]
    C --> D[Strategy]
    D --> E[Backtest]
    D --> F[Signals]
    F --> G[Validation]
    I[Manual Trade] --> G
    G --> H[Alpaca]
    G --> J[Webull]
    H --> K[Portfolio]
    J --> K
```

## Quantitative Strategy

The current strategy uses multi-horizon momentum
to rank securities.

## Quantitative Strategy: Multi-Horizon Momentum

The idea behind this strategy is to identify stocks that
have demonstrated strong price performance over different
time periods. Rather than relying on recent price movements
alone, I combine short-term and long-term returns to
evaluate the overall momentum of each stock.

The historical return over a period of N trading days
is defined as:

```math
R_N(t) = \frac{P_t-P_{t-N}}{P_{t-N}}
```

where:

- P(t) is the current stock price.
- P(t-N) is the stock price N trading days earlier.
- N is the historical lookback period.

I use four trading horizons:

| Lookback Period | Approximate Duration | Weight |
|---|---|---:|
| 21 trading days | 1 month | 25% |
| 63 trading days | 3 months | 25% |
| 126 trading days | 6 months | 25% |
| 252 trading days | 12 months | 25% |

The combined momentum score for each stock is:

```math
S_i = \frac{1}{4}\left(R_{21}+R_{63}+R_{126}+R_{252}\right)
```

Stocks are ranked in descending order of their momentum
scores. The ten highest-ranked stocks with positive scores
are selected for an equally weighted portfolio.

The strategy is evaluated through historical backtesting
and compared against SPY to investigate whether momentum-based
stock selection provides an advantage over passive investing.

### Portfolio Construction

The portfolio consists of the ten highest-ranked stocks with positive momentum scores. Capital is distributed equally, with 10% allocated to each stock when all ten are selected.

In the backtest, the portfolio is rebalanced monthly based on updated momentum rankings. Its performance is compared against SPY, accounting for a transaction cost of 0.1% on each purchase and sale.

## Preliminary Backtesting Results

Backtesting means testing a trading strategy using historical market data to understand how it would have performed in the past.

I tested the momentum strategy over five years, from November 2021 to November 2026, starting with a hypothetical investment of $10,000. For comparison, I invested the same hypothetical amount in SPY, an exchange-traded fund that tracks the S&P 500.

| Metric | Momentum Strategy | SPY |
|---|---:|---:|
| Final portfolio value | $123,857 | $15,500 |
| Total return | 1,138.58% | 55.00% |
| Annualized return | 65.43% | 9.16% |
| Annualized volatility | 45.96% | 17.34% |
| Sharpe ratio | 1.331 | 0.594 |
| Maximum drawdown | 50.50% | 25.38% |

### Understanding the Results

- **Final portfolio value:** How much the initial $10,000 investment would have been worth at the end of the five-year period.
- **Total return:** The percentage gain over the entire investment period.
- **Annualized return:** The equivalent compounded yearly growth rate of the investment.
- **Annualized volatility:** How much investment returns fluctuate. Higher volatility indicates greater uncertainty and risk.
- **Sharpe ratio:** Measures how much excess return is earned relative to the risk taken. A higher value generally indicates better risk-adjusted performance.
- **Maximum drawdown:** The largest percentage decline from a previous portfolio peak during the investment period.

### What Do These Results Tell Us?

The momentum strategy generated substantially higher historical returns than SPY, but it also involved considerably higher risk. At one point, the portfolio lost approximately half its value relative to its previous peak.

These results are preliminary. Since the stocks were selected using recent market information, the backtest may favor companies that survived or performed well. This can make historical performance appear better than it would have been in practice.

Further testing with unbiased historical stock selection and forward paper trading is necessary before drawing conclusions about the strategy's effectiveness.
## Broker Integration

| Feature | Alpaca | Webull |
|---|---|---|
| Account monitoring | Verified | Verified |
| Portfolio API | Verified | Verified |
| Order history API | Verified | Verified |
| Dollar-based buy preview | Supported | Verified |
| Share-based limit buy | Implemented | Implemented |
| Buy submission | Implemented | Implemented |
| Sell submission | Implemented | Pending |
| Strategy execution | Pilot implementation | Pending |
| Live trading | Disabled | Disabled |

Actual application-level order execution and fill
handling require further testing.

## Technology Stack

- Python
- Django
- HTML, CSS and JavaScript
- NumPy and pandas
- SQLite
- Chart.js
- Alpaca API
- Webull OpenAPI


```

## Installation

Clone the repository:

```bash
git clone https://github.com/imran1gee/QuantLab.git
cd QuantLab
```

Create a virtual environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Configure credentials:

```bash
cp .env.example .env
```

Populate the environment file with your own paper-trading
credentials. Never publish your API keys.

Initialize the application:

```bash
python manage.py migrate
python manage.py sync_universe
python manage.py update_rankings
```

Generate backtesting results:

```bash
python -m strategies.download_history
python -m strategies.backtest
```

Launch the application:

```bash
python manage.py runserver 127.0.0.1:8000
```

Open http://127.0.0.1:8000 in your browser.

## Security and Limitations

- Paper trading and sandbox use only.
- API credentials must remain in local environment files.
- No production-grade authentication or authorization.
- Not intended for public internet deployment as-is.
- Alpaca IEX data does not represent consolidated market volume.
- Historical results are subject to selection bias.
- Dividends and market slippage are not fully modeled.
- Automated portfolio rebalancing is not yet implemented.
- Webull sell execution requires further development.

## Roadmap

- Intraday quantitative strategies
- Volatility-adjusted position sizing
- Stop-loss and risk management
- Machine-learning-based signal generation
- Multi-broker automated execution
- Walk-forward strategy validation
- Interactive strategy configuration
- Public demonstration environment with simulated data



## Disclaimer

This software is intended for quantitative research and
educational purposes. It is not financial advice and
does not guarantee investment performance.
