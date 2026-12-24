// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Script, console} from "forge-std/Script.sol";
import {IERC20} from "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import {CorridorVault} from "../src/CorridorVault.sol";
import {RateOracle} from "../src/RateOracle.sol";

/// Requer AOA_RATE e UAH_RATE no ambiente, com 8 casas decimais (ex.: 1065,50 = 106550000000).
contract DeployV2 is Script {
    // EURC oficial da Circle na Base Sepolia
    address constant EURC = 0x808456652fdb597867f38412077A9182bf77359F;

    uint256 constant CVE_RATE = 11026500000; // 110,265 CVE/EUR (câmbio fixo)
    uint256 constant XOF_RATE = 65595700000; // 655,957 XOF/EUR (câmbio fixo)

    function run() external {
        uint256 aoaRate = vm.envUint("AOA_RATE");
        uint256 uahRate = vm.envUint("UAH_RATE");
        uint256 liquidity = IERC20(EURC).balanceOf(msg.sender);

        vm.startBroadcast();

        RateOracle aoaOracle = new RateOracle(aoaRate, 500, 4 days);
        RateOracle uahOracle = new RateOracle(uahRate, 500, 4 days);
        RateOracle cveOracle = new RateOracle(CVE_RATE, 0, 365 days);
        RateOracle xofOracle = new RateOracle(XOF_RATE, 0, 365 days);

        CorridorVault vault = new CorridorVault(EURC);
        vault.setCorridor("AOA", address(aoaOracle), 2, true);
        vault.setCorridor("UAH", address(uahOracle), 2, true);
        vault.setCorridor("CVE", address(cveOracle), 2, true);
        vault.setCorridor("XOF", address(xofOracle), 0, true);

        if (liquidity > 0) {
            IERC20(EURC).approve(address(vault), liquidity);
            vault.depositLiquidity(liquidity);
        }

        vm.stopBroadcast();

        console.log("EURC (Circle):", EURC);
        console.log("Oraculo AOA:  ", address(aoaOracle));
        console.log("Oraculo UAH:  ", address(uahOracle));
        console.log("Oraculo CVE:  ", address(cveOracle));
        console.log("Oraculo XOF:  ", address(xofOracle));
        console.log("CorridorVault:", address(vault));
        if (liquidity > 0) {
            console.log("Liquidez:     ", liquidity);
        } else {
            console.log("Sem EURC no deployer: deposito de liquidez saltado");
        }
    }
}
