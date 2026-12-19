import fs from 'node:fs'
import path from 'node:path'
import { createRequire } from 'node:module'

const root = process.argv[2] || '/app/backend/node_modules'
const role = process.argv[3] || 'api'
function bytes(directory) {
  return fs.readdirSync(directory, { withFileTypes: true }).reduce((sum, item) => {
    const file = path.join(directory, item.name)
    return sum + (item.isDirectory() ? bytes(file) : item.isFile() ? fs.statSync(file).size : 0)
  }, 0)
}
const directories = fs.readdirSync(root).filter(name => !name.startsWith('.')).flatMap(name =>
  name.startsWith('@') ? fs.readdirSync(path.join(root, name)).map(child => `${name}/${child}`) : [name])
const packages = directories.filter(name => fs.existsSync(path.join(root, name, 'package.json'))).map(name => {
  const manifest = JSON.parse(fs.readFileSync(path.join(root, name, 'package.json'), 'utf8'))
  return { name, version: manifest.version, bytes: bytes(path.join(root, name)) }
}).sort((a, b) => b.bytes - a.bytes)
const forbidden = ['typescript', 'eslint', 'vitest', '@google-cloud/translate', '@opentelemetry/sdk-node', '@opentelemetry/exporter-metrics-otlp-http', '@opentelemetry/exporter-trace-otlp-http']
// Optional collector peers are omitted at packaging time; Sentry's actual
// runtime instrumentation is an explicit production dependency.
if (role === 'lifecycle') forbidden.push('@sentry/node', 'stripe', 'zod', '@koa/router')
const installed = forbidden.filter(name => fs.existsSync(path.join(root, name)))
console.log('NODE_IMAGE_INVENTORY=' + JSON.stringify({ role, packageCount: packages.length, packageBytes: bytes(root), forbiddenInstalled: installed, packages }))
if (installed.length) throw new Error(`Unexpected production packages: ${installed.join(', ')}`)
if (role === 'api') {
  // Exercise an enabled SDK with an in-memory transport, not just DSN-disabled
  // imports. This catches missing peers without transmitting any telemetry.
  const require = createRequire(path.join(root, '..', 'package.json'))
  const Sentry = require('@sentry/node')
  let envelopes = 0
  Sentry.init({ dsn: 'https://public@example.invalid/1', tracesSampleRate: 1, enableLogs: true,
    transport: () => ({ send: async () => { envelopes++; return { statusCode: 200 } }, flush: async () => true }) })
  await Sentry.startSpan({ name: 'production-dependency-check', op: 'test' }, async () => {
    Sentry.captureException(new Error('Offline production dependency control'))
    Sentry.logger.info('Offline production log control')
  })
  await Sentry.flush(3000)
  await Sentry.close(3000)
  if (!envelopes) throw new Error('Production Sentry transport was not exercised')
  console.log('SENTRY_RUNTIME_CONTRACT_OK=' + JSON.stringify({ envelopes, externalNetworkRequests: 0 }))
}
