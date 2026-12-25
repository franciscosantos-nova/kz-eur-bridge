"""Testes do estado da página, com a blockchain substituída por valores fixos."""

import asyncio

import pytest

import app.app as page
from app.blockchain import CorridorRate, Quote, RpcConnectionError, StaleRateError


@pytest.fixture
def quote_calls(monkeypatch):
    """15.000 kz a 983,90, como no cofre da Base Sepolia. Regista cada leitura."""
    calls = []

    def fake_get_quote(currency, local_amount):
        calls.append((currency.code, local_amount))
        return Quote(
            currency=currency,
            gross_micro=15_245_451,
            fee_micro=152_454,
            net_micro=15_092_997,
            available_liquidity_micro=20_000_000,
            spread_bps=100,
            corridor=CorridorRate("0x0", 10**12, 98_390_000_000, 0),
        )

    monkeypatch.setattr(page, "get_quote", fake_get_quote)
    return calls


@pytest.fixture
def state():
    return page.State(_reflex_internal_init=True)


def _run(state, event, *args):
    return page.State.event_handlers[event].fn(state, *args)


def _calcular(state) -> list[bool]:
    """Corre calcular() até ao fim; devolve is_calculating em cada atualização e no final."""

    async def run():
        seen = [state.is_calculating async for _ in _run(state, "calcular")]
        return [*seen, state.is_calculating]

    return asyncio.run(run())


def test_calcular_shows_loading_until_the_quote_arrives(state, quote_calls):
    assert _calcular(state) == [True, False]
    assert state.has_quote


@pytest.mark.parametrize("error", [RpcConnectionError(), StaleRateError(0, 345_600), RuntimeError()])
def test_calcular_stops_loading_after_an_error(state, monkeypatch, error):
    def failing_get_quote(*_):
        raise error

    monkeypatch.setattr(page, "get_quote", failing_get_quote)
    if isinstance(error, RuntimeError):
        with pytest.raises(RuntimeError):
            _calcular(state)
    else:
        _calcular(state)
    assert not state.is_calculating
    assert not state.has_quote


def test_recalcular_applies_new_fee_without_reading_the_blockchain(state, quote_calls):
    _calcular(state)
    assert state.traditional_cost_str == "15,76 € (103,39%)"

    _run(state, "set_traditional_fee_eur", "5")
    _run(state, "recalcular_comparacao")

    assert state.traditional_cost_str == "5,76 € (37,80%)"
    assert quote_calls == [("AOA", 1_500_000)]


@pytest.mark.parametrize(
    "code,amount,markup",
    [("AOA", "15.000", "5"), ("UAH", "500", "5"), ("CVE", "1.000", "0"), ("XOF", "10.000", "0")],
)
def test_changing_currency_restores_its_defaults(state, quote_calls, code, amount, markup):
    _calcular(state)
    state.amount_input = "1"
    state.traditional_fee_eur = "1"
    state.traditional_markup_pct = "9"

    _run(state, "set_currency", code)

    assert (state.amount_input, state.amount_placeholder) == (amount, amount)
    assert (state.traditional_fee_eur, state.traditional_markup_pct) == ("15", markup)
    assert not state.has_quote
