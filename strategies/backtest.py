import json
import numpy as np
import pandas as pd
from time import perf_counter


def metrics(equity):
    returns = equity.pct_change().dropna()
    years = (equity.index[-1] - equity.index[0]).days / 365.25

    return {
        "final_value": float(equity.iloc[-1]),
        "total_return": float((equity.iloc[-1] / equity.iloc[0] - 1) * 100),
        "annual_return": float(
            ((equity.iloc[-1] / equity.iloc[0]) ** (1 / years) - 1) * 100
        ),
        "volatility": float(returns.std() * np.sqrt(252) * 100),
        "sharpe": float(
            returns.mean() / returns.std() * np.sqrt(252)
        ) if returns.std() > 0 else 0,
        "max_drawdown": float(
            (1 - equity / equity.cummax()).max() * 100
        )
    }


def run():
    start = perf_counter()

    initial_capital = 10000
    cost = 0.001
    top_n = 10

    df = pd.read_csv("data/backtest_history.csv")
    df["date"] = pd.to_datetime(
        df["timestamp"], utc=True
    ).dt.tz_convert("America/New_York").dt.normalize().dt.tz_localize(None)

    close = df.pivot(
        index="date", columns="symbol", values="close"
    ).sort_index()

    opening = df.pivot(
        index="date", columns="symbol", values="open"
    ).sort_index()

    close = close.loc[close["SPY"].notna()]
    opening = opening.reindex(close.index)

    scores = sum(
        close.pct_change(n, fill_method=None)
        for n in [21, 63, 126, 252]
    ) / 4

    scores = scores.drop(columns="SPY")

    dates = close.index[
        close.index >= close.index[-1] - pd.DateOffset(years=5)
    ]

    cash = float(initial_capital)
    holdings = {}
    last_month = None
    equity = []
    trades = 0
    rebalances = 0
    fees = 0.0

    for date in dates:
        i = close.index.get_loc(date)
        month = (date.year, date.month)

        if month != last_month and i > 0:
            previous = scores.iloc[i - 1]

            selected = previous[
                previous > 0
            ].dropna().nlargest(top_n).index.tolist()

            selected = [
                s for s in selected
                if pd.notna(opening.at[date, s])
                and opening.at[date, s] > 0
            ]

            for symbol in list(holdings):
                price = opening.at[date, symbol]

                if pd.isna(price):
                    continue

                value = holdings.pop(symbol) * price
                fee = value * cost
                cash += value - fee
                fees += fee
                trades += 1

            selected = [
                s for s in selected if s not in holdings
            ]

            if selected:
                allocation = cash / len(selected)

                for symbol in selected:
                    price = opening.at[date, symbol]
                    value = allocation / (1 + cost)
                    fee = value * cost

                    holdings[symbol] = value / price
                    cash -= value + fee
                    fees += fee
                    trades += 1

            last_month = month
            rebalances += 1

        value = cash

        for symbol, quantity in holdings.items():
            price = close.loc[:date, symbol].dropna().iloc[-1]
            value += quantity * price

        equity.append(value)

    strategy = pd.Series(equity, index=dates)

    benchmark = (
        initial_capital
        * close.loc[dates, "SPY"]
        / opening.loc[dates[0], "SPY"]
    )

    # Include starting capital before the first trading session.
    baseline = dates[0] - pd.Timedelta(days=1)

    strategy = pd.concat([
        pd.Series([initial_capital], index=[baseline]),
        strategy
    ])

    benchmark = pd.concat([
        pd.Series([initial_capital], index=[baseline]),
        benchmark
    ])

    sr = strategy.pct_change().dropna()
    br = benchmark.pct_change().dropna()

    beta = sr.cov(br) / br.var()
    alpha = (sr.mean() - beta * br.mean()) * 252 * 100

    results = {
        "strategy": metrics(strategy),
        "benchmark": metrics(benchmark),
        "alpha": float(alpha),
        "beta": float(beta),
        "initial_capital": initial_capital,
        "trades": trades,
        "rebalances": rebalances,
        "transaction_costs": float(fees),
        "start": str(dates[0].date()),
        "end": str(dates[-1].date()),
        "securities": len(scores.columns),
        "dates": strategy.index.strftime("%Y-%m-%d").tolist(),
        "strategy_equity": strategy.round(2).tolist(),
        "benchmark_equity": benchmark.round(2).tolist()
    }

    with open("data/backtest_results.json", "w") as f:
        json.dump(results, f, indent=2)

    print("\nBACKTEST RESULTS\n")

    comparison = pd.DataFrame({
        "Momentum": results["strategy"],
        "SPY": results["benchmark"]
    })

    print(comparison.round(3).to_string())

    print("\nAlpha (%):", round(alpha, 3))
    print("Beta:", round(beta, 3))
    print("Trades:", trades)
    print("Rebalances:", rebalances)
    print("Transaction costs: $", round(fees, 2))
    print("Period:", results["start"], "to", results["end"])
    print("Execution time:", round(perf_counter()-start, 2), "seconds")


if __name__ == "__main__":
    run()
