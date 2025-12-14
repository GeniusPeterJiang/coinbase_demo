from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Tuple

from eth_account import Account
from eth_account.signers.local import LocalAccount
from web3 import Web3


USDC_EIP3009_ABI = [
    {
        "inputs": [
            {"internalType": "address", "name": "from", "type": "address"},
            {"internalType": "address", "name": "to", "type": "address"},
            {"internalType": "uint256", "name": "value", "type": "uint256"},
            {"internalType": "uint256", "name": "validAfter", "type": "uint256"},
            {"internalType": "uint256", "name": "validBefore", "type": "uint256"},
            {"internalType": "bytes32", "name": "nonce", "type": "bytes32"},
            {"internalType": "uint8", "name": "v", "type": "uint8"},
            {"internalType": "bytes32", "name": "r", "type": "bytes32"},
            {"internalType": "bytes32", "name": "s", "type": "bytes32"},
        ],
        "name": "transferWithAuthorization",
        "outputs": [],
        "stateMutability": "nonpayable",
        "type": "function",
    }
]


def _split_signature(sig_hex: str) -> Tuple[int, bytes, bytes]:
    """
    Split a 65-byte secp256k1 signature into v, r, s.
    Expects a 0x-prefixed hex string.
    """
    sig = bytes.fromhex(sig_hex[2:] if sig_hex.startswith("0x") else sig_hex)
    if len(sig) != 65:
        raise ValueError(f"Expected 65-byte signature, got {len(sig)} bytes")
    r = sig[0:32]
    s = sig[32:64]
    v = sig[64]
    # Normalize v (ethers typically returns 27/28; some libs return 0/1)
    if v in (0, 1):
        v += 27
    return v, r, s


@dataclass(frozen=True)
class Facilitator:
    w3: Web3
    account: LocalAccount

    @property
    def address(self) -> str:
        return self.account.address


def load_facilitator(rpc_url: str, private_key: str) -> Facilitator:
    w3 = Web3(Web3.HTTPProvider(rpc_url))
    if not w3.is_connected():
        raise RuntimeError("Unable to connect to RPC. Check BASE_SEPOLIA_RPC_URL.")
    acct: LocalAccount = Account.from_key(private_key)  # type: ignore[assignment]
    return Facilitator(w3=w3, account=acct)


def settle_transfer_with_authorization(
    facilitator: Facilitator,
    usdc_address: str,
    *,
    payer_from: str,
    pay_to: str,
    value: int,
    valid_after: int,
    valid_before: int,
    nonce_hex: str,
    signature_hex: str,
    gas_limit: int | None = None,
) -> str:
    """
    Submits the EIP-3009 transferWithAuthorization onchain using the facilitator account.
    Returns the transaction hash (0x...).
    """
    contract = facilitator.w3.eth.contract(
        address=Web3.to_checksum_address(usdc_address),
        abi=USDC_EIP3009_ABI,
    )

    v, r, s = _split_signature(signature_hex)
    nonce_bytes32 = Web3.to_bytes(hexstr=nonce_hex)
    if len(nonce_bytes32) != 32:
        raise ValueError("nonce must be 32 bytes (0x + 64 hex chars)")

    fn = contract.functions.transferWithAuthorization(
        Web3.to_checksum_address(payer_from),
        Web3.to_checksum_address(pay_to),
        int(value),
        int(valid_after),
        int(valid_before),
        nonce_bytes32,
        int(v),
        r,
        s,
    )

    tx: dict = fn.build_transaction(
        {
            "from": facilitator.address,
            "nonce": facilitator.w3.eth.get_transaction_count(facilitator.address),
        }
    )
    # Keep fees explicit if available; otherwise rely on node defaults.
    try:
        tx.setdefault("chainId", facilitator.w3.eth.chain_id)
    except Exception:
        pass

    if gas_limit is None:
        try:
            estimated = facilitator.w3.eth.estimate_gas(tx)
            gas_limit = int(estimated * 1.25)
        except Exception:
            gas_limit = 250_000
    tx["gas"] = gas_limit

    # base-sepolia supports EIP-1559; let node suggest.
    if "maxFeePerGas" not in tx or "maxPriorityFeePerGas" not in tx:
        try:
            fee = facilitator.w3.eth.fee_history(1, "latest")
            # Very conservative defaults if fee_history succeeds but is sparse.
            base_fee = int(fee["baseFeePerGas"][-1]) if "baseFeePerGas" in fee else facilitator.w3.to_wei(0.01, "gwei")
            tx["maxPriorityFeePerGas"] = facilitator.w3.to_wei(0.01, "gwei")
            tx["maxFeePerGas"] = base_fee + tx["maxPriorityFeePerGas"] * 2
        except Exception:
            # Let provider fill it in (may work on some RPCs)
            pass

    signed = facilitator.account.sign_transaction(tx)
    tx_hash = facilitator.w3.eth.send_raw_transaction(signed.raw_transaction)
    return tx_hash.hex()


def env_or_raise(name: str) -> str:
    val = os.getenv(name)
    if not val:
        raise RuntimeError(f"Missing env var {name}")
    return val


