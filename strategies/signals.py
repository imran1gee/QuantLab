class MomentumSignals:

    def generate(self, rankings, positions, budget=1000, top_n=10):
        selected = [
            s for s in rankings
            if s["momentum_score"] > 0
        ][:top_n]

        held = {p["symbol"] for p in positions}

        allocation = budget / len(selected) if selected else 0

        signals = []

        for stock in selected:
            symbol = stock["symbol"]

            signals.append({
                "rank": stock["rank"],
                "symbol": symbol,
                "price": stock["price"],
                "score": stock["momentum_score"],
                "action": "HOLD" if symbol in held else "BUY",
                "allocation": 0 if symbol in held else allocation,
            })

        return signals
