import { useState } from 'react'
import { useTranslation } from 'react-i18next'

type Spectrum = { hue: number; saturation: number; brightness: number }

function fromColor(color: string): Spectrum {
  const red = parseInt(color.slice(1, 3), 16) / 255
  const green = parseInt(color.slice(3, 5), 16) / 255
  const blue = parseInt(color.slice(5, 7), 16) / 255
  const brightness = Math.max(red, green, blue)
  const span = brightness - Math.min(red, green, blue)
  const sector = !span
    ? 0
    : brightness === red
      ? (green - blue) / span
      : brightness === green
        ? (blue - red) / span + 2
        : (red - green) / span + 4
  return {
    hue: Math.round((sector * 60 + 360) % 360) % 360,
    saturation: brightness === 0 ? 0 : Math.round((span / brightness) * 100),
    brightness: Math.round(brightness * 100),
  }
}

function toColor({ hue, saturation, brightness }: Spectrum) {
  const channel = (offset: number) => {
    const position = (offset + hue / 60) % 6
    const scale = 1 - (saturation / 100) * Math.max(0, Math.min(position, 4 - position, 1))
    return Math.round(((brightness * scale) / 100) * 255)
      .toString(16)
      .padStart(2, '0')
  }
  return `#${channel(5)}${channel(3)}${channel(1)}`.toUpperCase()
}

export function ColorPicker({
  label,
  value,
  display = value,
  onChange,
}: {
  label: string
  value: string
  display?: string
  onChange: (color: string) => void
}) {
  const { t } = useTranslation()
  const [edited, setEdited] = useState<{ color: string; spectrum: Spectrum }>()
  const spectrum = edited?.color === value ? edited.spectrum : fromColor(value)
  const tracks = {
    hue: 'linear-gradient(to right, #f00, #ff0, #0f0, #0ff, #00f, #f0f, #f00)',
    saturation: `linear-gradient(to right, white, ${toColor({ ...spectrum, saturation: 100, brightness: 100 })})`,
    brightness: `linear-gradient(to right, black, ${toColor({ ...spectrum, brightness: 100 })})`,
  }
  return (
    <details className="min-w-0 rounded-lg border border-border px-3">
      <summary className="min-h-11 cursor-pointer py-2.5 text-sm font-semibold">
        {label}
        <span
          aria-hidden="true"
          className="ms-2 inline-block size-5 rounded-full border border-border-strong align-middle"
          style={{ backgroundColor: display }}
        />
      </summary>
      <fieldset aria-label={label} className="grid min-w-0 gap-1 border-t border-border pt-2 pb-3">
        {(['hue', 'saturation', 'brightness'] as const).map((axis) => (
          <label className="grid min-w-0 text-sm" key={axis}>
            {t(`appearance.${axis}`)}
            <input
              type="range"
              min={0}
              max={axis === 'hue' ? 359 : 100}
              value={spectrum[axis]}
              dir="ltr"
              className="appearance-color-range"
              style={{ backgroundImage: tracks[axis] }}
              onChange={(event) => {
                const next = { ...spectrum, [axis]: event.currentTarget.valueAsNumber }
                const color = toColor(next)
                setEdited({ color, spectrum: next })
                onChange(color)
              }}
            />
          </label>
        ))}
      </fieldset>
    </details>
  )
}
