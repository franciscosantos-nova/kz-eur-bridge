// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Test} from "forge-std/Test.sol";
import {RateOracle} from "../src/RateOracle.sol";

contract RateOracleTest is Test {
    RateOracle oracle;
    RateOracle fixedOracle;
    address attacker = makeAddr("attacker");

    uint256 constant RATE = 106550000000;
    uint256 constant FIXED_RATE = 11026500000; // 110,265 CVE/EUR

    function setUp() public {
        oracle = new RateOracle(RATE, 500, 4 days);
        fixedOracle = new RateOracle(FIXED_RATE, 0, 365 days);
    }

    // ---------- Construtor ----------

    function test_ConstructorStoresValues() public view {
        assertEq(oracle.latestRate(), RATE);
        assertEq(oracle.maxDeviationBps(), 500);
        assertEq(oracle.maxAge(), 4 days);
        assertEq(oracle.updater(), address(this));
        assertEq(oracle.updatedAt(), block.timestamp);

        assertEq(fixedOracle.latestRate(), FIXED_RATE);
        assertEq(fixedOracle.maxDeviationBps(), 0);
        assertEq(fixedOracle.maxAge(), 365 days);
    }

    function testFuzz_ConstructorStoresValues(uint256 rate, uint256 deviationBps, uint256 age) public {
        rate = bound(rate, 1, type(uint256).max);
        age = bound(age, 0, 3650 days);
        RateOracle o = new RateOracle(rate, deviationBps, age);

        assertEq(o.latestRate(), rate);
        assertEq(o.maxDeviationBps(), deviationBps);
        assertEq(o.maxAge(), age);
    }

    function test_RevertWhen_InitialRateIsZero() public {
        vm.expectRevert(RateOracle.RateCannotBeZero.selector);
        new RateOracle(0, 500, 4 days);
    }

    // ---------- Atualização ----------

    function test_UpdateWithinDeviation() public {
        uint256 newRate = RATE * 103 / 100;
        oracle.updateRate(newRate);
        assertEq(oracle.latestRate(), newRate);
    }

    function test_UpdateDownwards() public {
        uint256 newRate = RATE * 97 / 100;
        oracle.updateRate(newRate);
        assertEq(oracle.latestRate(), newRate);
    }

    function test_UpdateAtExactDeviationLimit() public {
        uint256 newRate = RATE * 105 / 100;
        oracle.updateRate(newRate);
        assertEq(oracle.latestRate(), newRate);

        vm.expectRevert(abi.encodeWithSelector(RateOracle.DeviationTooHigh.selector, newRate, newRate * 105 / 100 + 1));
        oracle.updateRate(newRate * 105 / 100 + 1);
    }

    function test_RevertWhen_AttackerUpdates() public {
        vm.prank(attacker);
        vm.expectRevert(RateOracle.NotAuthorized.selector);
        oracle.updateRate(RATE);
    }

    function test_RevertWhen_DeviationTooHigh() public {
        uint256 newRate = RATE * 110 / 100;
        vm.expectRevert(abi.encodeWithSelector(RateOracle.DeviationTooHigh.selector, RATE, newRate));
        oracle.updateRate(newRate);
    }

    function test_RevertWhen_DropTooHigh() public {
        uint256 newRate = RATE * 90 / 100;
        vm.expectRevert(abi.encodeWithSelector(RateOracle.DeviationTooHigh.selector, RATE, newRate));
        oracle.updateRate(newRate);
    }

    function test_EmitsRateUpdated() public {
        uint256 newRate = RATE * 103 / 100;

        vm.expectEmit(address(oracle));
        emit RateOracle.RateUpdated(RATE, newRate, block.timestamp);

        oracle.updateRate(newRate);
    }

    // ---------- Validade ----------

    function test_RateIsValidAtExactMaxAge() public {
        vm.warp(oracle.updatedAt() + 4 days);
        assertEq(oracle.latestRate(), RATE);
    }

    function test_RevertWhen_RateIsStale() public {
        uint256 lastUpdate = oracle.updatedAt();
        vm.warp(lastUpdate + 4 days + 1);

        vm.expectRevert(abi.encodeWithSelector(RateOracle.StaleRate.selector, lastUpdate, 4 days));
        oracle.latestRate();
    }

    // ---------- Câmbio fixo ----------

    function test_RevertWhen_FixedRateChanges() public {
        vm.expectRevert(abi.encodeWithSelector(RateOracle.DeviationTooHigh.selector, FIXED_RATE, FIXED_RATE + 1));
        fixedOracle.updateRate(FIXED_RATE + 1);

        vm.expectRevert(abi.encodeWithSelector(RateOracle.DeviationTooHigh.selector, FIXED_RATE, FIXED_RATE - 1));
        fixedOracle.updateRate(FIXED_RATE - 1);
    }

    function test_FixedRateRenewsBeforeExpiry() public {
        uint256 renewedAt = fixedOracle.updatedAt() + 300 days;
        vm.warp(renewedAt);
        fixedOracle.updateRate(FIXED_RATE);
        assertEq(fixedOracle.updatedAt(), renewedAt);

        vm.warp(renewedAt + 365 days);
        assertEq(fixedOracle.latestRate(), FIXED_RATE);
    }

    function test_FixedRateRenewsAfterExpiry() public {
        uint256 lastUpdate = fixedOracle.updatedAt();
        uint256 renewedAt = lastUpdate + 365 days + 1;
        vm.warp(renewedAt);

        vm.expectRevert(abi.encodeWithSelector(RateOracle.StaleRate.selector, lastUpdate, 365 days));
        fixedOracle.latestRate();

        fixedOracle.updateRate(FIXED_RATE);
        assertEq(fixedOracle.updatedAt(), renewedAt);
        assertEq(fixedOracle.latestRate(), FIXED_RATE);
    }
}
