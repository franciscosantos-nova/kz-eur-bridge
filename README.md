# kz-eur-bridge

**Multi-currency stablecoin settlement layer for remittances into euros, built on Circle's EURC.**

A customer pays in their own currency: Angolan kwanza (AOA), Ukrainian hryvnia (UAH), Cape Verdean escudo (CVE) or West African CFA franc (XOF). The balance is held in euros (EURC) on-chain, at a reference rate plus a transparent margin. From there it can be paid out in EURC to another wallet, or transferred to another user inside the vault.

The local currency never touches the blockchain. The design assumes a licensed local partner collects it; **in this prototype that step is simulated**. The smart contracts handle the euro side: pricing, custody, accounting and payouts.

The project started as a single Portugal ↔ Angola corridor (v1, `EuroVault`). v2 (`CorridorVault`) generalises it to several currencies sharing one pool of euro liquidity.

> ⚠️ Testnet prototype built as a learning and portfolio project. Not audited. Not for real funds.

![Demo page](docs/demo-v2.jpg)

---

## The problem

The starting point was Angola:

- The kwanza is not freely convertible, and euros are scarce in Angola.
- Sending money from Angola to Portugal means bank fees plus a large FX markup. In early conversations with Angolan families in Lisbon, one reported paying **€40+ in fees per transfer**, on top of an unfavourable rate.
- Informal USDT/AOA P2P markets already exist, which shows the demand, but they are unregulated and risky.

## How it works

```
Customer pays 15,000 kz                           ← off-chain, simulated in this prototype
        │
        ▼
backend → CorridorVault.creditFromLocal("AOA", …)
        │   corridor AOA → its own RateOracle: 983.90 AOA/EUR
        │   gross 15.25 € − 1% margin (0.15 €) = 15.09 € balance in EURC
        ▼
EUR balance ──► payout()                → EURC to any wallet
            └─► transferBetweenUsers()  → another user (no margin, no tokens move)
```

Amounts are rounded for display; the contract works in EURC's 6 decimals.

## Deployed on Base Sepolia

### v2 (current)

| Contract | Address |
|---|---|
| CorridorVault | [`0x0735121B823E252FFC395093591f06182BF1Ca4c`](https://sepolia.basescan.org/address/0x0735121B823E252FFC395093591f06182BF1Ca4c#code) |
| RateOracle (AOA) | [`0x94B3846F17a9E9Ed22a2FF1D89311ecDd3ECd948`](https://sepolia.basescan.org/address/0x94B3846F17a9E9Ed22a2FF1D89311ecDd3ECd948#code) |
| RateOracle (UAH) | [`0xD4574697B5Cd4C83E0a73D6Cc12b3b8Fd84CfB19`](https://sepolia.basescan.org/address/0xD4574697B5Cd4C83E0a73D6Cc12b3b8Fd84CfB19#code) |
| RateOracle (CVE) | [`0x6EbE035D6dc2b0802d1C3C52Dea8A58DD9Ee0604`](https://sepolia.basescan.org/address/0x6EbE035D6dc2b0802d1C3C52Dea8A58DD9Ee0604#code) |
| RateOracle (XOF) | [`0x586453169A1638394F007A4A7BD6F7AEbCBD5E75`](https://sepolia.basescan.org/address/0x586453169A1638394F007A4A7BD6F7AEbCBD5E75#code) |
| EURC (Circle, testnet) | [`0x808456652fdb597867f38412077A9182bf77359F`](https://sepolia.basescan.org/address/0x808456652fdb597867f38412077A9182bf77359F) |

The five v2 contracts are source-verified (checked on Blockscout and Sourcify). The deployment took 11 transactions and ~2.75M gas in total, recorded in [`run-latest.json`](broadcast/DeployV2.s.sol/84532/run-latest.json). It funded the vault with 20 testnet EURC from Circle.

### Currencies

| Currency | Code | Local decimals | `scale` | Rate at deployment (per €1) | Max. change per update | Max. rate age |
|---|---|---|---|---|---|---|
| Angolan kwanza | AOA | 2 | 10¹² | 983.90 | 5% | 4 days |
| Ukrainian hryvnia | UAH | 2 | 10¹² | 48.0514 | 5% | 4 days |
| Cape Verdean escudo | CVE | 2 | 10¹² | 110.265 (fixed peg) | 0% | 365 days |
| West African CFA franc | XOF | 0 | 10¹⁴ | 655.957 (fixed peg) | 0% | 365 days |

Rates change after deployment: `corridors(currency)` returns each oracle's address, and `latestRate()` on that oracle returns the current rate.

### v1 (kwanza only)

| Contract | Address |
|---|---|
| EuroVault | [`0xaF01ae066ce87DB2cca972126E2371972a746C4f`](https://sepolia.basescan.org/address/0xaF01ae066ce87DB2cca972126E2371972a746C4f#code) |
| EurAoaOracle | [`0xB8dcA382cd3011551e0fce10e32c1d58d499E570`](https://sepolia.basescan.org/address/0xB8dcA382cd3011551e0fce10e32c1d58d499E570#code) |

## Contracts

| Contract | Responsibility |
|---|---|
| [`CorridorVault`](src/CorridorVault.sol) | v2. Custodial EURC vault with one corridor per currency (`oracle`, `scale`, `enabled`). Prices local payments, credits euro balances, applies the margin, pays out, and only credits what its free liquidity covers. |
| [`RateOracle`](src/RateOracle.sol) | v2. Publishes one rate against the euro (8 decimals). Only the updater can write. The maximum change per update and the maximum age are set at deployment. |
| [`EuroVault`](src/EuroVault.sol) | v1. The same vault for kwanzas only. |
| [`EurAoaOracle`](src/EurAoaOracle.sol) | v1. EUR/AOA rate, with a 5% cap per update and a 4-day maximum age. |
| [`MockEURC`](src/MockEURC.sol) | 6-decimal ERC-20 used in the local tests and by the v1 `Deploy.s.sol` script. |

## Stablecoin design notes

**Why EURC, and not USDT or USDC.** Recipients need euros. A euro stablecoin means a single FX conversion (local currency → euro, at top-up), instead of USD-denominated crypto cards that charge a second FX fee on every euro purchase. EURC is issued by Circle as an e-money token under MiCA, which matters for any EU-facing product; at the time of writing, USDT is not authorised under MiCA.

**Where the peg comes from.** Each EURC is meant to be backed 1:1 by euro reserves held by the issuer, and redeemable with Circle. The peg holds because large holders can mint and redeem at par, so any deviation is arbitraged away. That also means the peg is only as strong as the issuer's reserves and banking partners: USDC briefly lost its peg in March 2023 when part of its reserves was stuck at Silicon Valley Bank.

**Depeg risk is passed through, by design.** The vault accounts in EURC units, not in euros. If EURC traded at €0.97, customer balances would effectively be worth 3% less. A production system would need a treasury policy for this (for example, absorbing small deviations or pausing credits).

**A regulated stablecoin comes with issuer controls.** Circle's EURC is an upgradeable proxy contract, and the issuer can freeze addresses to comply with sanctions or court orders. This is visible even in gas costs: `approve` on EURC cost ~55k gas versus ~46k on the plain mock token, because every call is forwarded through the proxy. For a licensed business, this is a feature (compliance), but it is also a dependency: the vault's funds sit on a contract someone else controls.

**Liquidity is the real constraint.** Customers receive euros the moment their local payment is confirmed, so the euros must be pre-funded in the vault, while the local currency accumulates with the partner. In v2 all currencies draw on the same euro pool, so a large top-up in one leaves less for the others. The vault was funded with 20 EURC, so it only accepts small top-ups and rejects anything larger with `InsufficientLiquidity`. In production, this is the core business problem: netting opposite flows and rebalancing between partners.

**Why an L2.** A user's first credit uses ~143k gas in the local gas report. At the gas price paid during the v2 deployment (0.006 gwei), that is under a millionth of an ETH in execution fees. With a 1% margin, a 15,000 kz top-up earns about €0.15, so network costs must be negligible for the model to work.

**What stays off-chain, and why.** The local-currency leg, KYC/AML, licensing and regulatory reporting. The oracle rates are references, so in production they would come from the FX partner that actually executes each conversion.

## Design decisions

### New in v2

**One vault, many corridors.** Each currency is an entry in `corridors`, keyed by its code as `bytes32`. Adding a currency means deploying a `RateOracle` and calling `setCorridor`, not redeploying the vault. Balances are in EURC whatever the currency paid, so payouts and transfers did not need to change.

**Decimals are handled once.** `setCorridor` stores `scale = 10 ** (14 - decimals)`: 8 decimals of the rate plus 6 of EURC, minus those of the local currency. `quote` is then `localAmount * scale / rate` for every currency, including XOF, which has no cents. For AOA the formula is identical to v1, and a fuzz test checks that both contracts return the same quote.

**A disabled corridor never traps funds.** Switching a corridor off blocks new quotes and credits in that currency with `CorridorDisabled(currency)`. Payouts and transfers do not read corridors or oracles, so they keep working even if every corridor is off or a rate has expired.

**Floating and pegged currencies.** AOA and UAH accept changes of up to 5% per update and expire after 4 days. CVE and XOF are pegged to the euro, so their oracles accept no change at all; sending the same rate again is allowed, and renews the 365-day validity.

**One set of references.** A payment reference can only be used once across all currencies and operations.

### Kept from v1

**Solvency invariant.** `EURC held by the vault ≥ totalLiabilities` at all times. Credits only proceed if there is free liquidity, and the treasury can only withdraw what does not belong to customers. Fuzz tests check this after every step of random sequences of credits in all four currencies mixed with payouts.

**Convert on top-up, not on spend.** Once the local currency is paid in, the customer's balance is in euros and no longer depends on that currency's exchange rate.

**The contract computes, the backend reports.** The backend only says "user X paid Y in currency Z". The vault prices it with that corridor's oracle and margin, so a pricing bug in the backend cannot change the euro amount. The vault still trusts the operator on how much was paid.

**Idempotency.** Every credit, payout and transfer carries a unique reference. Retrying after a network error can never credit or pay twice. A reverted operation does not consume its reference.

**Slippage protection.** The user accepts a quoted amount (`minNet`). If the rate moves against them before execution, the credit reverts instead of silently paying less.

**Bounded margin.** `MAX_SPREAD_BPS = 500` is a `constant`: not even the operator can charge more than 5%.

**Oracle safety.** The oracles are custom contracts with a manual updater. A deviation cap limits the damage of a typo or a bad update; a staleness check stops the vault from converting at an outdated rate.

**Checks-effects-interactions.** State and events are updated before any external token call. Custom errors and an `onlyOperator` modifier keep the code cheaper and the access rules visible in every function signature.

## Tests

**96 Solidity tests**, all passing: 40 for v1 and 56 for v2. Seven of them are fuzz tests, which also pass with 10,000 runs each. The demo app has **168 Python tests**.

| Suite | Tests |
|---|---|
| `EurAoaOracle.t.sol` (v1) | 9 |
| `EuroVault.t.sol` (v1) | 31 |
| `RateOracle.t.sol` (v2) | 15 |
| `CorridorVault.t.sol` (v2) | 41 |
| `app/tests/` (Python) | 168 |

```bash
forge test
forge test --match-test testFuzz --fuzz-runs 10000
forge coverage
forge test --gas-report

cd app && python -m pytest         # needs: pip install pytest
```

| Area | What is tested |
|---|---|
| Oracles | access control, deviation up and down, staleness, zero rate, constructor values, renewing a pegged rate before and after it expires, events |
| Corridors | validation, missing and disabled corridors, payouts with every corridor off, one stale oracle not affecting the others |
| Credits | conversion maths, margin, liquidity limits, stale oracle propagation |
| Quotes | exact quote in each currency, AOA identical to v1, rate moving against / in favour of the user |
| Idempotency | reused references on credits and payouts and across currencies, empty refs, reverted credits not burning refs |
| Treasury | profit withdrawal, never touching customer funds |
| Transfers | balances, conservation of total liabilities, self-transfer |
| Events | credits, payouts, transfers, margin, corridor and rate changes |
| Fuzz | solvency over 32-step sequences of credits in four currencies and payouts; solvency after withdrawals; conservation on transfers; AOA parity with v1 |
| App | unit conversions and number formats per currency, liquidity limits, contract and network errors, page state |

### Gas (optimizer on, 200 runs)

`CorridorVault`, from `forge test --gas-report`. The median mostly reflects users who already have a balance; the maximum is close to a user's first credit, which writes new storage slots.

| Operation | Median gas | Max gas |
|---|---|---|
| `creditFromLocal` | ~75k | ~143k |
| `payout` | ~77k | ~95k |
| `transferBetweenUsers` | ~50k | ~76k |
| `setCorridor` | ~37k | ~94k |
| `quote` (view) | ~19k | ~19k, free off-chain |

For comparison, the maximum for a v1 `creditFromKwanza` is ~138k: reading the corridor and logging the currency add about 5k gas.

## Demo app (Reflex)

A read-only page in [`app/`](app/), written in Python with [Reflex](https://reflex.dev) and web3.py. It never holds a private key and never sends transactions.

- Pick a currency and quote any amount against the live vault: reference rate, margin and what the customer receives. XOF only accepts whole amounts.
- See the rate and how long ago it was updated. Pegged currencies are labelled as such.
- Compare the cost, in euros and as a percentage, with a traditional transfer, using configurable, illustrative assumptions.
- See the vault's live balance sheet: free liquidity, total owed to customers, fees collected and margin.
- Clear messages for an expired rate (`StaleRate`), a disabled corridor (`CorridorDisabled`), insufficient liquidity and RPC errors.

The page is in Portuguese. Oracle addresses are read from the vault, so only `VAULT_ADDRESS` needs to change to point it at another deployment.

```bash
python -m venv .venv
source .venv/Scripts/activate      # Windows / Git Bash
pip install reflex web3 python-dotenv
cd app
cp .env.example .env               # optional: the defaults already point to v2
reflex run                         # http://localhost:3000
```

## Smart contracts: run and deploy

Requires [Foundry](https://book.getfoundry.sh/).

```bash
git clone <this repo> --recurse-submodules
cd kz-eur-bridge
forge build
forge test
```

Deploy v2 to Base Sepolia with Circle's EURC. If the deployer holds testnet EURC (from [Circle's faucet](https://faucet.circle.com)), all of it is deposited as vault liquidity; if not, the deposit is skipped.

```bash
cp .env.example .env            # add your ETHERSCAN_API_KEY
cast wallet import deployer --interactive
set -a; source .env; set +a

# Current rates with 8 decimals, e.g. 983.90 → 98390000000. There are no defaults.
export AOA_RATE=<aoa-per-eur>
export UAH_RATE=<uah-per-eur>

forge script script/DeployV2.s.sol --rpc-url base_sepolia \
  --account deployer --sender <your-address> --broadcast --verify
```

Without `--broadcast`, the same command only simulates the deployment. The v1 scripts are still there: `DeployEURC.s.sol` (Circle's EURC) and `Deploy.s.sol` (mock token).

### Interact with `cast`

```bash
VAULT=0x0735121B823E252FFC395093591f06182BF1Ca4c
AOA=$(cast format-bytes32-string "AOA")

# Price 15,000 kz (free). Amounts are in the currency's smallest unit: 1500000 = 15,000.00 kz
cast call $VAULT "quote(bytes32,uint256)(uint256,uint256,uint256)" $AOA 1500000 --rpc-url base_sepolia

# Oracle, scale and status of a corridor
cast call $VAULT "corridors(bytes32)(address,uint256,bool)" $AOA --rpc-url base_sepolia

# Credit user 1 (operator only)
cast send $VAULT "creditFromLocal(bytes32,uint256,uint256,uint256,bytes32)" \
  $AOA 1 1500000 0 $(cast format-bytes32-string "REF-0001") \
  --rpc-url base_sepolia --account deployer

# Refresh the AOA rate (updater only; it expires after 4 days)
cast send 0x94B3846F17a9E9Ed22a2FF1D89311ecDd3ECd948 "updateRate(uint256)" <new-rate> \
  --rpc-url base_sepolia --account deployer
```

## Known limitations

- **Centralised trust.** A single operator key controls credits, payouts, the margin and the corridors, and each oracle has a single updater. In this deployment they are all the same address, and the contracts have no function to change it. Production would need role separation, multisig and timelocks.
- **The operator can replace an oracle at once.** `setCorridor` has no delay, and only checks that the oracle address is not zero.
- **The money-in step is simulated.** No payment provider is connected to any of the four currencies.
- **Custodial.** Users have no wallet; balances are internal accounting keyed by user ID.
- **No global pause switch.** Corridors can be disabled one by one, which stops credits but not payouts or transfers.
- **The deviation cap is per update, not per day.** A larger devaluation takes several updates, and nothing limits how often the updater can call. A pegged currency that changed its peg would need a new oracle.
- **User IDs are plain integers.** They should be hashed internal IDs so balances cannot be linked to people.
- **Manual rate updates.** On the testnet, `updateRate` is called by hand. If AOA or UAH is not refreshed within 4 days, quotes and credits in that currency stop until it is.
- **`totalFeesCollected` is stored on-chain**, costing ~5k gas per credit; it could be derived off-chain from events.

## Regulatory context

This section covers the Angolan corridor only; the rules for Ukraine, Cape Verde and the CFA franc countries have not been analysed.

The design assumes licensed partners on both sides: an e-money / payment institution in Portugal (MiCA-compliant EURC on the EU side) and a BNA-licensed bank or wallet in Angola for the kwanza leg, where every FX operation by a resident is subject to annual limits and reporting. Per-operation references and events make every movement traceable for that reporting; enforcing per-user annual limits on-chain is on the roadmap.

## Roadmap

- [x] Deploy with Circle's EURC instead of a mock token
- [x] Read-only demo page
- [x] Several currencies in one vault (v2)
- [ ] Global pause switch and role separation (operator, treasury, rate updater)
- [ ] Hashed user IDs
- [ ] Per-user annual limits mirroring BNA rules
- [ ] Foundry invariant tests, covering every operation
- [ ] Rate-updater service
- [ ] Outbound direction (euros → local currency) and netting of opposite flows
