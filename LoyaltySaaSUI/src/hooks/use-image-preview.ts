import { useEffect, useState } from 'react'

export function useImagePreview(file: File | null) {
  const [preview, setPreview] = useState<{ file: File; url?: string }>()
  useEffect(() => {
    if (!file) return
    const url = URL.createObjectURL(file)
    const loader = new Image()
    let cancelled = false
    loader.onload = () => {
      if (!cancelled) setPreview({ file, url })
    }
    loader.onerror = () => {
      if (!cancelled) setPreview({ file })
    }
    loader.src = url
    return () => {
      cancelled = true
      URL.revokeObjectURL(url)
    }
  }, [file])
  return file && preview?.file === file ? preview : undefined
}
