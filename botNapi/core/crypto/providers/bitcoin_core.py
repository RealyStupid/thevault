"""Bitcoin Core node and wallet RPC adapter for chain operations."""

import asyncio
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import quote

import aiohttp

from core.config import Configs, get_config
from core.crypto.exceptions import BitcoinBackendError


class BitcoinCoreAdapter:
    """Call a configured Bitcoin Core wallet without handling private keys here."""

    _CHAIN_NAMES = {
        "mainnet": "main",
        "testnet": "test",
        "signet": "signet",
        "regtest": "regtest",
    }

    def __init__(self, config: Configs | None = None):
        self.config = config or get_config()

    def _wallet_url(self, wallet: str | None = None) -> str:
        """Build a wallet-scoped RPC endpoint."""
        base_url = self.config.BITCOIN_RPC_URL.rstrip("/")
        wallet_name = quote(wallet or self.config.BITCOIN_RPC_WALLET, safe="")
        return f"{base_url}/wallet/{wallet_name}"

    async def _auth(self) -> aiohttp.BasicAuth:
        """Load cookie-file authentication or explicit RPC username/password."""
        if self.config.BITCOIN_RPC_COOKIE_FILE:
            try:
                cookie = await asyncio.to_thread(
                    Path(self.config.BITCOIN_RPC_COOKIE_FILE).read_text,
                    encoding="utf-8",
                )
            except OSError as exc:
                raise BitcoinBackendError(
                    "Bitcoin Core cookie file could not be read"
                ) from exc
            username, separator, password = cookie.strip().partition(":")
            if not separator or not username or not password:
                raise BitcoinBackendError("Bitcoin Core cookie file is invalid")
            return aiohttp.BasicAuth(username, password)

        if self.config.BITCOIN_RPC_USER and self.config.BITCOIN_RPC_PASSWORD:
            return aiohttp.BasicAuth(
                self.config.BITCOIN_RPC_USER,
                self.config.BITCOIN_RPC_PASSWORD,
            )
        raise BitcoinBackendError(
            "Configure Bitcoin Core RPC cookie authentication or both RPC credentials"
        )

    async def _call_url(
        self,
        url: str,
        method: str,
        params: tuple[object, ...],
    ) -> object:
        """Invoke an RPC endpoint and surface transport and RPC errors."""
        auth = await self._auth()
        timeout = aiohttp.ClientTimeout(total=30)
        try:
            async with aiohttp.ClientSession(auth=auth, timeout=timeout) as client:
                async with client.post(
                    url,
                    json={
                        "jsonrpc": "1.0",
                        "id": "thevault",
                        "method": method,
                        "params": list(params),
                    },
                ) as response:
                    payload = await response.json(content_type=None)
                    if response.status >= 400:
                        if not isinstance(payload, dict) or payload.get("error") is None:
                            raise BitcoinBackendError(
                                f"Bitcoin Core RPC returned HTTP {response.status}"
                            )
        except BitcoinBackendError:
            raise
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
            raise BitcoinBackendError(
                f"Bitcoin Core RPC call '{method}' failed"
            ) from exc

        if not isinstance(payload, dict):
            raise BitcoinBackendError("Bitcoin Core returned an invalid RPC response")
        error = payload.get("error")
        if error is not None:
            message = (
                error.get("message", "Unknown Bitcoin Core RPC error")
                if isinstance(error, dict)
                else "Unknown Bitcoin Core RPC error"
            )
            raise BitcoinBackendError(f"Bitcoin Core RPC '{method}' failed: {message}")
        return payload.get("result")

    async def call(self, method: str, *params: object) -> object:
        """Invoke the configured wallet RPC endpoint."""
        return await self.call_wallet(
            self.config.BITCOIN_RPC_WALLET,
            method,
            *params,
        )

    async def call_node(self, method: str, *params: object) -> object:
        """Invoke node-scoped RPC methods at the base endpoint."""
        return await self._call_url(
            self.config.BITCOIN_RPC_URL.rstrip("/"),
            method,
            params,
        )

    async def call_wallet(
        self,
        wallet: str,
        method: str,
        *params: object,
    ) -> object:
        """Invoke wallet-scoped RPC for the named loaded wallet."""
        return await self._call_url(
            self._wallet_url(wallet),
            method,
            params,
        )

    async def verify_network(self) -> None:
        """Refuse chain operations if the node is on a different configured network."""
        info = await self.call_node("getblockchaininfo")
        if not isinstance(info, dict):
            raise BitcoinBackendError("Bitcoin Core returned invalid blockchain info")
        expected = self._CHAIN_NAMES[self.config.BITCOIN_NETWORK]
        if info.get("chain") != expected:
            raise BitcoinBackendError(
                f"Bitcoin Core is on '{info.get('chain')}', "
                f"but BITCOIN_NETWORK is '{self.config.BITCOIN_NETWORK}'"
            )

    async def new_deposit_address(self, label: str) -> str:
        """Ask the selected wallet for a fresh native-segwit deposit address."""
        await self.verify_network()
        address = await self.call("getnewaddress", label, "bech32")
        if not isinstance(address, str):
            raise BitcoinBackendError("Bitcoin Core did not return a deposit address")
        return address

    async def validate_address(self, address: str) -> bool:
        """Check that the configured node recognizes the destination address."""
        await self.verify_network()
        result = await self.call("validateaddress", address)
        return isinstance(result, dict) and result.get("isvalid") is True

    async def list_transactions(self) -> list[dict[str, object]]:
        """Read wallet transaction entries in pages for confirmed-deposit scanning."""
        await self.verify_network()
        entries: list[dict[str, object]] = []
        skip = 0
        page_size = 1000
        while True:
            page = await self.call("listtransactions", "*", page_size, skip, True)
            if not isinstance(page, list):
                raise BitcoinBackendError("Bitcoin Core returned invalid transactions")
            typed_page = [entry for entry in page if isinstance(entry, dict)]
            entries.extend(typed_page)
            if len(page) < page_size:
                return entries
            skip += page_size

    async def get_balance_summary(self) -> dict[str, Decimal]:
        """Read confirmed, unconfirmed, and immature BTC wallet balances."""
        await self.verify_network()
        result = await self.call("getbalances")
        if not isinstance(result, dict) or not isinstance(result.get("mine"), dict):
            raise BitcoinBackendError("Bitcoin Core returned invalid wallet balances")
        mine = result["mine"]
        balances: dict[str, Decimal] = {}
        for key in ("trusted", "untrusted_pending", "immature"):
            value = mine.get(key)
            if isinstance(value, bool) or not isinstance(value, (int, float, str)):
                raise BitcoinBackendError(
                    f"Bitcoin Core returned an invalid '{key}' wallet balance"
                )
            try:
                amount = Decimal(str(value))
            except InvalidOperation as exc:
                raise BitcoinBackendError(
                    f"Bitcoin Core returned an invalid '{key}' wallet balance"
                ) from exc
            if not amount.is_finite() or amount < 0:
                raise BitcoinBackendError(
                    f"Bitcoin Core returned an invalid '{key}' wallet balance"
                )
            balances[key] = amount
        return balances

    async def send_to_address(self, address: str, amount_btc: float) -> str:
        """Broadcast a withdrawal through the wallet only when explicitly enabled."""
        if not self.config.BITCOIN_BROADCAST_ENABLED:
            raise BitcoinBackendError(
                "Bitcoin withdrawal broadcasting is disabled by configuration"
            )
        await self.verify_network()
        if not await self.validate_address(address):
            raise BitcoinBackendError("Bitcoin withdrawal address is invalid")
        txid = await self.call("sendtoaddress", address, amount_btc)
        if not isinstance(txid, str):
            raise BitcoinBackendError("Bitcoin Core did not return a transaction ID")
        return txid
