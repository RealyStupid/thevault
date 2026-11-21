#!/usr/bin/env python3
"""Interactive local Bitcoin Core and chain manager."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from collections import deque
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4


ROOT = Path(__file__).resolve().parent
BOTNAPI_ROOT = ROOT.parents[1]
CORE_ROOT = ROOT / "core"
CHAIN_ROOT = ROOT / "chain"
CHAIN_FILE = ROOT / "chains.json"
GPG_ROOT = ROOT / ".gpg"
GPG_HOME = GPG_ROOT / "home"
GPG_KEYS_ROOT = GPG_ROOT / "keys"
GPG_TEMP_ROOT = GPG_ROOT / "tmp"
DOWNLOAD_PAGE = "https://bitcoincore.org/en/download/"
DOWNLOAD_BASE = "https://bitcoincore.org/bin/bitcoin-core-{version}/"
RELEASE_SIGNER_KEY_URL = (
    "https://raw.githubusercontent.com/bitcoin-core/guix.sigs/main/"
    "builder-keys/fanquake.gpg"
)
RELEASE_SIGNER_FINGERPRINT = "E777299FC265DD04793070EB944D35F9AC3DB76A"
MAX_DOWNLOAD_BYTES = 300 * 1024 * 1024
MAX_SIGNER_KEY_BYTES = 1024 * 1024
NETWORKS = {
    "mainnet": "main",
    "main": "main",
    "testnet": "test",
    "test": "test",
    "signet": "signet",
    "regtest": "regtest",
}
DEFAULT_PORTS = {
    "main": (8332, 8333),
    "test": (18332, 18333),
    "signet": (38332, 38333),
    "regtest": (18443, 18444),
}


class ManagerError(RuntimeError):
    """Expected, actionable manager or Bitcoin Core error."""


def normalize_network(network: str) -> str:
    """Return Bitcoin Core's canonical chain name for an operator selection."""
    try:
        return NETWORKS[network.strip().lower()]
    except KeyError as exc:
        raise ManagerError(
            "Network must be mainnet, testnet, signet, or regtest"
        ) from exc


def validate_chain_name(name: str) -> str:
    """Reject names that could escape the managed chain directory."""
    candidate = name.strip()
    if (
        not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", candidate)
        or candidate in {".", ".."}
    ):
        raise ManagerError(
            "Use 1-64 letters, numbers, dots, underscores, or hyphens; "
            "the first character must be alphanumeric"
        )
    return candidate


def daily_transaction_totals(
    transactions: list[dict[str, Any]], *, today: date, days: int = 14
) -> dict[date, tuple[float, float]]:
    """Aggregate wallet receive/send history into UTC daily totals."""
    totals = {
        today - timedelta(days=offset): (0.0, 0.0)
        for offset in range(days - 1, -1, -1)
    }
    for transaction in transactions:
        category = transaction.get("category")
        timestamp = transaction.get("timereceived", transaction.get("time"))
        amount = transaction.get("amount")
        if (
            not isinstance(category, str)
            or category not in {"receive", "generate", "send"}
            or isinstance(timestamp, bool)
            or not isinstance(timestamp, (int, float))
            or isinstance(amount, bool)
            or not isinstance(amount, (int, float))
        ):
            continue
        try:
            day = datetime.fromtimestamp(timestamp, timezone.utc).date()
        except (OverflowError, OSError, ValueError):
            continue
        if day not in totals:
            continue
        incoming, outgoing = totals[day]
        if category == "send":
            fee = transaction.get("fee", 0)
            fee_amount = (
                abs(float(fee))
                if isinstance(fee, (int, float)) and not isinstance(fee, bool)
                else 0.0
            )
            totals[day] = (incoming, outgoing + abs(float(amount)) + fee_amount)
        else:
            totals[day] = (incoming + float(amount), outgoing)
    return totals


class BitcoinManager:
    """Manage a verified Bitcoin Core CLI and isolated local chain data dirs."""

    def __init__(self) -> None:
        self.core_bin: Path | None = None
        self.chains = self._load_chains()

    def _load_chains(self) -> dict[str, dict[str, str]]:
        self._require_botnapi_path(CHAIN_FILE)
        if not CHAIN_FILE.exists():
            return {}
        try:
            data = json.loads(CHAIN_FILE.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ManagerError(f"Cannot read chain registry {CHAIN_FILE}: {exc}") from exc
        if not isinstance(data, dict) or not isinstance(data.get("chains"), list):
            raise ManagerError(f"Chain registry {CHAIN_FILE} has an invalid format")
        chains: dict[str, dict[str, str]] = {}
        for entry in data["chains"]:
            if not isinstance(entry, dict):
                raise ManagerError(f"Chain registry {CHAIN_FILE} has an invalid entry")
            try:
                name = validate_chain_name(entry["name"])
                network = normalize_network(entry["network"])
                datadir = str(Path(entry["datadir"]).expanduser().resolve())
                if isinstance(entry.get("rpc_port"), bool) or isinstance(
                    entry.get("p2p_port"), bool
                ):
                    raise ValueError
                rpc_port = int(entry.get("rpc_port", DEFAULT_PORTS[network][0]))
                p2p_port = int(entry.get("p2p_port", DEFAULT_PORTS[network][1]))
            except (KeyError, TypeError, ManagerError) as exc:
                raise ManagerError(
                    f"Chain registry {CHAIN_FILE} has an invalid entry: {exc}"
                ) from exc
            except ValueError as exc:
                raise ManagerError(
                    f"Chain registry {CHAIN_FILE} has invalid port values"
                ) from exc
            if not 1 <= rpc_port <= 65535 or not 1 <= p2p_port <= 65535:
                raise ManagerError(f"Chain registry has invalid ports for {name!r}")
            if name in chains:
                raise ManagerError(f"Chain registry contains duplicate name {name!r}")
            chains[name] = {
                "name": name,
                "network": network,
                "datadir": datadir,
                "rpc_port": str(rpc_port),
                "p2p_port": str(p2p_port),
            }
        return chains

    def _save_chains(self) -> None:
        self._require_botnapi_path(ROOT)
        self._require_botnapi_path(CHAIN_FILE)
        ROOT.mkdir(parents=True, exist_ok=True)
        contents = json.dumps(
            {"version": 1, "chains": list(self.chains.values())},
            indent=2,
        )
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=ROOT,
            prefix=".chains-",
            suffix=".tmp",
            delete=False,
        ) as temporary:
            temporary.write(contents + "\n")
            temporary_path = Path(temporary.name)
        os.chmod(temporary_path, 0o600)
        temporary_path.replace(CHAIN_FILE)

    @staticmethod
    def _port_available(port: int) -> bool:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            try:
                listener.bind(("127.0.0.1", port))
            except OSError:
                return False
        return True

    def _next_ports(self, network: str) -> tuple[int, int]:
        rpc_base, p2p_base = DEFAULT_PORTS[network]
        used = {
            int(chain[key])
            for chain in self.chains.values()
            for key in ("rpc_port", "p2p_port")
            if key in chain
        }
        for offset in range(1000):
            rpc_port = rpc_base + offset
            p2p_port = p2p_base + offset
            if (
                rpc_port <= 65535
                and p2p_port <= 65535
                and rpc_port not in used
                and p2p_port not in used
                and self._port_available(rpc_port)
                and self._port_available(p2p_port)
            ):
                return rpc_port, p2p_port
        raise ManagerError(f"Could not find available local ports for {network}")

    def _core_candidates(self) -> list[Path]:
        self._require_botnapi_path(CORE_ROOT)
        if not CORE_ROOT.exists():
            return []
        candidates = [
            path / "bin"
            for path in sorted(
                CORE_ROOT.glob("bitcoin-*"),
                key=lambda item: tuple(
                    int(part) for part in re.findall(r"\d+", item.name)
                ),
                reverse=True,
            )
        ]
        return [self._require_botnapi_path(path) for path in candidates]

    @staticmethod
    def _validate_core(bin_dir: Path) -> bool:
        for name in ("bitcoind", "bitcoin-cli"):
            executable = bin_dir / name
            if not executable.is_file() or not os.access(executable, os.X_OK):
                return False
            try:
                result = subprocess.run(
                    [str(executable), "--version"],
                    capture_output=True,
                    text=True,
                    timeout=10,
                    check=False,
                )
            except (OSError, subprocess.TimeoutExpired):
                return False
            if result.returncode != 0 or "Bitcoin Core" not in (
                result.stdout + result.stderr
            ):
                return False
        return True

    def find_core(self) -> Path | None:
        """Find the first candidate with working bitcoind and bitcoin-cli."""
        for candidate in self._core_candidates():
            if self._validate_core(candidate):
                self.core_bin = candidate
                return candidate
        self.core_bin = None
        return None

    @staticmethod
    def _require_botnapi_path(path: Path) -> Path:
        resolved = path.expanduser().resolve()
        try:
            resolved.relative_to(BOTNAPI_ROOT.resolve())
        except ValueError as exc:
            raise ManagerError(
                f"Manager files must stay inside {BOTNAPI_ROOT}: {resolved}"
            ) from exc
        return resolved

    @staticmethod
    def _prepare_gpg_directories() -> None:
        for directory in (GPG_ROOT, GPG_HOME, GPG_KEYS_ROOT, GPG_TEMP_ROOT):
            BitcoinManager._require_botnapi_path(directory)
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            os.chmod(directory, 0o700)

    @staticmethod
    def _gpg_environment() -> dict[str, str]:
        environment = os.environ.copy()
        environment["HOME"] = str(GPG_HOME)
        environment["GNUPGHOME"] = str(GPG_HOME)
        environment["TMPDIR"] = str(GPG_TEMP_ROOT)
        environment.pop("GPG_AGENT_INFO", None)
        return environment

    @staticmethod
    def _download(
        url: str,
        destination: Path,
        *,
        allowed_host: str = "bitcoincore.org",
        max_bytes: int = MAX_DOWNLOAD_BYTES,
    ) -> None:
        destination = BitcoinManager._require_botnapi_path(destination)
        request = urllib.request.Request(
            url,
            headers={"User-Agent": "TheVault-BitcoinManager/1.0"},
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                final_url = urlsplit(response.geturl())
                if (
                    final_url.scheme != "https"
                    or final_url.hostname != allowed_host
                ):
                    raise ManagerError(
                        f"Download redirected outside {allowed_host} over HTTPS: {url}"
                    )
                size = response.headers.get("Content-Length")
                if size and int(size) > max_bytes:
                    raise ManagerError(f"Download is unexpectedly large: {url}")
                total = 0
                with destination.open("wb") as output:
                    while chunk := response.read(1024 * 1024):
                        total += len(chunk)
                        if total > max_bytes:
                            raise ManagerError(f"Download is unexpectedly large: {url}")
                        output.write(chunk)
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            raise ManagerError(f"Download failed for {url}: {exc}") from exc

    @staticmethod
    def _fingerprints(output: str) -> set[str]:
        fingerprints = set()
        for line in output.splitlines():
            fields = line.split(":")
            if len(fields) > 9 and fields[0] == "fpr":
                fingerprints.add(fields[9].upper())
        return fingerprints

    @staticmethod
    def _run_gpg(*arguments: str) -> subprocess.CompletedProcess[str]:
        gpg = shutil.which("gpg")
        if not gpg:
            raise ManagerError("GPG is required to verify Bitcoin Core releases")
        BitcoinManager._prepare_gpg_directories()
        try:
            return subprocess.run(
                [
                    gpg,
                    "--homedir",
                    str(GPG_HOME),
                    "--no-options",
                    "--batch",
                    *arguments,
                ],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
                env=BitcoinManager._gpg_environment(),
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ManagerError(f"Could not run local GPG: {exc}") from exc

    @staticmethod
    def _ensure_release_signer() -> None:
        BitcoinManager._prepare_gpg_directories()
        key_path = GPG_KEYS_ROOT / "fanquake.gpg"
        BitcoinManager._require_botnapi_path(key_path)
        if key_path.is_symlink():
            raise ManagerError(f"Refusing symlinked GPG signer key: {key_path}")
        if key_path.is_file():
            result = BitcoinManager._run_gpg(
                "--with-colons",
                "--show-keys",
                str(key_path),
            )
            if (
                result.returncode == 0
                and RELEASE_SIGNER_FINGERPRINT in BitcoinManager._fingerprints(
                    result.stdout
                )
            ):
                key_to_import = key_path
            else:
                key_to_import = None
        else:
            key_to_import = None

        if key_to_import is None:
            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=GPG_KEYS_ROOT,
                prefix="fanquake-",
                suffix=".gpg",
                delete=False,
            ) as temporary:
                downloaded_key = Path(temporary.name)
            try:
                BitcoinManager._download(
                    RELEASE_SIGNER_KEY_URL,
                    downloaded_key,
                    allowed_host="raw.githubusercontent.com",
                    max_bytes=MAX_SIGNER_KEY_BYTES,
                )
                result = BitcoinManager._run_gpg(
                    "--with-colons",
                    "--show-keys",
                    str(downloaded_key),
                )
                if (
                    result.returncode != 0
                    or RELEASE_SIGNER_FINGERPRINT
                    not in BitcoinManager._fingerprints(result.stdout)
                ):
                    raise ManagerError(
                        "Downloaded Bitcoin Core signer key did not match the "
                        "pinned official fingerprint; it was not imported."
                    )
                os.replace(downloaded_key, key_path)
                key_to_import = key_path
            finally:
                downloaded_key.unlink(missing_ok=True)

        import_result = BitcoinManager._run_gpg(
            "--import",
            str(key_to_import),
        )
        if import_result.returncode != 0:
            raise ManagerError(
                "Could not import the pinned Bitcoin Core release signer into "
                f"the local keyring: {import_result.stderr.strip()}"
            )
        keyring = BitcoinManager._run_gpg("--with-colons", "--list-keys")
        if (
            keyring.returncode != 0
            or RELEASE_SIGNER_FINGERPRINT
            not in BitcoinManager._fingerprints(keyring.stdout)
        ):
            raise ManagerError(
                "The local GPG keyring does not contain the pinned Bitcoin Core "
                "release signer."
            )

    @staticmethod
    def _has_trusted_valid_signature(status_output: str) -> bool:
        for line in status_output.splitlines():
            fields = line.split()
            if (
                len(fields) >= 3
                and fields[0] == "[GNUPG:]"
                and fields[1] == "VALIDSIG"
                and RELEASE_SIGNER_FINGERPRINT in {
                    fingerprint.upper() for fingerprint in fields[2:]
                }
            ):
                return True
        return False

    @staticmethod
    def _verify_signature(signature: Path, checksums: Path) -> None:
        signature = BitcoinManager._require_botnapi_path(signature)
        checksums = BitcoinManager._require_botnapi_path(checksums)
        BitcoinManager._ensure_release_signer()
        result = BitcoinManager._run_gpg(
            "--status-fd=1",
            "--verify",
            str(signature),
            str(checksums),
        )
        if not BitcoinManager._has_trusted_valid_signature(result.stdout):
            raise ManagerError(
                "Bitcoin Core's checksum signature did not validate with the "
                "pinned signer. No files were installed."
            )

    def install_core(self) -> Path:
        """Install the official Linux release and verify it with local GPG state."""
        if platform.system() != "Linux":
            raise ManagerError("The automatic installer currently supports Linux only")
        architecture = {
            "x86_64": "x86_64-linux-gnu",
            "aarch64": "aarch64-linux-gnu",
        }.get(platform.machine().lower())
        if architecture is None:
            raise ManagerError(
                f"Automatic installation does not support {platform.machine()}"
            )

        self._require_botnapi_path(CORE_ROOT)
        CORE_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="bitcoin-core-", dir=CORE_ROOT) as temp:
            temporary = Path(temp)
            page = temporary / "download.html"
            self._download(DOWNLOAD_PAGE, page)
            html = page.read_text(encoding="utf-8")
            versions = re.findall(
                r"/bin/bitcoin-core-(\d+\.\d+(?:\.\d+)?)/",
                html,
            )
            if not versions:
                raise ManagerError("Could not identify the latest Bitcoin Core release")
            version = versions[0]
            filename = f"bitcoin-{version}-{architecture}.tar.gz"
            base_url = DOWNLOAD_BASE.format(version=version)
            archive = temporary / filename
            checksums = temporary / "SHA256SUMS"
            signature = temporary / "SHA256SUMS.asc"
            self._download(base_url + filename, archive)
            self._download(base_url + "SHA256SUMS", checksums)
            self._download(base_url + "SHA256SUMS.asc", signature)
            self._verify_signature(signature, checksums)

            expected_digest: str | None = None
            for line in checksums.read_text(encoding="utf-8").splitlines():
                fields = line.split()
                if len(fields) >= 2 and fields[-1].lstrip("*") == filename:
                    expected_digest = fields[0]
                    break
            if expected_digest is None:
                raise ManagerError(f"Release checksums do not list {filename}")
            hasher = hashlib.sha256()
            with archive.open("rb") as source:
                for chunk in iter(lambda: source.read(1024 * 1024), b""):
                    hasher.update(chunk)
            digest = hasher.hexdigest()
            if digest.lower() != expected_digest.lower():
                raise ManagerError("Bitcoin Core archive SHA256 verification failed")

            stage = temporary / "staged"
            binary_dir = stage / "bin"
            binary_dir.mkdir(parents=True)
            try:
                import tarfile

                with tarfile.open(archive, "r:gz") as bundle:
                    for executable_name in ("bitcoind", "bitcoin-cli"):
                        member_name = f"bitcoin-{version}/bin/{executable_name}"
                        try:
                            member = bundle.getmember(member_name)
                        except KeyError as exc:
                            raise ManagerError(
                                f"Bitcoin Core archive is missing {member_name}"
                            ) from exc
                        if not member.isfile():
                            raise ManagerError(
                                f"Bitcoin Core archive contains an invalid {member_name}"
                            )
                        source = bundle.extractfile(member)
                        if source is None:
                            raise ManagerError(
                                f"Could not read {member_name} from release archive"
                            )
                        output = binary_dir / executable_name
                        with source, output.open("wb") as destination:
                            shutil.copyfileobj(source, destination)
                        output.chmod(0o755)
            except (OSError, tarfile.TarError) as exc:
                raise ManagerError(f"Could not unpack Bitcoin Core: {exc}") from exc

            if not self._validate_core(binary_dir):
                raise ManagerError("Downloaded Bitcoin Core binaries failed validation")
            target = CORE_ROOT / f"bitcoin-{version}"
            if target.is_symlink():
                raise ManagerError(f"Refusing to replace symlinked install: {target}")
            backup: Path | None = None
            if target.exists():
                if not target.is_dir() or target.resolve().parent != CORE_ROOT.resolve():
                    raise ManagerError(f"Refusing to replace unexpected path: {target}")
                backup = CORE_ROOT / f".{target.name}.backup"
                if backup.exists():
                    raise ManagerError(
                        f"Refusing to overwrite previous installation backup: {backup}"
                    )
                os.replace(target, backup)
            try:
                os.replace(stage, target)
            except OSError as exc:
                if backup is not None:
                    try:
                        os.replace(backup, target)
                    except OSError as restore_error:
                        raise ManagerError(
                            f"Installation failed ({exc}); the previous installation "
                            f"could not be restored from {backup}: {restore_error}"
                        ) from restore_error
                raise ManagerError(f"Could not install Bitcoin Core: {exc}") from exc
            self.core_bin = target / "bin"
            if backup is not None:
                try:
                    shutil.rmtree(backup)
                except OSError as exc:
                    raise ManagerError(
                        f"Bitcoin Core was installed, but the prior managed copy "
                        f"could not be removed from {backup}: {exc}"
                    ) from exc
            return self.core_bin

    def create_chain(
        self,
        name: str,
        network: str,
        datadir: Path | None = None,
    ) -> dict[str, str]:
        name = validate_chain_name(name)
        network = normalize_network(network)
        if name in self.chains:
            raise ManagerError(f"A chain named {name!r} already exists")
        if datadir is None:
            destination = self._require_botnapi_path(CHAIN_ROOT / name)
        else:
            destination = datadir.expanduser().resolve()
        if destination == Path(destination.anchor) or destination == Path.home():
            raise ManagerError("The chain data directory cannot be a system or home root")
        if destination.exists():
            if not destination.is_dir() or any(destination.iterdir()):
                raise ManagerError(
                    f"Chain data directory must be new or empty: {destination}"
                )
        else:
            destination.mkdir(parents=True)
        rpc_port, p2p_port = self._next_ports(network)
        config = destination / "bitcoin.conf"
        if config.exists():
            raise ManagerError(f"Refusing to overwrite existing config: {config}")
        config_lines = [
            "server=1",
            "rpcallowip=127.0.0.1",
            f"[{network}]",
            "bind=127.0.0.1",
            "rpcbind=127.0.0.1",
            f"rpcport={rpc_port}",
            f"port={p2p_port}",
        ]
        if network == "regtest":
            config_lines.append("fallbackfee=0.0002")
        config.write_text("\n".join(config_lines) + "\n", encoding="utf-8")
        chain = {
            "name": name,
            "network": network,
            "datadir": str(destination),
            "rpc_port": str(rpc_port),
            "p2p_port": str(p2p_port),
        }
        self.chains[name] = chain
        try:
            self._save_chains()
        except OSError as exc:
            del self.chains[name]
            raise ManagerError(f"Could not save chain registry: {exc}") from exc
        return chain

    @staticmethod
    def _local_port_is_active(port: int) -> bool:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.25):
                return True
        except OSError:
            return False

    @staticmethod
    def _network_directories(chain: dict[str, str], datadir: Path) -> list[Path]:
        network_directories = {
            "main": [datadir],
            "test": [datadir / "testnet4", datadir / "testnet3", datadir / "test"],
            "signet": [datadir / "signet"],
            "regtest": [datadir / "regtest"],
        }[chain["network"]]
        return list(dict.fromkeys([datadir, *network_directories]))

    def _ensure_chain_is_stopped(
        self, chain: dict[str, str], datadir: Path
    ) -> None:
        for port_key, service in (("rpc_port", "RPC"), ("p2p_port", "peer")):
            port = int(chain[port_key])
            if self._local_port_is_active(port):
                raise ManagerError(
                    f"Chain {chain['name']!r} appears to be running "
                    f"(its {service} port {port} is active). "
                    "Stop it before deleting the chain."
                )
        for directory in self._network_directories(chain, datadir):
            pid_file = directory / "bitcoind.pid"
            if not pid_file.is_file():
                continue
            try:
                pid = int(pid_file.read_text(encoding="ascii").strip())
            except (OSError, ValueError) as exc:
                raise ManagerError(
                    f"Cannot verify node state from {pid_file}; refusing to delete"
                ) from exc
            if pid <= 0:
                raise ManagerError(
                    f"Invalid node PID in {pid_file}; refusing to delete"
                )
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                continue
            except PermissionError as exc:
                raise ManagerError(
                    f"Cannot verify whether PID {pid} is running; refusing to delete"
                ) from exc
            except OSError as exc:
                raise ManagerError(
                    f"Cannot verify whether PID {pid} is running; refusing to delete"
                ) from exc
            raise ManagerError(
                f"Chain {chain['name']!r} has a live Bitcoin Core process (PID {pid}). "
                "Stop it before deleting the chain."
            )

    def delete_chain(self, name: str) -> None:
        """Remove one stopped chain, its registry entry, and its complete data dir."""
        name = validate_chain_name(name)
        chain = self.chains.get(name)
        if chain is None:
            raise ManagerError(f"No chain named {name!r} is registered")

        stored_path = Path(chain["datadir"]).expanduser()
        if stored_path.is_symlink():
            raise ManagerError(
                f"Refusing to delete symlinked chain data directory: {stored_path}"
            )
        datadir = stored_path.resolve()
        if datadir != stored_path:
            raise ManagerError(
                f"Chain data path changed unexpectedly; refusing to delete {datadir}"
            )
        if datadir in {Path(datadir.anchor), Path.home(), BOTNAPI_ROOT, ROOT}:
            raise ManagerError(f"Refusing to delete protected directory: {datadir}")
        if ROOT.is_relative_to(datadir):
            raise ManagerError(
                f"Chain data directory contains the manager itself: {datadir}"
            )
        if datadir.is_mount():
            raise ManagerError(f"Refusing to delete a mounted filesystem: {datadir}")
        if datadir.exists() and not datadir.is_dir():
            raise ManagerError(f"Chain data path is not a directory: {datadir}")

        for reserved in (CORE_ROOT, GPG_ROOT):
            if datadir == reserved or datadir.is_relative_to(reserved) or reserved.is_relative_to(
                datadir
            ):
                raise ManagerError(
                    f"Chain data directory overlaps manager state: {datadir}"
                )
        if datadir == CHAIN_ROOT or CHAIN_ROOT.is_relative_to(datadir):
            raise ManagerError(
                f"Chain data directory overlaps the chain registry's data root: {datadir}"
            )
        for other_name, other in self.chains.items():
            if other_name == name:
                continue
            other_path = Path(other["datadir"]).resolve()
            if (
                other_path == datadir
                or other_path.is_relative_to(datadir)
                or datadir.is_relative_to(other_path)
            ):
                raise ManagerError(
                    f"Chain data directory overlaps registered chain "
                    f"{other_name!r}; refusing to delete"
                )

        self._ensure_chain_is_stopped(chain, datadir)
        confirmation = input(
            f"This permanently deletes {datadir}, including blockchain data, "
            f"wallets, logs, and its bitcoin.conf. Type DELETE {name} to continue: "
        ).strip()
        if confirmation != f"DELETE {name}":
            raise ManagerError("Chain deletion cancelled")

        quarantine: Path | None = None
        if datadir.exists():
            quarantine = datadir.with_name(
                f".{datadir.name}.deleting-{uuid4().hex}"
            )
            if quarantine.exists():
                raise ManagerError(
                    f"Refusing to overwrite chain deletion staging path: {quarantine}"
                )
            try:
                os.replace(datadir, quarantine)
            except OSError as exc:
                raise ManagerError(
                    f"Could not stage chain data for deletion: {exc}"
                ) from exc

        del self.chains[name]
        try:
            self._save_chains()
        except (ManagerError, OSError) as exc:
            self.chains[name] = chain
            if quarantine is not None:
                try:
                    os.replace(quarantine, datadir)
                except OSError as restore_error:
                    raise ManagerError(
                        f"Could not save the chain registry ({exc}); chain data "
                        f"could not be restored from {quarantine}: {restore_error}"
                    ) from restore_error
            raise ManagerError(f"Could not update chain registry: {exc}") from exc

        if quarantine is not None:
            try:
                shutil.rmtree(quarantine)
            except OSError as exc:
                raise ManagerError(
                    f"Chain was unregistered, but data cleanup failed; remaining "
                    f"data is at {quarantine}: {exc}"
                ) from exc
        print(f"Deleted chain {name!r} and its data directory.")

    def cli(
        self,
        chain: dict[str, str],
        method: str,
        *arguments: str,
        wallet: str | None = None,
        timeout: int = 30,
    ) -> Any:
        if self.core_bin is None and self.find_core() is None:
            raise ManagerError("Bitcoin Core is not installed or its binaries are invalid")
        assert self.core_bin is not None
        command = [
            str(self.core_bin / "bitcoin-cli"),
            f"-datadir={chain['datadir']}",
            f"-chain={chain['network']}",
            f"-rpcport={chain['rpc_port']}",
        ]
        if wallet:
            command.append(f"-rpcwallet={wallet}")
        command.extend((method, *arguments))
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ManagerError(f"Bitcoin Core RPC '{method}' failed: {exc}") from exc
        if result.returncode != 0:
            message = result.stderr.strip() or result.stdout.strip()
            raise ManagerError(f"Bitcoin Core RPC '{method}' failed: {message}")
        output = result.stdout.strip()
        if not output:
            return None
        try:
            return json.loads(output)
        except json.JSONDecodeError:
            return output

    def start_node(self, chain: dict[str, str]) -> str:
        if chain["network"] == "main":
            if input("This starts a mainnet node. Type MAINNET to continue: ").strip() != "MAINNET":
                raise ManagerError("Mainnet start cancelled")
        if self.core_bin is None and self.find_core() is None:
            raise ManagerError("Bitcoin Core is not installed or its binaries are invalid")
        assert self.core_bin is not None
        command = [
            str(self.core_bin / "bitcoind"),
            f"-datadir={chain['datadir']}",
            f"-chain={chain['network']}",
            f"-rpcport={chain['rpc_port']}",
            "-daemon",
        ]
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ManagerError(f"Could not start bitcoind: {exc}") from exc
        if result.returncode != 0:
            raise ManagerError(
                result.stderr.strip() or result.stdout.strip() or "bitcoind failed to start"
            )
        return result.stdout.strip() or "Bitcoin Core start requested."

    @staticmethod
    def _wallet_name(name: str) -> str:
        candidate = name.strip()
        if (
            not candidate
            or candidate in {".", ".."}
            or "/" in candidate
            or "\\" in candidate
        ):
            raise ManagerError("Wallet name must be non-empty and cannot contain a path")
        return candidate

    def _wallet_path(self, chain: dict[str, str], name: str) -> Path:
        datadir = Path(chain["datadir"]).resolve()
        listing = self.cli(chain, "listwalletdir")
        wallet_entries = listing.get("wallets") if isinstance(listing, dict) else None
        if not isinstance(wallet_entries, list):
            raise ManagerError("Bitcoin Core returned an invalid wallet directory listing")
        entry = next(
            (
                item
                for item in wallet_entries
                if isinstance(item, dict) and item.get("name") == name
            ),
            None,
        )
        if entry is None or not isinstance(entry.get("path"), str):
            raise ManagerError(f"Wallet {name!r} is not present in this chain")
        reported = Path(entry["path"]).expanduser()
        network_dirs = {
            "main": [datadir],
            "test": [datadir / "testnet4", datadir / "testnet3", datadir / "test"],
            "signet": [datadir / "signet"],
            "regtest": [datadir / "regtest"],
        }[chain["network"]]
        wallet_roots = [directory / "wallets" for directory in network_dirs]
        candidates = [reported] if reported.is_absolute() else [datadir / reported]
        if not reported.is_absolute():
            candidates.extend(root / reported for root in wallet_roots)
        safe_roots = []
        for root in wallet_roots:
            resolved_root = root.resolve()
            try:
                resolved_root.relative_to(datadir)
            except ValueError:
                continue
            safe_roots.append(resolved_root)
        existing: dict[Path, Path] = {}
        for candidate in candidates:
            resolved = candidate.resolve()
            if not any(
                resolved != root and resolved.is_relative_to(root)
                for root in safe_roots
            ):
                continue
            if resolved.exists():
                existing[resolved] = candidate.absolute()
        if len(existing) != 1:
            raise ManagerError(
                f"Cannot safely identify the on-disk location of wallet {name!r}; "
                "no wallet files were deleted"
            )
        return next(iter(existing.values()))

    def delete_wallet(self, chain: dict[str, str], name: str) -> None:
        name = self._wallet_name(name)
        loaded = self.cli(chain, "listwallets")
        if not isinstance(loaded, list):
            raise ManagerError("Bitcoin Core returned an invalid loaded-wallet list")
        if name in loaded:
            self.cli(chain, "unloadwallet", name)
        wallet_path = self._wallet_path(chain, name)
        if wallet_path.is_symlink():
            raise ManagerError(f"Refusing to delete symlinked wallet data: {wallet_path}")
        current = wallet_path
        while current != Path(chain["datadir"]).resolve():
            if current.is_symlink():
                raise ManagerError(
                    f"Refusing to delete wallet data through symlink: {current}"
                )
            parent = current.parent
            if parent == current:
                raise ManagerError("Wallet data path is outside the chain directory")
            current = parent
        confirmation = input(
            f"Type the exact wallet name {name!r} to permanently delete its local data: "
        ).strip()
        if confirmation != name:
            raise ManagerError("Wallet deletion cancelled")
        if wallet_path.is_dir():
            shutil.rmtree(wallet_path)
        else:
            wallet_path.unlink()
        print(f"Deleted wallet data at {wallet_path}")


def _print_result(result: Any) -> None:
    if isinstance(result, (dict, list)):
        print(json.dumps(result, indent=2, sort_keys=True))
    elif result is not None:
        print(result)


def _print_graph(transactions: list[dict[str, Any]]) -> None:
    today = datetime.now(timezone.utc).date()
    totals = daily_transaction_totals(transactions, today=today)
    peak = max((max(values) for values in totals.values()), default=0.0)
    scale = peak / 28 if peak > 0 else 1.0
    print("\n14-day wallet activity (BTC, UTC)")
    for day, (incoming, outgoing) in totals.items():
        receive_bar = "+" * min(28, int(incoming / scale)) if incoming > 0 else ""
        send_bar = "-" * min(28, int(outgoing / scale)) if outgoing > 0 else ""
        print(
            f"{day.isoformat()}  in {incoming:10.8f} {receive_bar:<28}  "
            f"out {outgoing:10.8f} {send_bar}"
        )


def _monitor(manager: BitcoinManager, chain: dict[str, str], wallet: str) -> None:
    wallet = manager._wallet_name(wallet)
    print("\nNode state:")
    _print_result(manager.cli(chain, "getblockchaininfo"))
    print("\nWallet balances:")
    _print_result(manager.cli(chain, "getbalances", wallet=wallet))
    entries = manager.cli(chain, "listtransactions", "*", "200", "0", "true", wallet=wallet)
    if not isinstance(entries, list):
        raise ManagerError("Bitcoin Core returned invalid wallet transactions")
    print("\nRecent on-chain wallet transactions:")
    for entry in entries[:12]:
        if not isinstance(entry, dict):
            continue
        category = entry.get("category", "unknown")
        label = (
            {
                "receive": "deposit",
                "send": "withdrawal",
                "generate": "mining",
            }.get(category, category)
            if isinstance(category, str)
            else str(category)
        )
        amount = entry.get("amount", "?")
        confirmations = entry.get("confirmations", "?")
        txid = entry.get("txid", "unknown")
        print(
            f"{str(label):>9} {str(amount):>14} BTC "
            f"{str(confirmations):>5} confirmations  {str(txid)[:24]}"
        )
    _print_graph(entries)
    print(
        "\nThis view covers on-chain activity recorded by this Bitcoin Core wallet. "
        "Application-only internal ledger transfers are not visible through Core RPC."
    )


def _show_logs(chain: dict[str, str]) -> None:
    datadir = Path(chain["datadir"])
    network_dirs = {
        "main": [datadir],
        "test": [datadir / "testnet4", datadir / "testnet3", datadir / "test"],
        "signet": [datadir / "signet"],
        "regtest": [datadir / "regtest"],
    }[chain["network"]]
    log = next(
        (
            directory / "debug.log"
            for directory in network_dirs
            if (directory / "debug.log").is_file()
        ),
        None,
    )
    if log is None:
        raise ManagerError("Bitcoin Core debug.log does not exist yet for this chain")
    try:
        with log.open(encoding="utf-8", errors="replace") as source:
            lines = list(deque(source, maxlen=50))
    except OSError as exc:
        raise ManagerError(f"Could not read {log}: {exc}") from exc
    print(f"Last 50 lines of {log}:")
    print("".join(lines).rstrip() or "(log is empty)")


def _choose_wallet(manager: BitcoinManager) -> str:
    name = input("Wallet name: ")
    return manager._wallet_name(name)


def _wallet_menu(manager: BitcoinManager, chain: dict[str, str]) -> None:
    while True:
        print(
            "\nWallets: 1 list  2 create  3 load  4 unload  5 delete  "
            "6 new address  7 balance  8 mine regtest blocks  0 back"
        )
        choice = input("Choice: ").strip()
        try:
            if choice == "1":
                _print_result(manager.cli(chain, "listwalletdir"))
                print("Loaded wallets:")
                _print_result(manager.cli(chain, "listwallets"))
            elif choice == "2":
                name = _choose_wallet(manager)
                _print_result(manager.cli(chain, "createwallet", name))
            elif choice == "3":
                name = _choose_wallet(manager)
                _print_result(manager.cli(chain, "loadwallet", name))
            elif choice == "4":
                name = _choose_wallet(manager)
                _print_result(manager.cli(chain, "unloadwallet", name))
            elif choice == "5":
                name = _choose_wallet(manager)
                manager.delete_wallet(chain, name)
            elif choice == "6":
                name = _choose_wallet(manager)
                _print_result(manager.cli(chain, "getnewaddress", wallet=name))
            elif choice == "7":
                name = _choose_wallet(manager)
                _print_result(manager.cli(chain, "getbalances", wallet=name))
            elif choice == "8":
                if chain["network"] != "regtest":
                    raise ManagerError("Mining is available only on regtest")
                name = _choose_wallet(manager)
                blocks = input("Number of blocks to mine (1-10000): ").strip()
                try:
                    count = int(blocks)
                except ValueError as exc:
                    raise ManagerError("Block count must be an integer") from exc
                if not 1 <= count <= 10000:
                    raise ManagerError("Block count must be between 1 and 10000")
                address = manager.cli(chain, "getnewaddress", wallet=name)
                if not isinstance(address, str):
                    raise ManagerError("Bitcoin Core did not return a mining address")
                _print_result(
                    manager.cli(chain, "generatetoaddress", str(count), address, timeout=120)
                )
            elif choice == "0":
                return
            else:
                print("Choose one of the listed options.")
        except ManagerError as exc:
            print(f"Error: {exc}")


def _create_chain(manager: BitcoinManager) -> dict[str, str] | None:
    name = input("New chain name: ")
    network = input("Network (regtest/testnet/mainnet/signet): ")
    custom = input("Custom data directory? [y/N]: ").strip().lower()
    directory = (
        Path(input("Data directory: ").strip()).expanduser()
        if custom == "y"
        else None
    )
    if network.strip().lower() in {"mainnet", "main"}:
        if input("Mainnet stores real blockchain data. Type MAINNET to continue: ").strip() != "MAINNET":
            print("Chain creation cancelled.")
            return None
    chain = manager.create_chain(name, network, directory)
    print(
        f"Created {chain['network']} chain {chain['name']!r} at "
        f"{chain['datadir']} (RPC port {chain['rpc_port']})"
    )
    return chain


def _select_chain(manager: BitcoinManager) -> dict[str, str] | None:
    chains = list(manager.chains.values())
    if chains:
        print("\nConfigured chains:")
        for index, chain in enumerate(chains, start=1):
            print(
                f"{index}) {chain['name']} ({chain['network']}, "
                f"RPC {chain['rpc_port']}) — {chain['datadir']}"
            )
    print("C) Create chain")
    selection = input("Select chain: ").strip()
    if selection.lower() == "c":
        return _create_chain(manager)
    try:
        index = int(selection) - 1
        return chains[index]
    except (ValueError, IndexError):
        print("Invalid chain selection.")
        return None


def _delete_chain(manager: BitcoinManager) -> str | None:
    if not manager.chains:
        print("No configured chains to delete.")
        return None
    print("\nConfigured chains:")
    for chain in manager.chains.values():
        print(
            f"- {chain['name']} ({chain['network']}, RPC {chain['rpc_port']}) "
            f"at {chain['datadir']}"
        )
    name = input("Chain name to delete: ").strip()
    manager.delete_chain(name)
    return name


def run() -> int:
    try:
        manager = BitcoinManager()
    except (ManagerError, OSError) as exc:
        print(f"Could not initialize Bitcoin manager: {exc}", file=sys.stderr)
        return 1
    try:
        binary_dir = manager.find_core()
    except (ManagerError, OSError) as exc:
        print(f"Could not inspect local Bitcoin Core installation: {exc}", file=sys.stderr)
        return 1
    if binary_dir is None:
        print("Bitcoin Core binaries were not found or failed validation.")
        answer = input("Install the latest verified Bitcoin Core release now? [y/N]: ")
        if answer.strip().lower() != "y":
            print("Install Bitcoin Core and run this manager again.")
            return 1
        try:
            binary_dir = manager.install_core()
        except (ManagerError, OSError) as exc:
            print(f"Installation failed: {exc}", file=sys.stderr)
            return 1
    print(f"Using Bitcoin Core binaries: {binary_dir}")
    selected: dict[str, str] | None = None
    while True:
        selected_label = (
            f"{selected['name']} ({selected['network']})"
            if selected
            else "none"
        )
        print(
            f"\nBitcoin Core Manager — selected chain: {selected_label}\n"
            "1) Select or create chain\n"
            "2) Start node\n"
            "3) Stop node\n"
            "4) Blockchain info\n"
            "5) Wallet management\n"
            "6) Monitor wallet\n"
            "7) View chain logs\n"
            "8) Find or reinstall Bitcoin Core\n"
            "9) Delete chain and all its data\n"
            "0) Exit"
        )
        choice = input("Choice: ").strip()
        try:
            if choice == "1":
                selected = _select_chain(manager)
            elif choice == "8":
                if input("Install a verified Core release into the manager directory? [y/N]: ").strip().lower() == "y":
                    binary_dir = manager.install_core()
                    print(f"Installed Bitcoin Core at {binary_dir}")
            elif choice == "9":
                deleted = _delete_chain(manager)
                if deleted is not None:
                    if selected is not None and selected["name"] == deleted:
                        selected = None
            elif choice == "0":
                return 0
            elif selected is None:
                print("Select or create a chain first.")
            elif choice == "2":
                print(manager.start_node(selected))
            elif choice == "3":
                _print_result(manager.cli(selected, "stop"))
            elif choice == "4":
                _print_result(manager.cli(selected, "getblockchaininfo"))
            elif choice == "5":
                _wallet_menu(manager, selected)
            elif choice == "6":
                wallet = _choose_wallet(manager)
                _monitor(manager, selected, wallet)
            elif choice == "7":
                _show_logs(selected)
            else:
                print("Choose one of the listed options.")
        except (ManagerError, OSError) as exc:
            print(f"Error: {exc}")


if __name__ == "__main__":
    raise SystemExit(run())
