"""Testes das conversões de unidades e da tradução de erros em app/blockchain.py.

Não tocam na rede.
"""

from decimal import Decimal

import pytest
import requests
from eth_abi import encode as abi_encode
from web3 import Web3
from web3.exceptions import BadFunctionCallOutput, ContractCustomError

from app.blockchain import (
    CURRENCIES,
    CorridorDisabledError,
    CorridorRate,
    InvalidAmountError,
    Quote,
    RpcConnectionError,
    StaleRateError,
    UnexpectedContractError,
    _call,
    format_eur,
    format_local,
    format_rate,
    humanize_seconds_ago,
    local_to_decimal,
    max_local_for_liquidity,
    micro_to_eur,
    parse_amount,
    raw_rate_to_decimal,
)

AOA = CURRENCIES["AOA"]
UAH = CURRENCIES["UAH"]
CVE = CURRENCIES["CVE"]
XOF = CURRENCIES["XOF"]

SCALE_2_DECIMALS = 10**12
SCALE_0_DECIMALS = 10**14


# ---------- Moedas ----------


def test_currency_decimals():
    assert {code: c.decimals for code, c in CURRENCIES.items()} == {
        "AOA": 2,
        "UAH": 2,
        "CVE": 2,
        "XOF": 0,
    }


def test_currency_key_is_bytes32():
    assert XOF.key == b"XOF" + b"\0" * 29


def test_default_markup_is_zero_only_for_fixed_rates():
    assert {code: c.default_markup_pct for code, c in CURRENCIES.items()} == {
        "AOA": "5",
        "UAH": "5",
        "CVE": "0",
        "XOF": "0",
    }


def test_default_amounts_are_valid():
    units = {code: parse_amount(c.default_amount, c) for code, c in CURRENCIES.items()}
    assert units == {"AOA": 1_500_000, "UAH": 50_000, "CVE": 100_000, "XOF": 10_000}


# ---------- Formatação ----------


def test_local_to_decimal():
    assert local_to_decimal(5_000_000, AOA) == Decimal("50000")
    assert local_to_decimal(50_000, XOF) == Decimal("50000")


@pytest.mark.parametrize(
    "units,currency,expected",
    [
        (5_000_000, AOA, "50.000,00 kz"),
        (5_000_050, UAH, "50.000,50 ₴"),
        (1_102_650, CVE, "11.026,50 CVE"),
        (655_957, XOF, "655.957 CFA"),
    ],
)
def test_format_local(units, currency, expected):
    assert format_local(units, currency) == expected


def test_micro_to_eur():
    # 46,46 € guardados como 46 457 062 unidades de EURC (6 casas decimais)
    assert micro_to_eur(46_457_062) == Decimal("46.457062")


def test_format_eur():
    assert format_eur(46_457_062) == "46,46 €"


def test_raw_rate_to_decimal():
    # 1065,50 AOA/EUR guardados como 106 550 000 000 (8 casas decimais)
    assert raw_rate_to_decimal(106_550_000_000) == Decimal("1065.5")


@pytest.mark.parametrize(
    "raw,expected",
    [
        (106_550_000_000, "1065,50"),
        (5_000_000_000, "50,00"),
        (11_026_500_000, "110,265"),
        (65_595_700_000, "655,957"),
    ],
)
def test_format_rate(raw, expected):
    assert format_rate(raw) == expected


# ---------- Montantes escritos pelo utilizador ----------


@pytest.mark.parametrize("currency", [AOA, UAH, CVE], ids=lambda c: c.code)
@pytest.mark.parametrize(
    "text,expected_units",
    [
        ("50000", 5_000_000),
        ("50.000", 5_000_000),
        ("50 000", 5_000_000),
        ("50000,00", 5_000_000),
        ("50.000,00", 5_000_000),
        ("1.234.567,89", 123_456_789),
        ("1234.56", 123_456),
        ("1234,56", 123_456),
        ("50,5", 5_050),
        ("0,01", 1),
    ],
)
def test_parse_amount_with_cents(text, expected_units, currency):
    assert parse_amount(text, currency) == expected_units


@pytest.mark.parametrize(
    "text,expected_units",
    [("50000", 50_000), ("50.000", 50_000), ("1.234.567", 1_234_567), ("1", 1)],
)
def test_parse_amount_xof_is_not_multiplied(text, expected_units):
    assert parse_amount(text, XOF) == expected_units


@pytest.mark.parametrize("text", ["50,5", "50.5", "50,00", "1.234,56", "0.500"])
def test_parse_amount_xof_rejects_cents(text):
    with pytest.raises(InvalidAmountError, match="não tem cêntimos"):
        parse_amount(text, XOF)


@pytest.mark.parametrize("currency", CURRENCIES.values(), ids=lambda c: c.code)
@pytest.mark.parametrize(
    "text", ["", "   ", "abc", "-100", "0", "0000", "1,234.56", "1.23.456", "1e5", "NaN", "9" * 30]
)
def test_parse_amount_invalid(text, currency):
    with pytest.raises(InvalidAmountError):
        parse_amount(text, currency)


def test_parse_amount_rejects_too_many_decimals_instead_of_rounding():
    with pytest.raises(InvalidAmountError, match="2 casas decimais"):
        parse_amount("1,234", AOA)


# ---------- Tempo ----------


def test_humanize_seconds_ago_minutes():
    assert humanize_seconds_ago(130) == "há 2 minutos"


def test_humanize_seconds_ago_days():
    assert humanize_seconds_ago(3 * 86400) == "há 3 dias"


# ---------- Máximo por liquidez ----------


def _net(local_amount: int, rate_raw: int, spread_bps: int, scale: int) -> int:
    """A conta de CorridorVault.quote(), em inteiros."""
    gross = local_amount * scale // rate_raw
    return gross - gross * spread_bps // 10_000


def test_max_local_matches_v1_example():
    # Liquidez igual ao 'net' do exemplo de 50.000 kz; o máximo seguro fica
    # um cêntimo abaixo, por causa do arredondamento por defeito do Solidity.
    assert max_local_for_liquidity(46_457_062, 106_550_000_000, 100, SCALE_2_DECIMALS) == 4_999_999


def test_max_local_xof_is_in_whole_francs():
    # 990 € líquidos = 1000 € brutos com 1% de margem = 655.957 CFA
    assert max_local_for_liquidity(990_000_000, 65_595_700_000, 100, SCALE_0_DECIMALS) == 655_957


@pytest.mark.parametrize(
    "rate_raw,scale",
    [
        (98_390_000_000, SCALE_2_DECIMALS),
        (4_805_140_000, SCALE_2_DECIMALS),
        (11_026_500_000, SCALE_2_DECIMALS),
        (65_595_700_000, SCALE_0_DECIMALS),
    ],
)
@pytest.mark.parametrize("available", [1, 999, 20_000_000, 123_456_789])
@pytest.mark.parametrize("spread_bps", [0, 100, 500])
def test_max_local_always_fits_in_liquidity(rate_raw, scale, available, spread_bps):
    max_units = max_local_for_liquidity(available, rate_raw, spread_bps, scale)
    assert _net(max_units, rate_raw, spread_bps, scale) <= available


def test_max_local_no_liquidity():
    assert max_local_for_liquidity(0, 106_550_000_000, 100, SCALE_2_DECIMALS) == 0


def test_quote_shows_max_in_chosen_currency():
    quote = Quote(
        currency=XOF,
        gross_micro=2_000_000_000,
        fee_micro=20_000_000,
        net_micro=1_980_000_000,
        available_liquidity_micro=990_000_000,
        spread_bps=100,
        corridor=CorridorRate("0x0", SCALE_0_DECIMALS, 65_595_700_000, 0),
    )
    assert not quote.has_sufficient_liquidity
    assert quote.max_local_str == "655.957 CFA"


# ---------- Erros do contrato e da rede ----------


class _FailingCall:
    def __init__(self, exc: Exception):
        self.exc = exc

    def call(self):
        raise self.exc


def _custom_error(signature: str, types: list[str], values: list) -> ContractCustomError:
    data = "0x" + (Web3.keccak(text=signature)[:4] + abi_encode(types, values)).hex()
    return ContractCustomError(data, data=data)


def test_call_translates_stale_rate():
    error = _custom_error("StaleRate(uint256,uint256)", ["uint256", "uint256"], [1_000, 345_600])
    with pytest.raises(StaleRateError) as info:
        _call(_FailingCall(error))
    assert (info.value.last_update, info.value.max_age) == (1_000, 345_600)


def test_call_translates_corridor_disabled():
    error = _custom_error("CorridorDisabled(bytes32)", ["bytes32"], [AOA.key])
    with pytest.raises(CorridorDisabledError):
        _call(_FailingCall(error))


@pytest.mark.parametrize(
    "error",
    [_custom_error("NotAuthorized()", [], []), BadFunctionCallOutput("sem código")],
)
def test_call_translates_unknown_contract_errors(error):
    with pytest.raises(UnexpectedContractError):
        _call(_FailingCall(error))


def test_call_translates_network_errors():
    with pytest.raises(RpcConnectionError):
        _call(_FailingCall(requests.exceptions.ConnectionError()))
