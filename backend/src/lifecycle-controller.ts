import Koa from 'koa'
import cors from '@koa/cors'
import { lifecycleMiddleware } from './lifecycle.js'

const app = new Koa()
app.use(cors({ origin: process.env.LIFECYCLE_WEB_ORIGIN || 'https://chatrag.app' }))
app.use(lifecycleMiddleware)
app.listen(Number(process.env.PORT || '8080'))
