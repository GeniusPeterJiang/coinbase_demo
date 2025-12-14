### What this repo is

This is a **local end-to-end demo** of:

- **CDP Embedded Wallets** (user logs in, no seed phrase) ([docs](https://docs.cdp.coinbase.com/embedded-wallets/welcome))
- **x402 over HTTP** (server returns `402 Payment Required`, client retries with `PAYMENT-SIGNATURE`) ([spec](https://github.com/coinbase/x402))
- A **Strands agent** (AWS Strands Agents SDK) that calls a paid endpoint as a tool

The paid resource is a mock `GET /x402/image` endpoint that requires **$0.01 USDC** on **Base Sepolia** using the **x402 `exact` EVM scheme (EIP-3009)**.

This version is **demo-only**: the paid endpoint does **not** submit any onchain transaction. It only:

- returns `402 Payment Required` with `PAYMENT-REQUIRED`
- validates that the retried request includes a correctly shaped `PAYMENT-SIGNATURE`
- logs the decoded payload on the server and returns the image

### Repo layout

- `backend/app/server.py`: FastAPI server
  - `GET /x402/image`: mock paid endpoint (x402 HTTP transport)
  - `GET /bridge/status`, `POST /bridge/sign-eip3009`, `WS /ws`: local bridge so the agent can ask the browser wallet to sign EIP-3009 typed data
- `backend/app/agent_cli.py`: Strands agent CLI with tools:
  - `wallet_status()`
  - `get_image()`

### Prereqs

- Python 3.12+
- Node 20+ (for the web UI you’ll run in the browser)
- A user wallet (Embedded Wallet) funded with **Base Sepolia USDC** (so it can sign a realistic authorization)
- AWS credentials with access to Amazon Bedrock (this demo uses **Strands + Bedrock**)

### 1) Configure env

Copy `env.example` to `.env` (or export env vars) and fill in values:

- `AWS_PROFILE=ada`
- `AWS_REGION` (optional, recommended)
- `BEDROCK_MODEL_ID` (optional)

### 2) Install + run backend server

In one terminal:

```bash
cd /home/peterjiang/workplace/coinbase/embedded-wallet-x402-strands
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.server:app --app-dir backend --host 0.0.0.0 --port 8000
```

Sanity check:

```bash
curl -i http://localhost:8000/x402/image
```

You should see `HTTP/1.1 402 Payment Required` and a `PAYMENT-REQUIRED` header (base64).

### 3) Run the Embedded Wallet web UI (signer bridge)

This repo includes a small browser UI (`web/`) that:

- let the user log in via **Embedded Wallets**
- connect to `ws://localhost:8000/ws`
- sign EIP-712 typed data for EIP-3009 `transferWithAuthorization`

#### CDP Portal allowlist (important)

In CDP Portal, add your local domain allowlist entry for Embedded Wallets (for Vite):

- `http://localhost:5173`

#### Run the web app

In another terminal:

```bash
cd /home/peterjiang/workplace/coinbase/embedded-wallet-x402-strands/web
cp env.example .env.local
npm install
npm run dev
```

Open `http://localhost:5173`, sign in, and keep the tab open.

### Funding notes (testnet)

- **User wallet** needs Base Sepolia USDC (atomic amount `10000` = `0.01` USDC) at:
  - `asset`: `0x036CbD53842c5426634e7929541eC2318f3dCF7e` (Base Sepolia USDC, used by the x402 spec examples)
  - `payTo`: `0x14cE5605DD37502755D6308Bfef5B99363327D4b`

### 4) Run the Strands agent

In another terminal:

```bash
cd /home/peterjiang/workplace/coinbase/embedded-wallet-x402-strands
source .venv/bin/activate
PYTHONPATH=backend python -m app.agent_cli
```

Then ask: “get an image”.

### Notes / references

- Embedded Wallets overview: `https://docs.cdp.coinbase.com/embedded-wallets/welcome`
- x402 repo: `https://github.com/coinbase/x402`
- Embedded Wallets x402 guide: `https://docs.cdp.coinbase.com/embedded-wallets/x402-payments`


