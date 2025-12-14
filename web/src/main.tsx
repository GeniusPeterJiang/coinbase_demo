import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { CDPReactProvider } from '@coinbase/cdp-react'
import './index.css'
import App from './App.tsx'

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <CDPReactProvider
      config={{
        projectId: import.meta.env.VITE_CDP_PROJECT_ID,
        ethereum: {
          // We want an EVM account (EOA) for signing EIP-712 typed data.
          createOnLogin: 'eoa',
        },
        appName: 'x402 + Embedded Wallets + Strands demo',
      }}
    >
      <App />
    </CDPReactProvider>
  </StrictMode>,
)
