import './App.css'
import { useEffect, useMemo, useRef, useState } from 'react'
import { AuthButton } from '@coinbase/cdp-react/components/AuthButton'
import { useEvmAddress, useIsSignedIn } from '@coinbase/cdp-hooks'

type WsMessage =
  | { type: 'wallet_ready'; address: string }
  | { type: 'sign_eip3009'; id: string; request: BridgeSignRequest }
  | { type: 'sign_eip3009_result'; id: string; signature: string; authorization: Record<string, string> }
  | { type: 'error'; id?: string; message: string }

type BridgeSignRequest = {
  chainId: number
  usdcAddress: string
  domainName: string
  domainVersion: string
  fromAddress: string
  toAddress: string
  value: string
  validAfter: string
  validBefore: string
  nonce: string
}

function getEvmAddress(useEvmAddressResult: unknown): string | null {
  // cdp-hooks may return either a string or an object with { address } depending on version.
  if (typeof useEvmAddressResult === 'string') return useEvmAddressResult
  if (useEvmAddressResult && typeof useEvmAddressResult === 'object' && 'address' in (useEvmAddressResult as any)) {
    const a = (useEvmAddressResult as any).address
    return typeof a === 'string' ? a : null
  }
  return null
}

async function signEip3009(req: BridgeSignRequest): Promise<string> {
  const eth = (window as any).ethereum
  if (!eth?.request) throw new Error('No EIP-1193 provider found. Are you signed in?')

  const typedData = {
    types: {
      EIP712Domain: [
        { name: 'name', type: 'string' },
        { name: 'version', type: 'string' },
        { name: 'chainId', type: 'uint256' },
        { name: 'verifyingContract', type: 'address' },
      ],
      TransferWithAuthorization: [
        { name: 'from', type: 'address' },
        { name: 'to', type: 'address' },
        { name: 'value', type: 'uint256' },
        { name: 'validAfter', type: 'uint256' },
        { name: 'validBefore', type: 'uint256' },
        { name: 'nonce', type: 'bytes32' },
      ],
    },
    primaryType: 'TransferWithAuthorization',
    domain: {
      name: req.domainName,
      version: req.domainVersion,
      chainId: req.chainId,
      verifyingContract: req.usdcAddress,
    },
    message: {
      from: req.fromAddress,
      to: req.toAddress,
      value: req.value,
      validAfter: req.validAfter,
      validBefore: req.validBefore,
      nonce: req.nonce,
    },
  }

  // USDC EIP-3009 signatures are standard EIP-712.
  return await eth.request({
    method: 'eth_signTypedData_v4',
    params: [req.fromAddress, JSON.stringify(typedData)],
  })
}

function App() {
  const { isSignedIn } = useIsSignedIn()
  const evmAddressRaw = useEvmAddress()
  const evmAddress = useMemo(() => getEvmAddress(evmAddressRaw), [evmAddressRaw])

  const wsUrl = (import.meta as any).env?.VITE_BACKEND_WS_URL || 'ws://localhost:8000/ws'

  const wsRef = useRef<WebSocket | null>(null)
  const [wsStatus, setWsStatus] = useState<'disconnected' | 'connecting' | 'connected'>('disconnected')
  const [lastError, setLastError] = useState<string | null>(null)

  useEffect(() => {
    if (!isSignedIn || !evmAddress) {
      wsRef.current?.close()
      wsRef.current = null
      setWsStatus('disconnected')
      return
    }

    setWsStatus('connecting')
    setLastError(null)
    const ws = new WebSocket(wsUrl)
    wsRef.current = ws

    ws.onopen = () => {
      setWsStatus('connected')
      const msg: WsMessage = { type: 'wallet_ready', address: evmAddress }
      ws.send(JSON.stringify(msg))
    }

    ws.onclose = () => {
      setWsStatus('disconnected')
    }

    ws.onerror = () => {
      setLastError('WebSocket error (check backend is running on :8000).')
    }

    ws.onmessage = async (ev) => {
      try {
        const msg = JSON.parse(ev.data) as WsMessage
        if (msg.type !== 'sign_eip3009') return

        const signature = await signEip3009(msg.request)
        const authorization = {
          from: msg.request.fromAddress,
          to: msg.request.toAddress,
          value: msg.request.value,
          validAfter: msg.request.validAfter,
          validBefore: msg.request.validBefore,
          nonce: msg.request.nonce,
        }
        const resp: WsMessage = { type: 'sign_eip3009_result', id: msg.id, signature, authorization }
        ws.send(JSON.stringify(resp))
      } catch (e: any) {
        const errMsg = e?.message || String(e)
        setLastError(errMsg)
        const resp: WsMessage = { type: 'error', message: errMsg }
        wsRef.current?.send(JSON.stringify(resp))
      }
    }

    return () => {
      ws.close()
    }
  }, [isSignedIn, evmAddress, wsUrl])

  return (
    <>
      <h1>x402 + Embedded Wallets signer bridge</h1>

      {!isSignedIn ? (
        <div className="card">
          <h2>Please sign in</h2>
          <p>This creates an Embedded Wallet EOA you can use to sign the x402 EIP-3009 authorization.</p>
          <AuthButton />
        </div>
      ) : (
        <div className="card">
          <h2>Signed in</h2>
          <p>
            <strong>EVM address:</strong> {evmAddress || '(loading...)'}
          </p>
          <p>
            <strong>Bridge WS:</strong> {wsUrl} ({wsStatus})
          </p>
          <p>Keep this tab open. The Strands agent will request signatures over the websocket.</p>
          {lastError ? (
            <p style={{ color: 'crimson' }}>
              <strong>Error:</strong> {lastError}
            </p>
          ) : null}
        </div>
      )}
    </>
  )
}

export default App
