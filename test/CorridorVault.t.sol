// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Test} from "forge-std/Test.sol";
import {CorridorVault} from "../src/CorridorVault.sol";
import {EurAoaOracle} from "../src/EurAoaOracle.sol";
import {EuroVault} from "../src/EuroVault.sol";
import {MockEURC} from "../src/MockEURC.sol";
import {RateOracle} from "../src/RateOracle.sol";

contract CorridorVaultTest is Test {
    MockEURC eurc;
    CorridorVault vault;
    EuroVault vaultV1;
    RateOracle aoaOracle;
    RateOracle uahOracle;
    RateOracle cveOracle;
    RateOracle xofOracle;

    address restaurant = makeAddr("restaurant");
    address attacker = makeAddr("attacker");
    address treasury = makeAddr("treasury");

    bytes32 constant AOA = "AOA";
    bytes32 constant UAH = "UAH";
    bytes32 constant CVE = "CVE";
    bytes32 constant XOF = "XOF";

    uint256 constant AOA_RATE = 106550000000;
    uint256 constant UAH_RATE = 5000000000; // 50 UAH/EUR, valor só para testes
    uint256 constant CVE_RATE = 11026500000; // 110,265 CVE/EUR
    uint256 constant XOF_RATE = 65595700000; // 655,957 XOF/EUR

    uint256 constant LIQUIDITY = 500e6;
    uint256 constant USER = 1;
    uint256 constant SON = 2;
    uint256 constant AOA_50K = 5000000;
    uint256 constant NET_50K = 46457062;
    uint256 constant FEE_50K = 469263;

    function setUp() public {
        eurc = new MockEURC();
        vault = new CorridorVault(address(eurc));
        vaultV1 = new EuroVault(address(new EurAoaOracle(AOA_RATE)), address(eurc));

        aoaOracle = new RateOracle(AOA_RATE, 500, 4 days);
        uahOracle = new RateOracle(UAH_RATE, 500, 4 days);
        cveOracle = new RateOracle(CVE_RATE, 0, 365 days);
        xofOracle = new RateOracle(XOF_RATE, 0, 365 days);

        vault.setCorridor(AOA, address(aoaOracle), 2, true);
        vault.setCorridor(UAH, address(uahOracle), 2, true);
        vault.setCorridor(CVE, address(cveOracle), 2, true);
        vault.setCorridor(XOF, address(xofOracle), 0, true);

        eurc.mint(address(this), LIQUIDITY);
        eurc.approve(address(vault), LIQUIDITY);
        vault.depositLiquidity(LIQUIDITY);
    }

    function _assertSolvent() internal view {
        assertGe(eurc.balanceOf(address(vault)), vault.totalLiabilities());
    }

    // ---------- Corredores ----------

    function test_SetCorridorStoresValues() public view {
        (, uint256 aoaScale, bool aoaEnabled) = vault.corridors(AOA);
        assertEq(aoaScale, 1e12);
        assertTrue(aoaEnabled);

        (, uint256 xofScale,) = vault.corridors(XOF);
        assertEq(xofScale, 1e14);
    }

    function test_SetCorridorAcceptsMaxDecimals() public {
        vault.setCorridor("MAX", address(aoaOracle), 14, true);
        (, uint256 scale,) = vault.corridors("MAX");
        assertEq(scale, 1);
    }

    function test_RevertWhen_CurrencyIsEmpty() public {
        vm.expectRevert(CorridorVault.EmptyCurrency.selector);
        vault.setCorridor(bytes32(0), address(aoaOracle), 2, true);
    }

    function test_RevertWhen_OracleIsZero() public {
        vm.expectRevert(CorridorVault.InvalidAddress.selector);
        vault.setCorridor(AOA, address(0), 2, true);
    }

    function test_RevertWhen_DecimalsTooHigh() public {
        vm.expectRevert(abi.encodeWithSelector(CorridorVault.DecimalsTooHigh.selector, 15));
        vault.setCorridor(AOA, address(aoaOracle), 15, true);
    }

    function test_RevertWhen_AttackerSetsCorridor() public {
        vm.prank(attacker);
        vm.expectRevert(CorridorVault.NotAuthorized.selector);
        vault.setCorridor(AOA, address(aoaOracle), 2, true);
    }

    function test_RevertWhen_CorridorDoesNotExist() public {
        vm.expectRevert(abi.encodeWithSelector(CorridorVault.CorridorDisabled.selector, bytes32("USD")));
        vault.quote("USD", 100);

        vm.expectRevert(abi.encodeWithSelector(CorridorVault.CorridorDisabled.selector, bytes32("USD")));
        vault.creditFromLocal("USD", USER, 100, 0, "REF-1");
    }

    function test_RevertWhen_CorridorIsDisabled() public {
        vault.setCorridor(AOA, address(aoaOracle), 2, false);

        vm.expectRevert(abi.encodeWithSelector(CorridorVault.CorridorDisabled.selector, AOA));
        vault.quote(AOA, AOA_50K);

        vm.expectRevert(abi.encodeWithSelector(CorridorVault.CorridorDisabled.selector, AOA));
        vault.creditFromLocal(AOA, USER, AOA_50K, 0, "MCX-0001");
    }

    function test_DisabledCorridorDoesNotBurnRefAndCanBeReenabled() public {
        vault.setCorridor(AOA, address(aoaOracle), 2, false);
        vm.expectRevert(abi.encodeWithSelector(CorridorVault.CorridorDisabled.selector, AOA));
        vault.creditFromLocal(AOA, USER, AOA_50K, 0, "MCX-0001");

        vault.setCorridor(AOA, address(aoaOracle), 2, true);
        vault.creditFromLocal(AOA, USER, AOA_50K, 0, "MCX-0001");
        assertEq(vault.balanceOf(USER), NET_50K);
    }

    function test_DisabledCorridorDoesNotAffectOthers() public {
        vault.setCorridor(AOA, address(aoaOracle), 2, false);
        vault.creditFromLocal(CVE, USER, 1102650, 0, "CVE-0001");
        assertEq(vault.balanceOf(USER), 99e6);
    }

    function test_FundsMoveWithAllCorridorsDisabled() public {
        vault.creditFromLocal(AOA, USER, AOA_50K, 0, "MCX-0001");

        vault.setCorridor(AOA, address(aoaOracle), 2, false);
        vault.setCorridor(UAH, address(uahOracle), 2, false);
        vault.setCorridor(CVE, address(cveOracle), 2, false);
        vault.setCorridor(XOF, address(xofOracle), 0, false);

        vault.transferBetweenUsers(USER, SON, 10e6, "P2P-0001");
        vault.payout(USER, NET_50K - 10e6, restaurant, "PAY-0001");
        vault.payout(SON, 10e6, restaurant, "PAY-0002");

        assertEq(eurc.balanceOf(restaurant), NET_50K);
        assertEq(vault.totalLiabilities(), 0);
    }

    function test_PayoutWorksWithStaleOracle() public {
        vault.creditFromLocal(AOA, USER, AOA_50K, 0, "MCX-0001");
        vm.warp(block.timestamp + 4 days + 1);

        vault.payout(USER, NET_50K, restaurant, "PAY-0001");
        assertEq(eurc.balanceOf(restaurant), NET_50K);
    }

    // ---------- Cotação por moeda ----------

    function test_QuoteAoa() public view {
        (uint256 gross, uint256 fee, uint256 net) = vault.quote(AOA, AOA_50K);
        assertEq(gross, NET_50K + FEE_50K);
        assertEq(fee, FEE_50K);
        assertEq(net, NET_50K);
    }

    function test_QuoteUah() public view {
        // 5.000,00 UAH a 50 = 100 EUR
        (uint256 gross, uint256 fee, uint256 net) = vault.quote(UAH, 500000);
        assertEq(gross, 100e6);
        assertEq(fee, 1e6);
        assertEq(net, 99e6);
    }

    function test_QuoteCve() public view {
        // 11.026,50 CVE a 110,265 = 100 EUR
        (uint256 gross, uint256 fee, uint256 net) = vault.quote(CVE, 1102650);
        assertEq(gross, 100e6);
        assertEq(fee, 1e6);
        assertEq(net, 99e6);
    }

    function test_QuoteXof() public view {
        // 655.957 XOF (sem casas decimais) a 655,957 = 1.000 EUR
        (uint256 gross, uint256 fee, uint256 net) = vault.quote(XOF, 655957);
        assertEq(gross, 1000e6);
        assertEq(fee, 10e6);
        assertEq(net, 990e6);
    }

    function testFuzz_AoaQuoteMatchesV1(uint256 aoaCents, uint256 rate, uint256 spread) public {
        aoaCents = bound(aoaCents, 0, 1e30);
        rate = bound(rate, 1, 1e20);
        spread = bound(spread, 0, 500);

        EuroVault v1 = new EuroVault(address(new EurAoaOracle(rate)), address(eurc));
        v1.setSpread(spread);
        vault.setCorridor(AOA, address(new RateOracle(rate, 500, 4 days)), 2, true);
        vault.setSpread(spread);

        (uint256 gross1, uint256 fee1, uint256 net1) = v1.quote(aoaCents);
        (uint256 gross2, uint256 fee2, uint256 net2) = vault.quote(AOA, aoaCents);
        assertEq(gross2, gross1);
        assertEq(fee2, fee1);
        assertEq(net2, net1);
    }

    function test_AoaQuoteMatchesV1AtDeployedRate() public view {
        (uint256 gross1, uint256 fee1, uint256 net1) = vaultV1.quote(AOA_50K);
        (uint256 gross2, uint256 fee2, uint256 net2) = vault.quote(AOA, AOA_50K);
        assertEq(gross2, gross1);
        assertEq(fee2, fee1);
        assertEq(net2, net1);
    }

    // ---------- Crédito ----------

    function test_CreditsInSeveralCurrenciesShareOneBalance() public {
        vault.creditFromLocal(AOA, USER, AOA_50K, 0, "MCX-0001");
        vault.creditFromLocal(UAH, USER, 500000, 0, "UAH-0001");
        vault.creditFromLocal(CVE, USER, 1102650, 0, "CVE-0001");
        vault.creditFromLocal(XOF, USER, 65596, 0, "XOF-0001");

        (,, uint256 xofNet) = vault.quote(XOF, 65596);
        uint256 total = NET_50K + 99e6 + 99e6 + xofNet;
        assertEq(vault.balanceOf(USER), total);
        assertEq(vault.totalLiabilities(), total);
        assertEq(vault.availableLiquidity(), LIQUIDITY - total);
    }

    function test_CreditCollectsFee() public {
        vault.creditFromLocal(AOA, USER, AOA_50K, 0, "MCX-0001");
        assertEq(vault.totalFeesCollected(), FEE_50K);
    }

    function test_RevertWhen_InsufficientLiquidity() public {
        (,, uint256 net) = vault.quote(XOF, 655957);

        vm.expectRevert(abi.encodeWithSelector(CorridorVault.InsufficientLiquidity.selector, LIQUIDITY, net));
        vault.creditFromLocal(XOF, USER, 655957, 0, "XOF-BIG");
    }

    function test_RevertWhen_AttackerCredits() public {
        vm.prank(attacker);
        vm.expectRevert(CorridorVault.NotAuthorized.selector);
        vault.creditFromLocal(AOA, USER, AOA_50K, 0, "MCX-0001");
    }

    function test_StaleOracleOnlyBlocksItsCorridor() public {
        uint256 lastUpdate = aoaOracle.updatedAt();
        vm.warp(block.timestamp + 4 days + 1);

        vm.expectRevert(abi.encodeWithSelector(RateOracle.StaleRate.selector, lastUpdate, 4 days));
        vault.creditFromLocal(AOA, USER, AOA_50K, 0, "MCX-0001");

        vault.creditFromLocal(CVE, USER, 1102650, 0, "CVE-0001");
        assertEq(vault.balanceOf(USER), 99e6);
    }

    function test_RevertWhen_RateMovesAgainstUser() public {
        (,, uint256 quoted) = vault.quote(AOA, AOA_50K);

        aoaOracle.updateRate(AOA_RATE * 103 / 100);
        (,, uint256 netAfter) = vault.quote(AOA, AOA_50K);

        vm.expectRevert(abi.encodeWithSelector(CorridorVault.Slippage.selector, netAfter, quoted));
        vault.creditFromLocal(AOA, USER, AOA_50K, quoted, "MCX-0001");
    }

    function test_CreditWithExactQuote() public {
        (,, uint256 quoted) = vault.quote(AOA, AOA_50K);
        vault.creditFromLocal(AOA, USER, AOA_50K, quoted, "MCX-0001");
        assertEq(vault.balanceOf(USER), quoted);
    }

    // ---------- Referências únicas ----------

    function test_RevertWhen_RefReusedAcrossCurrencies() public {
        vault.creditFromLocal(AOA, USER, AOA_50K, 0, "REF-0001");

        vm.expectRevert(abi.encodeWithSelector(CorridorVault.RefAlreadyProcessed.selector, bytes32("REF-0001")));
        vault.creditFromLocal(CVE, USER, 1102650, 0, "REF-0001");
    }

    function test_RevertWhen_PayoutRefReused() public {
        vault.creditFromLocal(AOA, USER, AOA_50K, 0, "MCX-0001");
        vault.payout(USER, 10e6, restaurant, "PAY-0001");

        vm.expectRevert(abi.encodeWithSelector(CorridorVault.RefAlreadyProcessed.selector, bytes32("PAY-0001")));
        vault.payout(USER, 10e6, restaurant, "PAY-0001");
    }

    function test_RevertWhen_RefIsEmpty() public {
        vm.expectRevert(CorridorVault.InvalidRef.selector);
        vault.creditFromLocal(AOA, USER, AOA_50K, 0, bytes32(0));
    }

    // ---------- Pagamentos e transferências ----------

    function test_RevertWhen_PayoutExceedsBalance() public {
        vault.creditFromLocal(AOA, USER, AOA_50K, 0, "MCX-0001");

        vm.expectRevert(abi.encodeWithSelector(CorridorVault.InsufficientBalance.selector, NET_50K, 100e6));
        vault.payout(USER, 100e6, restaurant, "PAY-0001");
    }

    function test_RevertWhen_AttackerPaysOut() public {
        vault.creditFromLocal(AOA, USER, AOA_50K, 0, "MCX-0001");

        vm.prank(attacker);
        vm.expectRevert(CorridorVault.NotAuthorized.selector);
        vault.payout(USER, 1, attacker, "PAY-0001");
    }

    function test_TransferBetweenUsers() public {
        vault.creditFromLocal(AOA, USER, AOA_50K, 0, "MCX-0001");
        vault.transferBetweenUsers(USER, SON, 20e6, "P2P-0001");

        assertEq(vault.balanceOf(USER), NET_50K - 20e6);
        assertEq(vault.balanceOf(SON), 20e6);
        assertEq(vault.totalLiabilities(), NET_50K);
        assertEq(eurc.balanceOf(address(vault)), LIQUIDITY);
    }

    function test_RevertWhen_AttackerTransfers() public {
        vm.prank(attacker);
        vm.expectRevert(CorridorVault.NotAuthorized.selector);
        vault.transferBetweenUsers(USER, SON, 1, "P2P-0001");
    }

    function test_RevertWhen_TransferToSelf() public {
        vm.expectRevert(CorridorVault.SameUser.selector);
        vault.transferBetweenUsers(USER, USER, 10e6, "P2P-0001");
    }

    // ---------- Liquidez e margem ----------

    function test_WithdrawProfits() public {
        vault.creditFromLocal(AOA, USER, AOA_50K, 0, "MCX-0001");
        uint256 available = vault.availableLiquidity();

        vault.withdrawLiquidity(treasury, available);

        assertEq(eurc.balanceOf(treasury), available);
        assertEq(eurc.balanceOf(address(vault)), vault.totalLiabilities());
    }

    function test_RevertWhen_WithdrawTouchesCustomerFunds() public {
        vault.creditFromLocal(AOA, USER, AOA_50K, 0, "MCX-0001");
        uint256 available = vault.availableLiquidity();

        vm.expectRevert(abi.encodeWithSelector(CorridorVault.InsufficientLiquidity.selector, available, available + 1));
        vault.withdrawLiquidity(treasury, available + 1);
    }

    function test_RevertWhen_AttackerWithdraws() public {
        vm.prank(attacker);
        vm.expectRevert(CorridorVault.NotAuthorized.selector);
        vault.withdrawLiquidity(attacker, 1);
    }

    function test_RevertWhen_SpreadTooHigh() public {
        vm.expectRevert(abi.encodeWithSelector(CorridorVault.SpreadTooHigh.selector, 501));
        vault.setSpread(501);
    }

    function test_RevertWhen_AttackerSetsSpread() public {
        vm.prank(attacker);
        vm.expectRevert(CorridorVault.NotAuthorized.selector);
        vault.setSpread(500);
    }

    // ---------- Eventos ----------

    function test_EmitsCurrencyCredited() public {
        vm.expectEmit(address(vault));
        emit CorridorVault.CurrencyCredited(
            USER, bytes32("MCX-0001"), AOA, AOA_50K, NET_50K + FEE_50K, FEE_50K, NET_50K
        );

        vault.creditFromLocal(AOA, USER, AOA_50K, 0, "MCX-0001");
    }

    function test_EmitsCorridorSet() public {
        vm.expectEmit(address(vault));
        emit CorridorVault.CorridorSet(XOF, address(xofOracle), 1e14, false);

        vault.setCorridor(XOF, address(xofOracle), 0, false);
    }

    // ---------- Fuzz ----------

    /// Sequência aleatória de 32 operações: créditos nas 4 moedas (3/4) e payouts (1/4), com 3 clientes.
    function testFuzz_MixedCreditsAndPayoutsKeepVaultSolvent(uint256 seed) public {
        bytes32[4] memory currencies = [AOA, UAH, CVE, XOF];
        uint256 liabilities;
        uint256 paidOut;

        for (uint256 i = 0; i < 32; i++) {
            uint256 r = uint256(keccak256(abi.encode(seed, i)));
            uint256 user = (r >> 8) % 3;
            bytes32 ref = bytes32(i + 1);

            if (r % 4 == 0) {
                uint256 amount = bound(r >> 16, 0, vault.balanceOf(user));
                vault.payout(user, amount, restaurant, ref);
                liabilities -= amount;
                paidOut += amount;
            } else {
                bytes32 currency = currencies[(r >> 12) % 4];
                // Até ~200 EUR por crédito, para esgotar por vezes os 500 EUR de liquidez.
                (uint256 grossPerMillion,,) = vault.quote(currency, 1e6);
                uint256 localAmount = bound(r >> 16, 1, 200e6 * 1e6 / grossPerMillion);
                (,, uint256 net) = vault.quote(currency, localAmount);
                uint256 available = vault.availableLiquidity();

                if (net > available) {
                    vm.expectRevert(
                        abi.encodeWithSelector(CorridorVault.InsufficientLiquidity.selector, available, net)
                    );
                } else {
                    liabilities += net;
                }
                vault.creditFromLocal(currency, user, localAmount, net, ref);
            }

            _assertSolvent();
            assertEq(vault.totalLiabilities(), liabilities);
            assertEq(vault.balanceOf(0) + vault.balanceOf(1) + vault.balanceOf(2), liabilities);
        }

        assertEq(eurc.balanceOf(restaurant), paidOut);
        assertEq(eurc.balanceOf(address(vault)), LIQUIDITY - paidOut);
    }
}
