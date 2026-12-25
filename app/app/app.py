"""Página de demonstração do kz-eur-bridge: pagas na tua moeda e o saldo fica
em euros (EURC), à taxa de referência mais uma margem transparente. A página
só lê a blockchain, nunca envia transações.
"""

from __future__ import annotations

import asyncio
import time
from decimal import Decimal, InvalidOperation

import reflex as rx

from app.blockchain import (
    BASESCAN_ADDRESS_URL,
    CURRENCIES,
    CorridorDisabledError,
    CorridorRate,
    Currency,
    EURC_ADDRESS,
    InvalidAmountError,
    RpcConnectionError,
    StaleRateError,
    UnexpectedContractError,
    VAULT_ADDRESS,
    format_eur,
    get_corridor_rate,
    get_quote,
    get_vault_snapshot,
    humanize_seconds_ago,
    parse_amount,
)

GITHUB_URL = "https://github.com/franciscosantos-nova/kz-eur-bridge"

DEFAULT_CURRENCY = CURRENCIES["AOA"]
DEFAULT_TRADITIONAL_FEE_EUR = "15"

RPC_ERROR_MESSAGE = "Não foi possível ligar à rede Base Sepolia. Tenta novamente."
CONTRACT_ERROR_MESSAGE = (
    "O contrato configurado não respondeu como esperado. Confirma o VAULT_ADDRESS."
)


def _custo_str(cost_micro: int, pct: Decimal) -> str:
    """'0,10 € (1,00%)'."""
    pct_str = f"{pct:.2f}".replace(".", ",")
    return f"{format_eur(cost_micro)} ({pct_str}%)"


class State(rx.State):
    """Estado da página: o formulário de cotação e o painel do cofre."""

    # ---- Formulário de cotação ----
    currency_code: str = DEFAULT_CURRENCY.code
    currency_symbol: str = DEFAULT_CURRENCY.symbol
    is_fixed_rate: bool = DEFAULT_CURRENCY.fixed_rate
    amount_input: str = DEFAULT_CURRENCY.default_amount
    amount_placeholder: str = DEFAULT_CURRENCY.default_amount
    traditional_fee_eur: str = DEFAULT_TRADITIONAL_FEE_EUR
    traditional_markup_pct: str = DEFAULT_CURRENCY.default_markup_pct

    quote_error: str = ""
    liquidity_warning: str = ""
    has_quote: bool = False
    is_calculating: bool = False
    quote_gross_str: str = ""
    quote_fee_str: str = ""
    quote_net_str: str = ""
    _gross_micro: int = 0
    _fee_micro: int = 0

    # ---- Taxa da moeda escolhida ----
    rate_str: str = ""
    rate_updated_ago_str: str = ""
    oracle_url: str = ""
    corridor_warning: str = ""

    bridge_cost_str: str = ""
    bridge_bar_width_str: str = "0%"
    traditional_cost_str: str = ""
    traditional_bar_width_str: str = "0%"
    traditional_fee_too_high: bool = False

    # ---- Painel "o cofre ao vivo" ----
    vault_error: str = ""
    vault_loaded: bool = False
    available_liquidity_str: str = ""
    total_liabilities_str: str = ""
    total_fees_collected_str: str = ""
    spread_pct_str: str = ""
    max_spread_pct_str: str = ""

    def _currency(self) -> Currency:
        return CURRENCIES[self.currency_code]

    def _limpar_cotacao(self) -> None:
        self.quote_error = ""
        self.liquidity_warning = ""
        self.has_quote = False
        self.quote_gross_str = ""
        self.quote_fee_str = ""
        self.quote_net_str = ""

    def _limpar_taxa(self) -> None:
        self.rate_str = ""
        self.rate_updated_ago_str = ""
        self.oracle_url = ""
        self.corridor_warning = ""

    def _mostrar_taxa(self, corridor: CorridorRate) -> None:
        self.corridor_warning = ""
        self.rate_str = f"1 € = {corridor.rate_str} {self._currency().symbol}"
        self.rate_updated_ago_str = humanize_seconds_ago(int(time.time()) - corridor.updated_at)
        self.oracle_url = f"{BASESCAN_ADDRESS_URL}{corridor.oracle_address}#code"

    def _mostrar_indisponivel(self, exc: StaleRateError | CorridorDisabledError) -> None:
        self._limpar_taxa()
        label = self._currency().label
        if isinstance(exc, StaleRateError):
            ago = humanize_seconds_ago(int(time.time()) - exc.last_update)
            self.corridor_warning = (
                f"A taxa de {label} expirou: foi atualizada {ago} e só é válida durante "
                f"{exc.max_age // 86400} dias. As cotações voltam quando for renovada."
            )
        else:
            self.corridor_warning = (
                f"As conversões de {label} estão desligadas de momento. Escolhe outra moeda. "
                "Os saldos que já estão em euros não são afetados."
            )

    @rx.event
    def set_currency(self, code: str):
        if code not in CURRENCIES:
            return None
        self.currency_code = code
        currency = self._currency()
        self.currency_symbol = currency.symbol
        self.is_fixed_rate = currency.fixed_rate
        self.amount_input = currency.default_amount
        self.amount_placeholder = currency.default_amount
        self.traditional_fee_eur = DEFAULT_TRADITIONAL_FEE_EUR
        self.traditional_markup_pct = currency.default_markup_pct
        self._limpar_cotacao()
        self._limpar_taxa()
        return State.carregar_taxa

    @rx.event
    def set_amount_input(self, value: str) -> None:
        self.amount_input = value

    @rx.event
    def set_traditional_markup_pct(self, value: str) -> None:
        self.traditional_markup_pct = value

    @rx.event
    def set_traditional_fee_eur(self, value: str) -> None:
        self.traditional_fee_eur = value

    @rx.event
    def carregar_taxa(self) -> None:
        self._limpar_taxa()
        try:
            self._mostrar_taxa(get_corridor_rate(self._currency()))
        except (StaleRateError, CorridorDisabledError) as exc:
            self._mostrar_indisponivel(exc)
        except RpcConnectionError:
            self.corridor_warning = RPC_ERROR_MESSAGE
        except UnexpectedContractError:
            self.corridor_warning = CONTRACT_ERROR_MESSAGE

    @rx.event
    async def calcular(self):
        self._limpar_cotacao()
        self.is_calculating = True
        yield
        try:
            await self._cotar()
        finally:
            self.is_calculating = False

    async def _cotar(self) -> None:
        currency = self._currency()
        try:
            local_amount = parse_amount(self.amount_input, currency)
            # Noutra thread: as leituras demoram segundos e bloqueariam o envio do
            # estado "a carregar" para o browser.
            quote = await asyncio.to_thread(get_quote, currency, local_amount)
        except InvalidAmountError as exc:
            self.quote_error = str(exc)
            return
        except (StaleRateError, CorridorDisabledError) as exc:
            self._mostrar_indisponivel(exc)
            return
        except RpcConnectionError:
            self.quote_error = RPC_ERROR_MESSAGE
            return
        except UnexpectedContractError:
            self.quote_error = CONTRACT_ERROR_MESSAGE
            return

        self._mostrar_taxa(quote.corridor)
        self.quote_gross_str = quote.gross_str
        self.quote_fee_str = quote.fee_str
        self.quote_net_str = quote.net_str
        self.has_quote = True
        if not quote.has_sufficient_liquidity:
            self.liquidity_warning = (
                "O cofre não tem liquidez suficiente para este montante neste momento "
                f"(máximo: {quote.max_local_str})."
            )
        self._gross_micro = quote.gross_micro
        self._fee_micro = quote.fee_micro
        self._calcular_comparacao()

    @rx.event
    def recalcular_comparacao(self) -> None:
        """Aplica os pressupostos à cotação já mostrada, sem voltar a ler a blockchain."""
        if self.has_quote:
            self._calcular_comparacao()

    def _calcular_comparacao(self) -> None:
        """Estimativa ilustrativa vs. um envio tradicional (comissão fixa + margem cambial).

        Ambos os custos são expressos em percentagem do valor à taxa de referência
        (o "valor enviado"), para serem comparáveis independentemente do montante.
        As barras mostram a mesma percentagem normalizada à maior das duas,
        porque o envio tradicional pode passar dos 100% em montantes pequenos.
        """
        try:
            fee_eur = Decimal(self.traditional_fee_eur.strip().replace(",", "."))
        except (InvalidOperation, ValueError):
            fee_eur = Decimal(DEFAULT_TRADITIONAL_FEE_EUR)
        try:
            markup_pct = Decimal(self.traditional_markup_pct.strip().replace(",", "."))
        except (InvalidOperation, ValueError):
            markup_pct = Decimal(self._currency().default_markup_pct)

        gross_eur = Decimal(self._gross_micro) / Decimal(1_000_000)
        bridge_fee_eur = Decimal(self._fee_micro) / Decimal(1_000_000)
        traditional_cost_eur = fee_eur + gross_eur * (markup_pct / 100)

        self.traditional_fee_too_high = fee_eur > gross_eur

        if gross_eur > 0:
            bridge_pct = bridge_fee_eur / gross_eur * 100
            traditional_pct = traditional_cost_eur / gross_eur * 100
        else:
            bridge_pct = Decimal(0)
            traditional_pct = Decimal(0)

        max_pct = max(bridge_pct, traditional_pct)
        if max_pct > 0:
            bridge_bar_width = bridge_pct / max_pct * 100
            traditional_bar_width = traditional_pct / max_pct * 100
        else:
            bridge_bar_width = Decimal(0)
            traditional_bar_width = Decimal(0)

        self.bridge_cost_str = _custo_str(self._fee_micro, bridge_pct)
        self.bridge_bar_width_str = f"{bridge_bar_width:.2f}%"
        self.traditional_cost_str = _custo_str(
            int(traditional_cost_eur * 1_000_000), traditional_pct
        )
        self.traditional_bar_width_str = f"{traditional_bar_width:.2f}%"

    @rx.event
    def atualizar_cofre(self) -> None:
        self.vault_error = ""
        try:
            snapshot = get_vault_snapshot()
        except RpcConnectionError:
            self.vault_error = RPC_ERROR_MESSAGE
            return
        except UnexpectedContractError:
            self.vault_error = CONTRACT_ERROR_MESSAGE
            return

        self.vault_loaded = True
        self.available_liquidity_str = snapshot.available_liquidity_str
        self.total_liabilities_str = snapshot.total_liabilities_str
        self.total_fees_collected_str = snapshot.total_fees_collected_str
        self.spread_pct_str = snapshot.spread_pct_str
        self.max_spread_pct_str = snapshot.max_spread_pct_str


# ---------------------------------------------------------------------------
# Estilo: tipografia, tema de cor e tokens reutilizados nos componentes.
# ---------------------------------------------------------------------------

FONT_STYLESHEET = "https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap"
FONT_FAMILY = "Inter, system-ui, sans-serif"


# O tom 11 é o mais claro que garante contraste de 4,5:1 nos dois modos.
MUTED_COLOR = rx.color("gray", 11)

CARD_PROPS = {
    "size": "3",
    "width": "100%",
    "variant": "surface",
}


def _muted(*children, **props) -> rx.Component:
    props.setdefault("color", MUTED_COLOR)
    return rx.text(*children, **props)


# ---------------------------------------------------------------------------
# 1. Topo
# ---------------------------------------------------------------------------


def _header() -> rx.Component:
    return rx.hstack(
        rx.hstack(
            rx.icon("waves", size=20, color=rx.color("jade", 9)),
            rx.text("kz-eur-bridge", weight="bold", size="4"),
            spacing="2",
            align="center",
        ),
        rx.spacer(),
        rx.hstack(
            rx.box(
                width="8px",
                height="8px",
                border_radius="50%",
                background=rx.color("jade", 9),
                box_shadow=f"0 0 0 3px {rx.color('jade', 4)}",
            ),
            _muted("Ao vivo na Base Sepolia", size="2"),
            rx.color_mode.button(),
            spacing="3",
            align="center",
        ),
        width="100%",
        padding_y="1.25em",
        align="center",
    )


# ---------------------------------------------------------------------------
# 2. Hero
# ---------------------------------------------------------------------------


def _hero() -> rx.Component:
    return rx.vstack(
        rx.heading(
            "Envia na tua moeda. Recebe euros.",
            size="9",
            text_align="center",
            weight="bold",
        ),
        rx.text(
            "Pagas em kwanzas, hryvnias, escudos ou francos CFA e o saldo fica em euros "
            "(EURC), à taxa de referência mais uma margem transparente — em vez de perderes "
            "dinheiro em comissões bancárias e câmbios pouco claros.",
            size="4",
            color=MUTED_COLOR,
            text_align="center",
            max_width="34em",
        ),
        spacing="4",
        align="center",
        width="100%",
        padding_y="1.5em",
    )


# ---------------------------------------------------------------------------
# 3. Cartão da cotação
# ---------------------------------------------------------------------------


def _quote_side(label: str, child: rx.Component) -> rx.Component:
    return rx.vstack(
        _muted(label, size="2", weight="medium"),
        child,
        align="start",
        spacing="1",
        width="100%",
    )


def _currency_select() -> rx.Component:
    return rx.select.root(
        rx.select.trigger(width="100%", aria_label="Moeda"),
        rx.select.content(
            *[rx.select.item(c.label, value=c.code) for c in CURRENCIES.values()],
        ),
        value=State.currency_code,
        on_change=State.set_currency,
        size="3",
    )


def _rate_info() -> rx.Component:
    return rx.cond(
        State.corridor_warning != "",
        rx.callout.root(
            rx.callout.icon(rx.icon("triangle-alert")),
            rx.callout.text(State.corridor_warning),
            color_scheme="amber",
            variant="soft",
            width="100%",
        ),
        rx.cond(
            State.rate_str != "",
            rx.flex(
                rx.text(State.rate_str, size="2", weight="bold"),
                rx.cond(
                    State.is_fixed_rate,
                    rx.badge("câmbio fixo com o euro", color_scheme="jade", variant="soft"),
                ),
                _muted("atualizada " + State.rate_updated_ago_str, size="2"),
                rx.link("ver oráculo", href=State.oracle_url, is_external=True, size="2"),
                spacing="2",
                wrap="wrap",
                align="center",
                width="100%",
            ),
            _muted("A ler a taxa…", size="2"),
        ),
    )


def _quote_card() -> rx.Component:
    return rx.card(
        rx.vstack(
            _quote_side("Moeda", _currency_select()),
            _quote_side(
                "Pagas",
                rx.hstack(
                    rx.input(
                        value=State.amount_input,
                        on_change=State.set_amount_input,
                        placeholder=State.amount_placeholder,
                        size="3",
                        variant="soft",
                        radius="large",
                        width="100%",
                        flex="1",
                    ),
                    rx.text(State.currency_symbol, size="5", weight="bold", color=MUTED_COLOR),
                    width="100%",
                    align="center",
                    spacing="2",
                ),
            ),
            _rate_info(),
            rx.center(
                rx.icon("arrow-down", size=18, color=rx.color("gray", 8)),
                width="100%",
            ),
            _quote_side(
                "Recebes",
                rx.cond(
                    State.has_quote,
                    rx.flex(
                        rx.heading(
                            State.quote_net_str,
                            size="9",
                            color=rx.cond(
                                State.liquidity_warning != "",
                                MUTED_COLOR,
                                rx.color("jade", 11),
                            ),
                            weight=rx.cond(State.liquidity_warning != "", "regular", "bold"),
                            white_space="nowrap",
                        ),
                        rx.cond(
                            State.liquidity_warning != "",
                            rx.badge(
                                "sem liquidez",
                                color_scheme="amber",
                                variant="soft",
                                high_contrast=True,
                                size="2",
                            ),
                        ),
                        align="center",
                        wrap="wrap",
                        spacing="3",
                    ),
                    rx.vstack(
                        rx.heading("0,00 €", size="9", weight="regular", color=MUTED_COLOR),
                        _muted("Escreve um montante e carrega em Calcular.", size="2"),
                        spacing="1",
                        align="start",
                    ),
                ),
            ),
            rx.button(
                "Calcular",
                on_click=State.calcular.throttle(500),
                loading=State.is_calculating,
                disabled=State.is_calculating,
                size="3",
                width="100%",
                radius="large",
                background=rx.color_mode_cond(light=rx.color("jade", 11), dark=rx.color("jade", 9)),
                color=rx.color_mode_cond(light="white", dark=rx.color("jade", 1)),
                _hover={"filter": "brightness(0.95)"},
                _disabled={"opacity": "0.7", "cursor": "not-allowed"},
            ),
            rx.cond(
                State.quote_error != "",
                rx.callout.root(
                    rx.callout.icon(rx.icon("triangle-alert")),
                    rx.callout.text(State.quote_error),
                    color_scheme="red",
                    variant="soft",
                    width="100%",
                ),
            ),
            rx.cond(
                State.has_quote,
                rx.vstack(
                    rx.cond(
                        State.liquidity_warning != "",
                        rx.callout.root(
                            rx.callout.icon(rx.icon("triangle-alert")),
                            rx.callout.text(State.liquidity_warning),
                            color_scheme="amber",
                            variant="soft",
                            width="100%",
                        ),
                    ),
                    rx.divider(),
                    _muted(
                        "À taxa de referência: "
                        + State.quote_gross_str
                        + "  ·  Margem: "
                        + State.quote_fee_str,
                        size="2",
                    ),
                    width="100%",
                    spacing="3",
                ),
            ),
            spacing="4",
            width="100%",
        ),
        **CARD_PROPS,
    )


# ---------------------------------------------------------------------------
# 4. Comparação de custos (barras)
# ---------------------------------------------------------------------------


def _cost_bar(label: str, cost_str: rx.Var, width_str: rx.Var, color: str) -> rx.Component:
    return rx.vstack(
        rx.hstack(
            rx.text(label, size="2", weight="medium"),
            rx.spacer(),
            rx.text(cost_str, size="2", weight="bold"),
            width="100%",
        ),
        rx.box(
            rx.box(
                width=width_str,
                height="100%",
                background=color,
                border_radius="999px",
                transition="width 0.3s ease",
            ),
            width="100%",
            height="10px",
            background=rx.color("gray", 4),
            border_radius="999px",
            overflow="hidden",
        ),
        spacing="1",
        width="100%",
    )


def _assumptions_accordion() -> rx.Component:
    return rx.accordion.root(
        rx.accordion.item(
            header="Ajustar pressupostos",
            content=rx.vstack(
                rx.hstack(
                    _muted("Comissão fixa do envio tradicional (€)", size="2"),
                    rx.spacer(),
                    rx.input(
                        value=State.traditional_fee_eur,
                        on_change=State.set_traditional_fee_eur,
                        width="90px",
                        size="2",
                    ),
                    width="100%",
                    align="center",
                ),
                rx.hstack(
                    _muted("Margem cambial do envio tradicional (%)", size="2"),
                    rx.spacer(),
                    rx.input(
                        value=State.traditional_markup_pct,
                        on_change=State.set_traditional_markup_pct,
                        width="90px",
                        size="2",
                    ),
                    width="100%",
                    align="center",
                ),
                rx.button("Recalcular", on_click=State.recalcular_comparacao, variant="outline", size="2"),
                spacing="3",
                padding_top="0.75em",
                width="100%",
            ),
            value="assumptions",
        ),
        collapsible=True,
        width="100%",
        variant="ghost",
    )


def _comparison_card() -> rx.Component:
    return rx.cond(
        State.has_quote,
        rx.card(
            rx.vstack(
                rx.heading("Comparação de custos", size="5"),
                _muted(
                    "Estimativa ilustrativa, em euros e em percentagem do valor enviado à taxa de referência.",
                    size="2",
                ),
                _cost_bar(
                    "kz-eur-bridge",
                    State.bridge_cost_str,
                    State.bridge_bar_width_str,
                    rx.color("jade", 9),
                ),
                _cost_bar(
                    "Envio tradicional",
                    State.traditional_cost_str,
                    State.traditional_bar_width_str,
                    rx.color("gray", 8),
                ),
                rx.cond(
                    State.traditional_fee_too_high,
                    rx.callout.root(
                        rx.callout.icon(rx.icon("info")),
                        rx.callout.text(
                            "Para montantes tão pequenos, um envio tradicional com esta "
                            "comissão fixa nem costuma ser usado na prática."
                        ),
                        color_scheme="gray",
                        variant="soft",
                        width="100%",
                    ),
                ),
                rx.cond(
                    State.is_fixed_rate,
                    _muted(
                        "Com câmbio fixo, assumimos por omissão só a comissão fixa, sem margem cambial.",
                        size="2",
                    ),
                ),
                _assumptions_accordion(),
                spacing="4",
                width="100%",
            ),
            **CARD_PROPS,
        ),
        rx.card(
            rx.vstack(
                rx.heading("Comparação de custos", size="5"),
                _muted(
                    "Calcula uma cotação para veres quanto custaria o mesmo envio "
                    "por um canal tradicional.",
                    size="2",
                ),
                spacing="4",
                width="100%",
            ),
            **CARD_PROPS,
        ),
    )


# ---------------------------------------------------------------------------
# 5. Como funciona
# ---------------------------------------------------------------------------


def _step_card(icon_name: str, title: str, text: str) -> rx.Component:
    return rx.vstack(
        rx.box(
            rx.icon(icon_name, size=22, color=rx.color("jade", 9)),
            padding="0.75em",
            background=rx.color("jade", 3),
            border_radius="999px",
        ),
        rx.text(title, weight="bold", size="3"),
        _muted(text, size="2", text_align="center"),
        align="center",
        spacing="2",
        width="100%",
        padding="1em",
    )


def _how_it_works() -> rx.Component:
    return rx.card(
        rx.vstack(
            rx.heading("Como funciona", size="5"),
            rx.grid(
                _step_card(
                    "smartphone",
                    "1. Pagas na tua moeda",
                    "Neste protótipo, a entrada do dinheiro é simulada.",
                ),
                _step_card(
                    "coins",
                    "2. Fica em euros",
                    "O saldo é convertido para EURC, à taxa de referência mais uma margem transparente.",
                ),
                _step_card(
                    "send",
                    "3. Usas ou envias",
                    "O saldo pode ser enviado em EURC para outra carteira ou transferido para "
                    "outro utilizador.",
                ),
                columns=rx.breakpoints(initial="1", sm="3"),
                spacing="2",
                width="100%",
            ),
            spacing="4",
            width="100%",
        ),
        **CARD_PROPS,
    )


# ---------------------------------------------------------------------------
# 6. O cofre ao vivo
# ---------------------------------------------------------------------------


def _metric_card(label: str, value: rx.Var) -> rx.Component:
    return rx.box(
        rx.vstack(
            _muted(label, size="2"),
            rx.text(value, size="5", weight="bold"),
            align="start",
            spacing="1",
        ),
        padding="1em",
        background=rx.color("gray", 2),
        border_radius="0.75em",
        width="100%",
    )


def _vault_panel() -> rx.Component:
    return rx.card(
        rx.vstack(
            rx.hstack(
                rx.heading("O cofre ao vivo", size="5"),
                rx.spacer(),
                rx.button(
                    rx.icon("refresh-cw", size=16),
                    "Atualizar",
                    on_click=State.atualizar_cofre,
                    variant="soft",
                    size="2",
                ),
                width="100%",
                align="center",
            ),
            rx.cond(
                State.vault_error != "",
                rx.callout.root(
                    rx.callout.icon(rx.icon("triangle-alert")),
                    rx.callout.text(State.vault_error),
                    color_scheme="red",
                    variant="soft",
                    width="100%",
                ),
            ),
            rx.cond(
                State.vault_loaded,
                rx.vstack(
                    rx.grid(
                        _metric_card("Liquidez disponível", State.available_liquidity_str),
                        _metric_card("Total devido aos clientes", State.total_liabilities_str),
                        _metric_card("Margens recolhidas", State.total_fees_collected_str),
                        _metric_card(
                            "Margem atual / máxima",
                            State.spread_pct_str + "% / " + State.max_spread_pct_str + "%",
                        ),
                        columns=rx.breakpoints(initial="2", sm="4"),
                        spacing="3",
                        width="100%",
                    ),
                    spacing="3",
                    width="100%",
                ),
            ),
            spacing="4",
            width="100%",
        ),
        **CARD_PROPS,
    )


# ---------------------------------------------------------------------------
# 7. Rodapé
# ---------------------------------------------------------------------------


def _link_contrato(nome: str, endereco: str) -> rx.Component:
    return rx.link(
        f"{nome} ({endereco[:6]}…{endereco[-4:]})",
        href=f"{BASESCAN_ADDRESS_URL}{endereco}#code",
        is_external=True,
        size="2",
        color=MUTED_COLOR,
    )


def _footer() -> rx.Component:
    return rx.vstack(
        rx.divider(),
        rx.flex(
            _link_contrato("CorridorVault", VAULT_ADDRESS),
            _link_contrato("EURC (Circle)", EURC_ADDRESS),
            rx.link(
                "Código-fonte no GitHub",
                href=GITHUB_URL,
                is_external=True,
                size="2",
                color=MUTED_COLOR,
            ),
            spacing="4",
            wrap="wrap",
            justify="center",
            width="100%",
        ),
        _muted(
            "Protótipo em testnet, construído como projeto de aprendizagem e portfólio. "
            "Não auditado. Não é para fundos reais.",
            size="1",
            text_align="center",
        ),
        spacing="4",
        align="center",
        width="100%",
        padding_y="2em",
    )


# ---------------------------------------------------------------------------
# Página
# ---------------------------------------------------------------------------


def index() -> rx.Component:
    return rx.box(
        rx.box(
            rx.vstack(
                _header(),
                _hero(),
                rx.grid(
                    _quote_card(),
                    _comparison_card(),
                    columns=rx.breakpoints(initial="1", md="2"),
                    spacing="4",
                    width="100%",
                ),
                _how_it_works(),
                _vault_panel(),
                _footer(),
                spacing="5",
                width="100%",
                padding_y="1em",
            ),
            max_width="1100px",
            width="100%",
            margin="0 auto",
            padding_x="1.25em",
        ),
        min_height="100vh",
        width="100%",
        background=rx.color("gray", 1),
    )


app = rx.App(
    style={"font_family": FONT_FAMILY},
    stylesheets=[FONT_STYLESHEET],
)
app.add_page(
    index,
    title="kz-eur-bridge · Envia na tua moeda. Recebe euros.",
    on_load=[State.carregar_taxa, State.atualizar_cofre],
)
