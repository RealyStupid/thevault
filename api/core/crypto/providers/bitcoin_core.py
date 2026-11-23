"""Bitcoin Core node and wallet RPC adapter for chain operations.

This module isolates JSON-RPC details from higher-level deposit and withdrawal
policy. The adapter validates responses and network selection but leaves
account ownership, ledger entries, and API error formatting to its callers.
"""

import asyncio
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import quote

import aiohttp

from core.config import Configs, get_config
from core.crypto.exceptions import BitcoinBackendError


class BitcoinCoreAdapter:
    """Implement chain operations through Bitcoin Core's JSON-RPC interface.

    The adapter handles RPC URLs, authentication, response validation, and
    configured-network checks. Signing remains inside the configured Bitcoin
    Core wallet; this class does not load or store private keys.
    """

    # Bitcoin Core reports "main" for its mainnet chain; the other configured
    # network names match Core's getblockchaininfo response.
    _CHAIN_NAMES = {
        "mainnet": "main",
        "testnet": "test",
        "signet": "signet",
        "regtest": "regtest",
    }

    def __init__(self, config: Configs | None = None):
        """Use injected settings or load the process-wide application config."""
        self.config = config or get_config()

    def _wallet_url(self, wallet: str | None = None) -> str:
        """Build the URL for a wallet-scoped RPC call.

        The wallet name is URL-escaped as one path component so special
        characters cannot change the endpoint path.
        """
        base_url = self.config.BITCOIN_RPC_URL.rstrip("/")
        wallet_name = quote(wallet or self.config.BITCOIN_RPC_WALLET, safe="")
        return f"{base_url}/wallet/{wallet_name}"

    async def _auth(self) -> aiohttp.BasicAuth:
        """Return HTTP Basic authentication using the configured credential source.

        A cookie file takes precedence over explicit credentials and is read
        off the event loop because file access can block. If no valid cookie
        or complete username/password pair is configured, fail explicitly.
        """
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
        """POST one JSON-RPC request and validate its transport/result envelope.

        The 30-second timeout bounds a single request. HTTP/transport failures,
        invalid JSON/response envelopes, and Bitcoin Core's JSON-RPC error
        object become ``BitcoinBackendError`` instances for the manager/API to
        handle. Successful method-specific result validation happens in the
        calling adapter method. Error messages identify the RPC method but do
        not include credentials.
        """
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
        """Invoke a wallet RPC method against the configured default wallet."""
        return await self.call_wallet(
            self.config.BITCOIN_RPC_WALLET,
            method,
            *params,
        )

    async def call_node(self, method: str, *params: object) -> object:
        """Invoke a node-level RPC method at the base URL, outside a wallet path."""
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
        """Invoke a wallet-level RPC method for the named loaded wallet."""
        return await self._call_url(
            self._wallet_url(wallet),
            method,
            params,
        )

    async def verify_network(self) -> None:
        """Require Bitcoin Core's reported chain to match application config.

        This check detects a common misconfiguration, such as pointing an
        application configured for mainnet at a regtest node. It does not
        establish that the node is fully synchronized or that its wallet is
        healthy.
        """
        info = await self.call_node("getblockchaininfo")
        if not isinstance(info, dict):
            raise BitcoinBackendError("Bitcoin Core returned invalid blockchain info")

        # verify the chain name
        expected = self._CHAIN_NAMES[self.config.BITCOIN_NETWORK]
        if info.get("chain") != expected:
            raise BitcoinBackendError(
                f"Bitcoin Core is on '{info.get('chain')}', "
                f"but BITCOIN_NETWORK is '{self.config.BITCOIN_NETWORK}'"
            )

        # verify sync
        if info.get("initialblockdownload") is True:
            raise BitcoinBackendError(
                "Bitcoin Core is still synchronizing..."
            )

        # Ensure latest block isn't stale/ancient
        if self._CHAIN_NAMES[self.config.BITCOIN_NETWORK] != "regtest":
            import time
            block_time = info.get("mediantime", info.get("time", 0))
            current_time = time.time()
            max_staleness_seconds = 4 * 3600 # 4 hour tolerance

            if (current_time - block_time) > max_staleness_seconds:
                raise BitcoinBackendError(
                    f"Bitcoin Core node tip is stale. Latest block time is "
                    f"{int((current_time - block_time) / 60)} minutes old."
                )

    async def new_deposit_address(self, label: str) -> str:
        """Ask the selected wallet for a fresh native-SegWit address.

        Network validation is performed first; the result must be a string
        before it is returned to the manager for persistence.
        """
        await self.verify_network()
        address = await self.call("getnewaddress", label, "bech32")
        if not isinstance(address, str):
            raise BitcoinBackendError("Bitcoin Core did not return a deposit address")
        return address

    async def validate_address(self, address: str) -> bool:
        """Check whether Bitcoin Core recognizes the address as valid.

        This verifies syntax and network compatibility as understood by the
        selected node; it does not prove that the address belongs to a
        particular person.
        """
        await self.verify_network()
        result = await self.call("validateaddress", address)
        return isinstance(result, dict) and result.get("isvalid") is True

    async def list_transactions(self) -> list[dict[str, object]]:
        """Read wallet transaction entries in bounded RPC pages.

        ``listtransactions`` returns newest records first and accepts an offset.
        The loop advances by the fixed page size until Core returns a short
        page; entries that are not JSON objects are excluded from the result.
        """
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
        """Return Core's trusted, pending, and immature wallet balances.

        Numeric JSON values are converted through their string representation
        into ``Decimal`` to avoid adding binary-float error to accounting
        comparisons. Negative, non-finite, boolean, or malformed values are
        rejected.
        """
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
        """Send BTC with the configured wallet when broadcasting is enabled.

        The adapter checks the feature flag, configured chain, and destination
        validity before calling ``sendtoaddress``. A returned string is the
        wallet's transaction ID; it does not mean the transaction is confirmed.
        """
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
