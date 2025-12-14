from __future__ import annotations

import json
import os
import secrets
import sys
import time
from pathlib import Path
from typing import Any, Optional

import httpx
from dotenv import load_dotenv
from strands import Agent, tool
from strands.models.bedrock import BedrockModel

from .x402_codec import b64decode_json, b64encode_json
from .x402_constants import BASE_SEPOLIA_USDC, USDC_0_01, X402_VERSION


load_dotenv()


BACKEND_BASE_URL = os.getenv("BACKEND_BASE_URL", "http://localhost:8000")
PAID_IMAGE_URL = os.getenv("PAID_IMAGE_URL", f"{BACKEND_BASE_URL}/x402/image")


def _now_unix() -> int:
    return int(time.time())


def _ensure_dir(p: Path) -> None:
    p.mkdir(parents=True, exist_ok=True)


def _bridge_status(client: httpx.Client) -> dict[str, Any]:
    r = client.get(f"{BACKEND_BASE_URL}/bridge/status", timeout=10)
    r.raise_for_status()
    return r.json()


def _bridge_sign_eip3009(
    client: httpx.Client,
    *,
    chain_id: int,
    usdc_address: str,
    domain_name: str,
    domain_version: str,
    from_address: str,
    to_address: str,
    value: str,
    valid_after: str,
    valid_before: str,
    nonce: str,
) -> dict[str, Any]:
    r = client.post(
        f"{BACKEND_BASE_URL}/bridge/sign-eip3009",
        json={
            "chainId": chain_id,
            "usdcAddress": usdc_address,
            "domainName": domain_name,
            "domainVersion": domain_version,
            "fromAddress": from_address,
            "toAddress": to_address,
            "value": value,
            "validAfter": valid_after,
            "validBefore": valid_before,
            "nonce": nonce,
        },
        timeout=60,
    )
    r.raise_for_status()
    return r.json()


@tool
def wallet_status() -> str:
    """
    Returns whether the user's Embedded Wallet is connected (via the local web UI bridge),
    and what the wallet address is.
    """
    with httpx.Client() as client:
        status = _bridge_status(client)
    return json.dumps(status, indent=2)


@tool
def get_image(save_as: str = "downloads/paid_image.svg") -> str:
    """
    Fetch a paid image from the mock x402 endpoint. If the server returns 402 Payment Required,
    this tool will request an EIP-3009 signature from the user's Embedded Wallet (via the local web UI),
    send PAYMENT-SIGNATURE, and then download the image.

    Args:
      save_as: Path to save the image to (default: downloads/paid_image.svg)
    """
    save_path = Path(save_as)
    _ensure_dir(save_path.parent)

    with httpx.Client(follow_redirects=True) as client:
        # 1) Attempt without payment.
        r1 = client.get(PAID_IMAGE_URL, timeout=30)
        if r1.status_code != 402:
            r1.raise_for_status()
            save_path.write_bytes(r1.content)
            return f"Saved image to {save_path.resolve()}"

        pr_b64 = r1.headers.get("PAYMENT-REQUIRED")
        if not pr_b64:
            raise RuntimeError("Server returned 402 but no PAYMENT-REQUIRED header was present.")

        payment_required = b64decode_json(pr_b64)
        accepts = payment_required.get("accepts") or []
        if not accepts:
            raise RuntimeError("PAYMENT-REQUIRED.accepts was empty.")
        req = accepts[0]

        # 2) Ensure wallet is connected.
        status = _bridge_status(client)
        if not status.get("connected") or not status.get("address"):
            raise RuntimeError(
                "No wallet connected. Start the web UI, log in, then retry.\n"
                "Web UI default: http://localhost:5173"
            )
        wallet_addr = status["address"]

        # 3) Build EIP-3009 authorization parameters (valid for maxTimeoutSeconds).
        max_timeout = int(req.get("maxTimeoutSeconds") or 60)
        valid_after = _now_unix()
        valid_before = valid_after + max_timeout
        nonce = "0x" + secrets.token_hex(32)

        # For this demo we assume Base Sepolia (84532) + USDC (EIP-3009 domain: USDC / 2).
        # These match the x402 exact-EVM scheme doc examples.
        chain_id = 84532
        usdc_address = req.get("asset") or BASE_SEPOLIA_USDC
        pay_to = req.get("payTo")
        amount = req.get("amount") or USDC_0_01
        domain_name = (req.get("extra") or {}).get("name") or "USDC"
        domain_version = (req.get("extra") or {}).get("version") or "2"

        sign_result = _bridge_sign_eip3009(
            client,
            chain_id=chain_id,
            usdc_address=usdc_address,
            domain_name=domain_name,
            domain_version=domain_version,
            from_address=wallet_addr,
            to_address=pay_to,
            value=amount,
            valid_after=str(valid_after),
            valid_before=str(valid_before),
            nonce=nonce,
        )

        # 4) Create PaymentPayload (x402 v2) and retry with PAYMENT-SIGNATURE.
        resource = payment_required.get("resource") or {"url": PAID_IMAGE_URL, "description": "Paid image", "mimeType": "image/svg+xml"}
        payment_payload = {
            "x402Version": X402_VERSION,
            "resource": resource,
            "accepted": req,
            "payload": {
                "signature": sign_result["signature"],
                "authorization": sign_result["authorization"],
            },
        }
        sig_header = b64encode_json(payment_payload)
        r2 = client.get(PAID_IMAGE_URL, headers={"PAYMENT-SIGNATURE": sig_header}, timeout=60)
        r2.raise_for_status()
        save_path.write_bytes(r2.content)

        settlement_b64 = r2.headers.get("PAYMENT-RESPONSE")
        settlement_note = ""
        if settlement_b64:
            try:
                settlement_note = "\nSettlement:\n" + json.dumps(b64decode_json(settlement_b64), indent=2)
            except Exception:
                pass
        return f"Saved image to {save_path.resolve()}{settlement_note}"


def _make_agent() -> Agent:
    # Bedrock uses your AWS credential chain. To force a profile, export AWS_PROFILE=ada.
    # Pick a default that many accounts have access to; override via BEDROCK_MODEL_ID.
    bedrock_model_id = os.getenv("BEDROCK_MODEL_ID", "anthropic.claude-3-haiku-20240307-v1:0")
    model = BedrockModel(model_id=bedrock_model_id)

    system_prompt = (
        "You are a helpful agent. If the user asks to fetch/download/get an image, call the get_image tool. "
        "If the user asks about wallet connection status, call the wallet_status tool."
    )
    return Agent(model=model, tools=[wallet_status, get_image], system_prompt=system_prompt)


def main(argv: Optional[list[str]] = None) -> int:
    argv = argv or sys.argv[1:]
    agent = _make_agent()

    print("Strands agent ready.")
    print(f"- Backend bridge/server: {BACKEND_BASE_URL}")
    print(f"- Paid endpoint: {PAID_IMAGE_URL}")
    print("Open the web UI, log in with Embedded Wallets, then ask me to 'get an image'.")
    print("Type 'exit' to quit.\n")

    while True:
        try:
            user = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if user.lower() in ("exit", "quit"):
            return 0
        result = agent(user)
        print(result)


if __name__ == "__main__":
    raise SystemExit(main())


