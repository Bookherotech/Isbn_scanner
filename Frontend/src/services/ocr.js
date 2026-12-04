/**
 * Reads an ISBN printed as plain numbers (books with no barcode) from the camera, with Tesseract on the phone.
 * No picture leaves the device. The reader (a few MB, served by this app from /ocr/, see vite.config.js) is
 * only downloaded the first time staff ask to read a printed number.
 */
import { isValidIsbn10, isValidIsbn13, isbn10to13 } from './isbn'

const OCR_PATH = '/ocr/v7'
const TURNS = [0, 270, 90, 180] // the number is often printed sideways along the edge of the cover
const LONG_SIDE = 1400 // px the cut-out is brought to before cleaning

let workerPromise = null

/** Loads the reader once. Rejects if it cannot be downloaded; the next call tries again. */
export function loadTextReader() {
  workerPromise ||= (async () => {
    const { createWorker, PSM } = await import('tesseract.js')
    const base = new URL(OCR_PATH, window.location.origin).href
    const worker = await createWorker('eng', 1, { workerPath: `${base}/worker.min.js`, workerBlobURL: false, corePath: `${base}/core`, langPath: base })
    await worker.setParameters({ tessedit_pageseg_mode: PSM.AUTO, tessedit_char_whitelist: '0123456789ISBNXx-: ' })
    return worker
  })().catch((error) => {
    workerPromise = null
    throw error
  })
  return workerPromise
}

/**
 * The first ISBN (as ISBN-13) in the text whose check digit is right, or null. A 10-digit one needs the word ISBN before it.
 * The leading 9 is the digit most often misread (or lost), so a number starting "?78…" / "?79…" is retried with a 9;
 * the check digit still has to match, and staff confirm the number on screen.
 */
export function findIsbn(text = '') {
  for (const line of String(text).split('\n')) {
    for (const [match] of line.matchAll(/9[ -]*7[ -]*[89](?:[ -]*\d){10}/g)) {
      const digits = match.replace(/\D/g, '')
      if (isValidIsbn13(digits)) return digits
    }
    const old = line.match(/ISBN[^\d]{0,6}((?:\d[ -]*){9}[\dXx])/i)
    const digits = old?.[1].toUpperCase().replace(/[^\dX]/g, '')
    if (digits && isValidIsbn10(digits)) return isbn10to13(digits)
    for (const [match] of line.matchAll(/7[ -]*[89](?:[ -]*\d){10}(?!\d)/g)) {
      const repaired = `9${match.replace(/\D/g, '')}`
      if (isValidIsbn13(repaired)) return repaired
    }
  }
  return null
}

/** Black where a pixel is clearly darker than its surroundings, white elsewhere: drops patterned or shaded covers. */
function darkMarks(source, size = 91, margin = 30) {
  const { width: W, height: H } = source
  const px = source.getContext('2d').getImageData(0, 0, W, H).data
  const sums = new Float64Array((W + 1) * (H + 1)) // running totals, so each neighbourhood average is instant
  for (let y = 0; y < H; y++) {
    let row = 0
    for (let x = 0; x < W; x++) {
      row += px[(y * W + x) * 4]
      sums[(y + 1) * (W + 1) + x + 1] = sums[y * (W + 1) + x + 1] + row
    }
  }
  const canvas = document.createElement('canvas')
  canvas.width = W
  canvas.height = H
  const ctx = canvas.getContext('2d')
  const out = ctx.createImageData(W, H)
  const r = size >> 1
  for (let y = 0; y < H; y++) {
    const top = Math.max(0, y - r) * (W + 1)
    const bottom = Math.min(H, y + r) * (W + 1)
    const tall = (bottom - top) / (W + 1)
    for (let x = 0; x < W; x++) {
      const left = Math.max(0, x - r)
      const right = Math.min(W, x + r)
      const mean = (sums[bottom + right] - sums[top + right] - sums[bottom + left] + sums[top + left]) / ((right - left) * tall)
      const i = (y * W + x) * 4
      out.data[i] = out.data[i + 1] = out.data[i + 2] = px[i] < mean - margin ? 0 : 255
      out.data[i + 3] = 255
    }
  }
  ctx.putImageData(out, 0, 0)
  return canvas
}

function resize(source, factor) {
  const canvas = document.createElement('canvas')
  canvas.width = Math.round(source.width * factor)
  canvas.height = Math.round(source.height * factor)
  const ctx = canvas.getContext('2d')
  ctx.imageSmoothingQuality = 'high'
  ctx.drawImage(source, 0, 0, canvas.width, canvas.height)
  return canvas
}

const asIs = (picture) => picture // the plain grey picture catches faint print

// [clean-up, size] to try, likeliest first. Tesseract misreads digits that are too large, so the picture is shrunk.
const ATTEMPTS = [
  [darkMarks, 0.4],
  [darkMarks, 0.28],
  [darkMarks, 0.65],
  [asIs, 0.4], // last: slow on a patterned cover
]

/** What the camera shows inside `frame` (with a small margin), enlarged, greyed and turned by `turn` degrees. */
function cutOut(video, frame, turn) {
  const v = video.getBoundingClientRect()
  const f = frame.getBoundingClientRect()
  // The video fills its box like `object-fit: cover`: work back from screen pixels to camera pixels.
  const scale = Math.max(v.width / video.videoWidth, v.height / video.videoHeight)
  const offX = (v.width - video.videoWidth * scale) / 2
  const offY = (v.height - video.videoHeight * scale) / 2
  const pad = f.width * 0.06
  const x = Math.max(0, (f.left - v.left - pad - offX) / scale)
  const y = Math.max(0, (f.top - v.top - pad - offY) / scale)
  const w = Math.min(video.videoWidth - x, (f.width + pad * 2) / scale)
  const h = Math.min(video.videoHeight - y, (f.height + pad * 2) / scale)

  const zoom = LONG_SIDE / Math.max(w, h)
  const outW = Math.round(w * zoom)
  const outH = Math.round(h * zoom)
  const canvas = document.createElement('canvas')
  canvas.width = turn % 180 ? outH : outW
  canvas.height = turn % 180 ? outW : outH
  const ctx = canvas.getContext('2d', { willReadFrequently: true })
  ctx.translate(canvas.width / 2, canvas.height / 2)
  ctx.rotate((turn * Math.PI) / 180)
  ctx.drawImage(video, x, y, w, h, -outW / 2, -outH / 2, outW, outH)

  const image = ctx.getImageData(0, 0, canvas.width, canvas.height)
  const px = image.data
  for (let i = 0; i < px.length; i += 4) px[i] = px[i + 1] = px[i + 2] = px[i] * 0.299 + px[i + 1] * 0.587 + px[i + 2] * 0.114
  ctx.putImageData(image, 0, 0)
  return canvas
}

/**
 * Looks for a printed ISBN in the current camera picture, trying each way up. -> ISBN-13 or null.
 * `stillWanted()` is asked between tries, so leaving the screen stops the work.
 */
export async function readPrintedIsbn(video, frame, stillWanted = () => true) {
  const worker = await loadTextReader()
  const pictures = video.videoWidth ? TURNS.map((turn) => cutOut(video, frame, turn)) : [] // all from the same moment
  for (const [clean, size] of ATTEMPTS) {
    for (const picture of pictures) {
      if (!stillWanted()) return null
      const { data } = await worker.recognize(resize(clean(picture), size))
      const isbn = findIsbn(data.text)
      if (isbn) return isbn
    }
  }
  return null
}
