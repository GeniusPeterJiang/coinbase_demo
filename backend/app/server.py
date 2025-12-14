from __future__ import annotations

import asyncio
import secrets
import time
from typing import Any, Dict, Optional

from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException, Response, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from .x402_codec import b64decode_json, b64encode_json
from .x402_constants import BASE_SEPOLIA_NETWORK, BASE_SEPOLIA_USDC, DEMO_PAY_TO_ADDRESS, USDC_0_01, X402_VERSION


load_dotenv()


def _now_unix() -> int:
    return int(time.time())


def _demo_svg_bytes() -> bytes:
    # Keep it tiny and text-based so the repo doesn't need binary assets.
    return (
        "<svg xmlns='http://www.w3.org/2000/svg' width='520' height='180'>"
        "<rect width='100%' height='100%' fill='#0b1020'/>"
        "<text x='24' y='70' font-size='20' fill='#ffffff' font-family='ui-sans-serif, system-ui'>"
        "Paid Image (x402 + Embedded Wallet)"
        "</text>"
        "<text x='24' y='110' font-size='14' fill='#9db2ff' font-family='ui-sans-serif, system-ui'>"
        "0.01 USDC on Base Sepolia"
        "</text>"
        "</svg>"
    ).encode("utf-8")


def _resource_info(base_url: str) -> dict[str, Any]:
    return {
        "url": f"{base_url}/x402/image",
        "description": "Demo paid image endpoint (returns SVG).",
        "mimeType": "image/svg+xml",
    }


def _payment_requirement(pay_to: str) -> dict[str, Any]:
    return {
        "scheme": "exact",
        "network": BASE_SEPOLIA_NETWORK,
        "amount": USDC_0_01,
        "asset": BASE_SEPOLIA_USDC,
        "payTo": pay_to,
        "maxTimeoutSeconds": 60,
        "extra": {"name": "USDC", "version": "2"},
    }


def _payment_required_payload(base_url: str, pay_to: str, error: str) -> dict[str, Any]:
    return {
        "x402Version": X402_VERSION,
        "error": error,
        "resource": _resource_info(base_url),
        "accepts": [_payment_requirement(pay_to)],
        "extensions": {},
    }


def _settlement_response(success: bool, *, tx: str, payer: str, error_reason: str | None = None) -> dict[str, Any]:
    resp: dict[str, Any] = {
        "success": success,
        "transaction": tx,
        "network": BASE_SEPOLIA_NETWORK,
        "payer": payer,
    }
    if not success:
        resp["errorReason"] = error_reason or "unknown"
    return resp


class BridgeSignRequest(BaseModel):
    """
    Request that the browser wallet sign an EIP-3009 transfer authorization using EIP-712 typed data.
    """

    chainId: int
    usdcAddress: str
    domainName: str
    domainVersion: str
    fromAddress: str
    toAddress: str
    value: str
    validAfter: str
    validBefore: str
    nonce: str


class BridgeSignResponse(BaseModel):
    signature: str
    authorization: dict[str, str]


class _BridgeState:
    def __init__(self) -> None:
        self.ws: Optional[WebSocket] = None
        self.wallet_address: Optional[str] = None
        self._pending: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._lock = asyncio.Lock()

    async def set_ws(self, ws: WebSocket) -> None:
        async with self._lock:
            self.ws = ws
            self.wallet_address = None

    async def clear_ws(self) -> None:
        async with self._lock:
            self.ws = None
            self.wallet_address = None
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(RuntimeError("wallet disconnected"))
            self._pending.clear()

    async def set_wallet_address(self, addr: str) -> None:
        async with self._lock:
            self.wallet_address = addr

    async def sign_eip3009(self, req: BridgeSignRequest, timeout_s: float = 60) -> BridgeSignResponse:
        async with self._lock:
            if not self.ws:
                raise RuntimeError("No wallet connected (open the web UI and log in).")
            rid = secrets.token_hex(16)
            fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
            self._pending[rid] = fut
            await self.ws.send_json(
                {
                    "type": "sign_eip3009",
                    "id": rid,
                    "request": req.model_dump(),
                }
            )
        try:
            msg = await asyncio.wait_for(fut, timeout=timeout_s)
        finally:
            async with self._lock:
                self._pending.pop(rid, None)
        return BridgeSignResponse(signature=msg["signature"], authorization=msg["authorization"])

    async def handle_ws_message(self, msg: dict[str, Any]) -> None:
        msg_type = msg.get("type")
        if msg_type == "wallet_ready":
            addr = msg.get("address")
            if isinstance(addr, str):
                await self.set_wallet_address(addr)
            return
        if msg_type == "sign_eip3009_result":
            rid = msg.get("id")
            if not isinstance(rid, str):
                return
            async with self._lock:
                fut = self._pending.get(rid)
            if fut and not fut.done():
                fut.set_result(msg)


bridge_state = _BridgeState()


def create_app() -> FastAPI:
    app = FastAPI(title="x402 + Embedded Wallets + Strands demo")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {"ok": True}

    @app.get("/bridge/status")
    async def bridge_status() -> dict[str, Any]:
        return {"connected": bridge_state.ws is not None, "address": bridge_state.wallet_address}

    @app.post("/bridge/sign-eip3009", response_model=BridgeSignResponse)
    async def bridge_sign(req: BridgeSignRequest) -> BridgeSignResponse:
        try:
            return await bridge_state.sign_eip3009(req)
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket) -> None:
        await ws.accept()
        await bridge_state.set_ws(ws)
        try:
            while True:
                msg = await ws.receive_json()
                if isinstance(msg, dict):
                    await bridge_state.handle_ws_message(msg)
        except WebSocketDisconnect:
            await bridge_state.clear_ws()
        except Exception:
            await bridge_state.clear_ws()
            raise

    @app.get("/x402/image")
    async def paid_image(
        response: Response,
        payment_signature: Optional[str] = Header(default=None, alias="PAYMENT-SIGNATURE"),
        host: Optional[str] = Header(default=None, alias="host"),
    ) -> Response:
        # Determine our base URL for the resource info. For local dev, default to localhost:8000.
        base_url = f"http://{host}" if host else "http://localhost:8000"

        # Demo-only: no facilitator, no chain interaction. We just demand a valid x402 PaymentPayload header.
        pay_to = DEMO_PAY_TO_ADDRESS

        if not payment_signature:
            pr = _payment_required_payload(base_url, pay_to, "PAYMENT-SIGNATURE header is required")
            response.status_code = 402
            response.headers["PAYMENT-REQUIRED"] = b64encode_json(pr)
            return Response(
                status_code=402,
                media_type="application/json",
                content=b'{"error":"Payment required"}',
                headers=response.headers,
            )

        try:
            payload = b64decode_json(payment_signature)
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Invalid PAYMENT-SIGNATURE base64/json: {e}") from e

        # Validate minimal shape of PaymentPayload (x402 v2).
        if payload.get("x402Version") != X402_VERSION:
            raise HTTPException(status_code=400, detail="Unsupported x402Version (expected 2)")

        accepted = payload.get("accepted") or {}
        expected_req = _payment_requirement(pay_to)
        for k in ("scheme", "network", "amount", "asset", "payTo"):
            if accepted.get(k) != expected_req.get(k):
                raise HTTPException(status_code=400, detail=f"accepted.{k} mismatch")

        scheme_payload = payload.get("payload") or {}
        signature_hex = scheme_payload.get("signature")
        authorization = scheme_payload.get("authorization") or {}
        if not isinstance(signature_hex, str) or not signature_hex.startswith("0x"):
            raise HTTPException(status_code=400, detail="payload.signature must be 0x-hex string")

        required_auth_fields = ("from", "to", "value", "validAfter", "validBefore", "nonce")
        for f in required_auth_fields:
            if f not in authorization:
                raise HTTPException(status_code=400, detail=f"payload.authorization.{f} missing")

        # Enforce the payment terms: to/value must cover the requirement and send to payTo.
        if authorization["to"].lower() != pay_to.lower():
            raise HTTPException(status_code=400, detail="authorization.to must equal payTo")
        if int(authorization["value"]) < int(expected_req["amount"]):
            raise HTTPException(status_code=400, detail="authorization.value < required amount")

        payer = authorization["from"]

        # Demo-only: just log the decoded PaymentPayload and return the resource.
        print(
            "[x402 demo] Received PAYMENT-SIGNATURE PaymentPayload:",
            {
                "x402Version": payload.get("x402Version"),
                "accepted": accepted,
                "authorization": authorization,
                "signature": signature_hex,
            },
        )

        sr = _settlement_response(True, tx="", payer=payer)
        headers = {"PAYMENT-RESPONSE": b64encode_json(sr)}
        return Response(status_code=200, media_type="image/svg+xml", content=_demo_svg_bytes(), headers=headers)

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.server:app", host="0.0.0.0", port=8000, reload=False)


