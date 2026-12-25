"""Ligação só-de-leitura ao CorridorVault (v2) na Base Sepolia.

Isola toda a lógica de web3.py, ABIs e conversão de unidades,
para que app.py só peça "dá-me a cotação" ou "dá-me o estado do cofre"
sem saber nada sobre Solidity, decimais ou erros de RPC.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import requests
from dotenv import load_dotenv
from eth_abi import decode as abi_decode
from web3 import Web3
from web3.exceptions import BadFunctionCallOutput, ContractLogicError, Web3RPCError

load_dotenv()

_ABI_DIR = Path(__file__).resolve().parent.parent / "abi"

# Endereços e RPC têm valores por omissão: são contratos públicos e
# verificados numa testnet, não há nada secreto a proteger aqui. O .env
# só serve para poderes apontar para outro RPC ou outro deploy sem tocar no código.
RPC_URL = os.getenv("RPC_URL", "https://sepolia.base.org")
VAULT_ADDRESS = os.getenv("VAULT_ADDRESS", "0x0735121B823E252FFC395093591f06182BF1Ca4c")
EURC_ADDRESS = os.getenv("EURC_ADDRESS", "0x808456652fdb597867f38412077A9182bf77359F")

BASESCAN_ADDRESS_URL = "https://sepolia.basescan.org/address/"

ORACLE_RATE_DECIMALS = 8
EURC_DECIMALS = 6

# Muito acima de qualquer uso real, e longe de causar overflow no contrato.
MAX_LOCAL_UNITS = 10**18


# ---------- Moedas ----------


@dataclass(frozen=True)
class Currency:
    code: str
    name: str
    symbol: str
    decimals: int
    fixed_rate: bool
    default_amount: str

    @property
    def label(self) -> str:
        return f"{self.name} ({self.code})"

    @property
    def key(self) -> bytes:
        """O código como bytes32, tal como o contrato o guarda."""
        return self.code.encode("ascii").ljust(32, b"\0")

    @property
    def default_markup_pct(self) -> str:
        """Margem cambial assumida num envio tradicional (0 quando o câmbio é fixo)."""
        return "0" if self.fixed_rate else "5"


CURRENCIES: dict[str, Currency] = {
    c.code: c
    for c in (
        Currency("AOA", "Kwanza", "kz", 2, False, "15.000"),
        Currency("UAH", "Hryvnia", "₴", 2, False, "500"),
        Currency("CVE", "Escudo cabo-verdiano", "CVE", 2, True, "1.000"),
        Currency("XOF", "Franco CFA", "CFA", 0, True, "10.000"),
    )
}


# ---------- Erros próprios ----------


class StaleRateError(Exception):
    """A taxa do oráculo expirou (custom error StaleRate)."""

    def __init__(self, last_update: int, max_age: int):
        self.last_update = last_update
        self.max_age = max_age
        super().__init__("A taxa do oráculo está desatualizada.")


class CorridorDisabledError(Exception):
    """O corredor não existe ou está desligado (custom error CorridorDisabled)."""


class RpcConnectionError(Exception):
    """Não foi possível ligar ao nó RPC."""


class UnexpectedContractError(Exception):
    """O contrato não respondeu como um CorridorVault (ex.: VAULT_ADDRESS da v1)."""


class InvalidAmountError(Exception):
    """O montante introduzido pelo utilizador não é válido."""


# ---------- Conversão de unidades (puras, sem rede) ----------


def local_to_decimal(units: int, currency: Currency) -> Decimal:
    """Unidades mínimas da moeda (cêntimos, ou francos inteiros em XOF) para a moeda."""
    return Decimal(units) / Decimal(10**currency.decimals)


def micro_to_eur(micro: int) -> Decimal:
    """Unidades de EURC (6 casas decimais) para euros."""
    return Decimal(micro) / Decimal(10**EURC_DECIMALS)


def raw_rate_to_decimal(raw: int) -> Decimal:
    """Taxa crua do oráculo (8 casas decimais) para moeda local por euro."""
    return Decimal(raw) / Decimal(10**ORACLE_RATE_DECIMALS)


def _format_pt(value: Decimal, decimals: int = 2, thousands: bool = True) -> str:
    """Formata um Decimal à portuguesa: '.' nos milhares, ',' nos decimais."""
    spec = f",.{decimals}f" if thousands else f".{decimals}f"
    formatted = format(value, spec)
    integer_part, _, decimal_part = formatted.partition(".")
    if thousands:
        integer_part = integer_part.replace(",", ".")
    return f"{integer_part},{decimal_part}" if decimal_part else integer_part


def format_local(units: int, currency: Currency) -> str:
    return f"{_format_pt(local_to_decimal(units, currency), currency.decimals)} {currency.symbol}"


def format_eur(micro: int) -> str:
    return f"{_format_pt(micro_to_eur(micro))} €"


def format_rate(raw: int) -> str:
    """Sem separador de milhares e com 2 ou 3 casas: '1065,50', '110,265'."""
    formatted = _format_pt(raw_rate_to_decimal(raw), decimals=3, thousands=False)
    return formatted[:-1] if formatted.endswith("0") else formatted


# '50.000' e '1.234.567,89': grupos de 3 algarismos separados por pontos.
_GROUPED_NUMBER = re.compile(r"([1-9][0-9]{0,2}(?:\.[0-9]{3})+)(?:,([0-9]+))?")
# '50000', '50,5' e '1234.56'
_PLAIN_NUMBER = re.compile(r"([0-9]+)(?:[.,]([0-9]+))?")


def parse_amount(text: str, currency: Currency) -> int:
    """Converte o texto escrito pelo utilizador em unidades mínimas da moeda (int).

    Pontos seguidos de grupos de 3 algarismos são milhares: '50.000' é 50 mil.
    Recusa mais casas decimais do que a moeda tem, em vez de arredondar.
    """
    cleaned = "".join(text.split())
    if not cleaned:
        raise InvalidAmountError("Indica um montante.")
    match = _GROUPED_NUMBER.fullmatch(cleaned) or _PLAIN_NUMBER.fullmatch(cleaned)
    if match is None:
        raise InvalidAmountError("Esse montante não é um número válido.")

    integer_part = match[1].replace(".", "")
    decimal_part = match[2] or ""
    if len(decimal_part) > currency.decimals:
        if currency.decimals == 0:
            raise InvalidAmountError(
                f"O {currency.name} não tem cêntimos: escreve um valor inteiro, sem casas decimais."
            )
        raise InvalidAmountError(f"Usa no máximo {currency.decimals} casas decimais.")

    digits = (integer_part + decimal_part.ljust(currency.decimals, "0")).lstrip("0")
    if not digits:
        raise InvalidAmountError("O montante tem de ser superior a zero.")
    if len(digits) > len(str(MAX_LOCAL_UNITS)) or int(digits) > MAX_LOCAL_UNITS:
        raise InvalidAmountError("Esse montante é demasiado grande.")
    return int(digits)


def humanize_seconds_ago(seconds: int) -> str:
    """'há 2 horas', 'há 3 dias', etc."""
    if seconds < 0:
        seconds = 0
    if seconds < 60:
        return "há instantes"
    minutes = seconds // 60
    if minutes < 60:
        return f"há {minutes} minuto{'s' if minutes != 1 else ''}"
    hours = seconds // 3600
    if hours < 24:
        return f"há {hours} hora{'s' if hours != 1 else ''}"
    days = seconds // 86400
    return f"há {days} dia{'s' if days != 1 else ''}"


def max_local_for_liquidity(
    available_liquidity_micro: int, rate_raw: int, spread_bps: int, scale: int
) -> int:
    """Maior localAmount cujo quote().net cabe na liquidez disponível.

    quote() faz, em inteiros: gross = localAmount*scale // rate;
    net = gross - gross*spreadBps//10000. Invertendo essa conta (sem os
    arredondamentos por defeito do Solidity) dá sempre um valor igual ou
    ligeiramente abaixo do que o contrato aceitaria, nunca acima — por
    isso serve como um máximo seguro para mostrar ao utilizador.
    """
    denom = (10_000 - spread_bps) * scale
    if denom <= 0 or available_liquidity_micro <= 0:
        return 0
    return (available_liquidity_micro * rate_raw * 10_000) // denom


# ---------- Ligação à blockchain ----------


def _load_abi(filename: str) -> list:
    with open(_ABI_DIR / filename, encoding="utf-8") as f:
        return json.load(f)


def _get_web3() -> Web3:
    return Web3(Web3.HTTPProvider(RPC_URL, request_kwargs={"timeout": 10}))


def _get_vault(w3: Web3):
    abi = _load_abi("CorridorVault.json")
    return w3.eth.contract(address=Web3.to_checksum_address(VAULT_ADDRESS), abi=abi)


def _get_oracle(w3: Web3, address: str):
    abi = _load_abi("RateOracle.json")
    return w3.eth.contract(address=Web3.to_checksum_address(address), abi=abi)


# Selectores calculados em runtime (primeiros 4 bytes do keccak da assinatura),
# para não andar a copiar hashes mágicos sem explicação no código.
_STALE_RATE_SELECTOR = Web3.keccak(text="StaleRate(uint256,uint256)")[:4]
_CORRIDOR_DISABLED_SELECTOR = Web3.keccak(text="CorridorDisabled(bytes32)")[:4]


def _decode_revert(data: object) -> Exception | None:
    """Traduz os custom errors que a página sabe explicar; None para os restantes."""
    if not isinstance(data, str):
        return None
    try:
        raw = bytes.fromhex(data.removeprefix("0x"))
    except ValueError:
        return None
    if raw[:4] == _STALE_RATE_SELECTOR:
        last_update, max_age = abi_decode(["uint256", "uint256"], raw[4:])
        return StaleRateError(last_update, max_age)
    if raw[:4] == _CORRIDOR_DISABLED_SELECTOR:
        return CorridorDisabledError()
    return None


def _call(fn):
    """Executa uma chamada de leitura, traduzindo os erros do contrato e do RPC."""
    try:
        return fn.call()
    except ContractLogicError as exc:
        known = _decode_revert(exc.data)
        if known is not None:
            raise known from exc
        raise UnexpectedContractError("O contrato reverteu sem um erro conhecido.") from exc
    except BadFunctionCallOutput as exc:
        raise UnexpectedContractError("Não há um CorridorVault neste endereço.") from exc
    except (requests.exceptions.RequestException, Web3RPCError) as exc:
        raise RpcConnectionError("Não foi possível ligar ao nó RPC.") from exc


@dataclass
class CorridorRate:
    """Taxa em vigor de um corredor ligado."""

    oracle_address: str
    scale: int
    rate_raw: int
    updated_at: int

    @property
    def rate_str(self) -> str:
        return format_rate(self.rate_raw)


def _read_corridor_rate(w3: Web3, vault, currency: Currency) -> CorridorRate:
    oracle_address, scale, enabled = _call(vault.functions.corridors(currency.key))
    if not enabled:
        raise CorridorDisabledError()
    oracle = _get_oracle(w3, oracle_address)
    return CorridorRate(
        oracle_address=oracle_address,
        scale=scale,
        rate_raw=_call(oracle.functions.latestRate()),
        updated_at=_call(oracle.functions.updatedAt()),
    )


def get_corridor_rate(currency: Currency) -> CorridorRate:
    """Lê a taxa da moeda no oráculo do seu corredor.

    Pode lançar StaleRateError, CorridorDisabledError, RpcConnectionError ou
    UnexpectedContractError.
    """
    w3 = _get_web3()
    return _read_corridor_rate(w3, _get_vault(w3), currency)


@dataclass
class Quote:
    currency: Currency
    gross_micro: int
    fee_micro: int
    net_micro: int
    available_liquidity_micro: int
    spread_bps: int
    corridor: CorridorRate

    @property
    def gross_str(self) -> str:
        return format_eur(self.gross_micro)

    @property
    def fee_str(self) -> str:
        return format_eur(self.fee_micro)

    @property
    def net_str(self) -> str:
        return format_eur(self.net_micro)

    @property
    def has_sufficient_liquidity(self) -> bool:
        return self.net_micro <= self.available_liquidity_micro

    @property
    def max_local_str(self) -> str:
        max_units = max_local_for_liquidity(
            self.available_liquidity_micro,
            self.corridor.rate_raw,
            self.spread_bps,
            self.corridor.scale,
        )
        return format_local(max_units, self.currency)


def get_quote(currency: Currency, local_amount: int) -> Quote:
    """Chama CorridorVault.quote(currency, localAmount) e lê a liquidez para a comparar.

    Pode lançar os mesmos erros que get_corridor_rate().
    """
    w3 = _get_web3()
    vault = _get_vault(w3)
    gross, fee, net = _call(vault.functions.quote(currency.key, local_amount))
    return Quote(
        currency=currency,
        gross_micro=gross,
        fee_micro=fee,
        net_micro=net,
        available_liquidity_micro=_call(vault.functions.availableLiquidity()),
        spread_bps=_call(vault.functions.spreadBps()),
        corridor=_read_corridor_rate(w3, vault, currency),
    )


@dataclass
class VaultSnapshot:
    available_liquidity_micro: int
    total_liabilities_micro: int
    total_fees_collected_micro: int
    spread_bps: int
    max_spread_bps: int

    @property
    def available_liquidity_str(self) -> str:
        return format_eur(self.available_liquidity_micro)

    @property
    def total_liabilities_str(self) -> str:
        return format_eur(self.total_liabilities_micro)

    @property
    def total_fees_collected_str(self) -> str:
        return format_eur(self.total_fees_collected_micro)

    @property
    def spread_pct_str(self) -> str:
        return _format_pt(Decimal(self.spread_bps) / 100, thousands=False)

    @property
    def max_spread_pct_str(self) -> str:
        return _format_pt(Decimal(self.max_spread_bps) / 100, thousands=False)


def get_vault_snapshot() -> VaultSnapshot:
    """Lê o estado atual do cofre, comum a todas as moedas, para o painel 'ao vivo'."""
    vault = _get_vault(_get_web3())
    return VaultSnapshot(
        available_liquidity_micro=_call(vault.functions.availableLiquidity()),
        total_liabilities_micro=_call(vault.functions.totalLiabilities()),
        total_fees_collected_micro=_call(vault.functions.totalFeesCollected()),
        spread_bps=_call(vault.functions.spreadBps()),
        max_spread_bps=_call(vault.functions.MAX_SPREAD_BPS()),
    )
