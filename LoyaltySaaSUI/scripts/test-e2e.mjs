import { spawn } from 'node:child_process'
import { createRequire } from 'node:module'
import { preview } from 'vite'

const require = createRequire(import.meta.url)
const external = process.env.PLAYWRIGHT_BASE_URL
const real = process.env.PLAYWRIGHT_AUTH_REAL === '1'
const server = external
  ? undefined
  : await preview({
      preview: {
        host: '127.0.0.1',
        port: 0,
        strictPort: true,
        // Mocked runs must stay offline even while a browser context is being closed.
        proxy: real ? undefined : {},
      },
    })

try {
  const address = server?.httpServer.address()
  const baseURL =
    external ?? (typeof address === 'object' && address && `http://127.0.0.1:${address.port}`)
  if (!baseURL) throw new Error('The test preview did not open a TCP port')

  const child = spawn(
    process.execPath,
    [require.resolve('@playwright/test/cli'), 'test', ...process.argv.slice(2)],
    {
      stdio: 'inherit',
      env: { ...process.env, PLAYWRIGHT_BASE_URL: baseURL },
    },
  )
  process.exitCode = await new Promise((resolve, reject) => {
    child.once('error', reject)
    child.once('exit', (code) => resolve(code ?? 1))
  })
} finally {
  if (server) {
    server.httpServer.closeAllConnections()
    await new Promise((resolve) => server.httpServer.close(resolve))
  }
}
