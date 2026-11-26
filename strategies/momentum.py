class MomentumStrategy:

    def __init__(self, weights=None):
        self.weights = weights or {
            "momentum_21": 0.25,
            "momentum_63": 0.25,
            "momentum_126": 0.25,
            "momentum_252": 0.25,
        }

    def rank(self, stocks):
        results = []

        for stock in stocks:
            score = sum(
                stock[field] * weight
                for field, weight in self.weights.items()
            )

            results.append({
                **stock,
                "momentum_score": score
            })

        results.sort(
            key=lambda x: x["momentum_score"],
            reverse=True
        )

        for rank, stock in enumerate(results, start=1):
            stock["rank"] = rank

        return results
