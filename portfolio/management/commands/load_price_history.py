from pathlib import Path
from time import perf_counter

import pandas as pd
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from portfolio.models import PriceBar, SyncState

MARKET_TZ = "America/New_York"
BATCH = 500


class Command(BaseCommand):

    help = ("One-time load of data/backtest_history.csv into the PriceBar "
            "table. Only inserts missing rows; never overwrites.")

    def add_arguments(self, parser):
        parser.add_argument(
            "--csv",
            default=str(Path(settings.BASE_DIR) / "data" / "backtest_history.csv"),
        )
        parser.add_argument("--dry-run", action="store_true",
                            help="Read and validate only; write nothing")

    def handle(self, *args, **opts):
        start = perf_counter()
        path = Path(opts["csv"])

        if not path.exists():
            raise CommandError(f"CSV not found: {path}")

        df = pd.read_csv(path)
        rows_read = len(df)

        required = {"symbol", "timestamp", "open", "high", "low", "close", "volume"}
        missing = required - set(df.columns)
        if missing:
            raise CommandError(f"CSV is missing columns: {sorted(missing)}")

        # Trading date = the New York calendar date of the bar's timestamp.
        df["date"] = (
            pd.to_datetime(df["timestamp"], utc=True)
            .dt.tz_convert(MARKET_TZ)
            .dt.date
        )

        # Drop unusable rows rather than failing the whole load.
        price_cols = ["open", "high", "low", "close", "volume"]
        bad = df[price_cols].isna().any(axis=1) | (df["close"] <= 0)
        skipped_bad = int(bad.sum())
        df = df[~bad]

        before_dedupe = len(df)
        df = df.drop_duplicates(["symbol", "date"], keep="last")
        skipped_dupes = before_dedupe - len(df)

        for col in ("trade_count", "vwap"):
            if col not in df.columns:
                df[col] = None

        self.stdout.write(
            f"Read {rows_read:,} rows | {df['symbol'].nunique()} symbols | "
            f"{df['date'].min()} -> {df['date'].max()}"
        )
        self.stdout.write(
            f"Skipped: {skipped_bad} invalid, {skipped_dupes} duplicate"
        )

        if opts["dry_run"]:
            self.stdout.write("Dry run: nothing written.")
            return

        def none_if_nan(v):
            return None if pd.isna(v) else v

        before = PriceBar.objects.count()

        with transaction.atomic():
            objs = []
            for r in df.itertuples(index=False):
                tc = none_if_nan(r.trade_count)
                objs.append(PriceBar(
                    symbol=r.symbol,
                    date=r.date,
                    open=float(r.open),
                    high=float(r.high),
                    low=float(r.low),
                    close=float(r.close),
                    volume=int(r.volume),
                    trade_count=int(tc) if tc is not None else None,
                    vwap=none_if_nan(r.vwap),
                    is_final=True,
                ))
                if len(objs) >= BATCH:
                    PriceBar.objects.bulk_create(objs, ignore_conflicts=True)
                    objs = []
            if objs:
                PriceBar.objects.bulk_create(objs, ignore_conflicts=True)

        SyncState.get()  # make sure the tracking row exists

        after = PriceBar.objects.count()
        self.stdout.write(self.style.SUCCESS(
            f"Inserted {after - before:,} new rows | "
            f"already present {len(df) - (after - before):,} | "
            f"table now has {after:,} rows | "
            f"{perf_counter() - start:.1f}s"
        ))
