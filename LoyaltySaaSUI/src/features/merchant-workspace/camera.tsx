import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'

export default function Camera({ onCode }: { onCode: (code: string) => void }) {
  const { t } = useTranslation()
  const video = useRef<HTMLVideoElement>(null)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    let stopped = false
    let stream: MediaStream | undefined
    let timer: number | undefined
    const player = video.current
    async function start() {
      try {
        if (!player || !navigator.mediaDevices?.getUserMedia) throw Error()
        const { default: decode } = await import('jsqr')
        if (stopped) return
        stream = await navigator.mediaDevices.getUserMedia({
          audio: false,
          video: {
            facingMode: { ideal: 'environment' },
            width: { ideal: 640 },
            height: { ideal: 480 },
          },
        })
        if (stopped) {
          stream.getTracks().forEach((track) => track.stop())
          return
        }
        player.srcObject = stream
        await player.play()
        if (stopped) return
        const canvas = document.createElement('canvas')
        const context = canvas.getContext('2d', { willReadFrequently: true })
        if (!context) throw Error()
        const scan = () => {
          if (stopped) return
          if (player.videoWidth && player.videoHeight) {
            const scale = Math.min(1, 640 / Math.max(player.videoWidth, player.videoHeight))
            canvas.width = Math.round(player.videoWidth * scale)
            canvas.height = Math.round(player.videoHeight * scale)
            context.drawImage(player, 0, 0, canvas.width, canvas.height)
            const { data } = context.getImageData(0, 0, canvas.width, canvas.height)
            const result = decode(data, canvas.width, canvas.height, {
              inversionAttempts: 'dontInvert',
            })
            if (result && /^[a-f0-9]{32}$/i.test(result.data)) {
              onCode(result.data.toLowerCase())
              return
            }
          }
          timer = window.setTimeout(scan, 160)
        }
        scan()
      } catch {
        stream?.getTracks().forEach((track) => track.stop())
        if (!stopped) setFailed(true)
      }
    }
    void start()
    return () => {
      stopped = true
      window.clearTimeout(timer)
      stream?.getTracks().forEach((track) => track.stop())
      if (player) player.srcObject = null
    }
  }, [onCode])
  return failed ? (
    <p role="status">{t('owner.cameraUnavailable')}</p>
  ) : (
    <video
      ref={video}
      className="max-h-52 w-full rounded bg-muted object-contain"
      playsInline
      muted
      aria-label={t('owner.cameraPreview')}
    />
  )
}
