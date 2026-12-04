import os
from pathlib import Path
from dotenv import load_dotenv
from webull.core.client import ApiClient
from webull.trade.trade_client import TradeClient

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


class WebullBroker:

    def __init__(self):
        from brokers.context import require_owner
        require_owner()                      # Webull uses the owner's keys only
        self.api = ApiClient(
            os.environ["WEBULL_APP_KEY"],
            os.environ["WEBULL_APP_SECRET"],
            "us"
        )

        self.api.add_endpoint(
            "us", "api.sandbox.webull.com"
        )

        self.client = TradeClient(self.api)

        accounts = self.accounts()

        if not accounts:
            raise RuntimeError("No Webull paper accounts found")

        configured = os.getenv("WEBULL_ACCOUNT_ID")

        if configured:
            matches = [
                a for a in accounts
                if a["account_id"] == configured
            ]
            if not matches:
                raise RuntimeError("Configured account not found")
            self.account_id = configured

        elif len(accounts) == 1:
            self.account_id = accounts[0]["account_id"]

        else:
            raise RuntimeError(
                "Multiple accounts found. Configure WEBULL_ACCOUNT_ID."
            )

    @staticmethod
    def parse(response):
        if response.status_code != 200:
            raise RuntimeError(
                f"Webull HTTP error: {response.status_code}"
            )
        return response.json()

    def accounts(self):
        return self.parse(
            self.client.account_v2.get_account_list()
        )

    def account_summary(self):
        return self.parse(
            self.client.account_v2.get_account_balance(
                self.account_id
            )
        )

    def positions(self):
        return self.parse(
            self.client.account_v2.get_account_position(
                self.account_id
            )
        )

    def orders(self):
        return self.parse(
            self.client.order_v2.get_order_history(
                self.account_id,
                page_size=50
            )
        )

    def open_orders(self):
        return self.parse(
            self.client.order_v2.get_order_open(
                self.account_id
            )
        )
