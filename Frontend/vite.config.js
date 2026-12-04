import { createHash } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { dirname, join } from 'node:path'
import react, { reactCompilerPreset } from '@vitejs/plugin-react'
import babel from '@rolldown/plugin-babel'
import { defineConfig } from 'vite'

// PWA: emit dist/sw.js stamped with a hash of this build. A deploy that changes the app changes
// sw.js, which is how the installed app learns there is an update (src/pwa/register.js).
function serviceWorker() {
  return {
    name: 'bookhero-service-worker',
    apply: 'build',
    generateBundle(_, bundle) {
      const hash = createHash('sha256')
      for (const name of Object.keys(bundle).sort()) {
        const file = bundle[name]
        hash.update(name)
        if (name.endsWith('.html')) hash.update(String(file.source)) // index.html has no hash in its name
      }
      const source = readFileSync(new URL('./src/pwa/sw.js', import.meta.url), 'utf8').replaceAll('__BUILD_ID__', hash.digest('hex').slice(0, 12))
      this.emitFile({ type: 'asset', fileName: 'sw.js', source })
    },
  }
}

// The printed-ISBN reader (src/services/ocr.js) loads these by fixed name, so they are served from this app under
// /ocr/v7/ (not a public CDN). Copied from node_modules at build time; change `v7` with the tesseract.js major.
function ocrFiles() {
  const require = createRequire(import.meta.url)
  const folder = (name) => dirname(require.resolve(`${name}/package.json`))
  const files = {
    'ocr/v7/worker.min.js': join(folder('tesseract.js'), 'dist/worker.min.js'),
    'ocr/v7/eng.traineddata.gz': join(folder('@tesseract.js-data/eng'), '4.0.0_best_int/eng.traineddata.gz'),
  }
  // The phone picks one of the three, by what its processor supports.
  for (const kind of ['', 'simd-', 'relaxedsimd-']) {
    files[`ocr/v7/core/tesseract-core-${kind}lstm.wasm.js`] = join(folder('tesseract.js-core'), `tesseract-core-${kind}lstm.wasm.js`)
  }
  return {
    name: 'bookhero-ocr-files',
    configureServer(server) {
      server.middlewares.use((req, res, next) => {
        const file = files[req.url.split('?')[0].slice(1)]
        if (!file) return next()
        res.setHeader('Content-Type', file.endsWith('.js') ? 'text/javascript' : 'application/octet-stream')
        res.end(readFileSync(file))
      })
    },
    generateBundle() {
      for (const [fileName, file] of Object.entries(files)) this.emitFile({ type: 'asset', fileName, source: readFileSync(file) })
    },
  }
}

// https://vite.dev/config/
export default defineConfig({
  plugins: [
    react(),
    // React Compiler auto-memoizes components and hooks (fewer re-renders without manual memo).
    babel({ presets: [reactCompilerPreset()] }),
    serviceWorker(),
    ocrFiles(),
  ],
  server: { host: true },
})
