/**
 * OpenTelemetry setup for Node.js backend.
 *
 * Must be imported FIRST (before Sentry, Koa, etc.) so auto-instrumentation
 * hooks into HTTP/Koa before they're loaded.
 *
 * Env vars:
 *   OTEL_EXPORTER_OTLP_ENDPOINT — collector URL (default: http://localhost:4318)
 *   OTEL_SERVICE_NAME            — service name (default: chatrag-backend)
 *   OTEL_ENABLED                 — set to "false" to disable (default: true)
 */

const enabled = (process.env.OTEL_ENABLED ?? 'true').toLowerCase()
if (enabled === 'false' || enabled === '0') {
  console.log('[OTel] Disabled via OTEL_ENABLED=false')
} else {
  // The optional local collector stack is not installed in production images.
  // Sentry's error reporting and tracing remain part of the production runtime.
  const [metrics, traces, http, koa, resources, sdkMetrics, sdkNode, conventions] = await Promise.all([
    import('@opentelemetry/exporter-metrics-otlp-http'),
    import('@opentelemetry/exporter-trace-otlp-http'),
    import('@opentelemetry/instrumentation-http'),
    import('@opentelemetry/instrumentation-koa'),
    import('@opentelemetry/resources'),
    import('@opentelemetry/sdk-metrics'),
    import('@opentelemetry/sdk-node'),
    import('@opentelemetry/semantic-conventions'),
  ])
  const endpoint = process.env.OTEL_EXPORTER_OTLP_ENDPOINT ?? 'http://localhost:4318'
  const serviceName = process.env.OTEL_SERVICE_NAME ?? 'chatrag-backend'

  const sdk = new sdkNode.NodeSDK({
    resource: resources.resourceFromAttributes({ [conventions.ATTR_SERVICE_NAME]: serviceName }),
    traceExporter: new traces.OTLPTraceExporter({ url: `${endpoint}/v1/traces` }),
    metricReader: new sdkMetrics.PeriodicExportingMetricReader({
      exporter: new metrics.OTLPMetricExporter({ url: `${endpoint}/v1/metrics` }),
      exportIntervalMillis: 15_000,
    }),
    instrumentations: [new http.HttpInstrumentation(), new koa.KoaInstrumentation()],
  })

  sdk.start()
  console.log(`[OTel] Initialized — endpoint=${endpoint} service=${serviceName}`)

  // Graceful shutdown
  process.on('SIGTERM', () => sdk.shutdown())
  process.on('SIGINT', () => sdk.shutdown())
}
