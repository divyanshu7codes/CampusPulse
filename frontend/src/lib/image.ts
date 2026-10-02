/*
 * Browser-side photo preparation before upload.
 *
 * The photo is decoded, scaled down (never up) so its longest side is at most MAX_DIMENSION, drawn onto a
 * fresh canvas and re-encoded. A canvas export carries no EXIF, so camera details and GPS never leave
 * the device, and the original file name is replaced by a generic one. The server still validates,
 * strips metadata and resizes every upload: this step only saves bandwidth and protects privacy earlier.
 */

/** Same longest side the server stores (backend app/ai.py thumbnails to 2048px). */
export const MAX_DIMENSION = 2048
const JPEG_QUALITY = 0.85

export type PreparedImage = {
  file: File
  width: number
  height: number
  originalWidth: number
  originalHeight: number
  originalBytes: number
}

export class ImagePreparationError extends Error {}

/** Loads the image to read its displayed (EXIF-oriented) size; the caller revokes the URL. */
function loadImage(url: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const img = new Image()
    img.decoding = 'async'
    img.onload = () => resolve(img)
    img.onerror = () => reject(new ImagePreparationError('This photo couldn’t be read. Try another one.'))
    img.src = url
  })
}

/** Target size: longest side capped at MAX_DIMENSION, aspect ratio kept, never enlarged. */
export function fitWithin(width: number, height: number, max = MAX_DIMENSION) {
  const scale = Math.min(1, max / Math.max(width, height))
  return { width: Math.max(1, Math.round(width * scale)), height: Math.max(1, Math.round(height * scale)) }
}

/** Decode at the target size where the browser can (less memory than a full-size bitmap), else draw the <img>. */
async function decodeScaled(file: File, img: HTMLImageElement, width: number, height: number): Promise<CanvasImageSource & { close?: () => void }> {
  if (typeof createImageBitmap === 'function') {
    try {
      return await createImageBitmap(file, { imageOrientation: 'from-image', resizeWidth: width, resizeHeight: height, resizeQuality: 'high' })
    } catch {
      // Older engines reject these options; drawing the decoded <img> below gives the same orientation.
    }
  }
  return img
}

function hasTransparency(ctx: CanvasRenderingContext2D, width: number, height: number) {
  const data = ctx.getImageData(0, 0, width, height).data
  for (let i = 3; i < data.length; i += 4) if (data[i] < 255) return true
  return false
}

function toBlob(canvas: HTMLCanvasElement, type: string, quality?: number): Promise<Blob> {
  return new Promise((resolve, reject) => canvas.toBlob(blob => (blob ? resolve(blob) : reject(new ImagePreparationError('This photo couldn’t be prepared. Try another one.'))), type, quality))
}

/**
 * Prepares a JPEG/PNG/WebP photo for upload. JPEG output, except a PNG/WebP that really has transparent
 * pixels, which stays PNG (the server keeps transparency as PNG). Throws ImagePreparationError.
 */
export async function prepareImage(original: File): Promise<PreparedImage> {
  const url = URL.createObjectURL(original)
  let source: (CanvasImageSource & { close?: () => void }) | null = null
  try {
    const img = await loadImage(url)
    const originalWidth = img.naturalWidth, originalHeight = img.naturalHeight
    if (!originalWidth || !originalHeight) throw new ImagePreparationError('This photo couldn’t be read. Try another one.')
    const { width, height } = fitWithin(originalWidth, originalHeight)
    source = await decodeScaled(original, img, width, height)

    const canvas = document.createElement('canvas')
    canvas.width = width
    canvas.height = height
    const ctx = canvas.getContext('2d')
    if (!ctx) throw new ImagePreparationError('This photo couldn’t be prepared. Try another one.')
    ctx.imageSmoothingEnabled = true
    ctx.imageSmoothingQuality = 'high'
    ctx.drawImage(source, 0, 0, width, height)

    const mayHaveAlpha = original.type === 'image/png' || original.type === 'image/webp'
    const keepAlpha = mayHaveAlpha && hasTransparency(ctx, width, height)
    if (!keepAlpha) {
      // JPEG has no alpha: paint any (fully opaque) image over white so edges never turn black.
      ctx.globalCompositeOperation = 'destination-over'
      ctx.fillStyle = '#ffffff'
      ctx.fillRect(0, 0, width, height)
    }
    const type = keepAlpha ? 'image/png' : 'image/jpeg'
    const blob = await toBlob(canvas, type, keepAlpha ? undefined : JPEG_QUALITY)
    canvas.width = canvas.height = 0 // release the bitmap memory early
    const file = new File([blob], keepAlpha ? 'photo.png' : 'photo.jpg', { type, lastModified: Date.now() })
    return { file, width, height, originalWidth, originalHeight, originalBytes: original.size }
  } catch (error) {
    if (error instanceof ImagePreparationError) throw error
    throw new ImagePreparationError('This photo couldn’t be prepared. Try another one.')
  } finally {
    source?.close?.()
    URL.revokeObjectURL(url)
  }
}
