import { act, fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { useForm } from 'react-hook-form'
import { I18nextProvider } from 'react-i18next'
import { expect, test, vi } from 'vitest'
import { BranchLocation } from '@/features/merchants/branch-location'
import { WorkingHoursEditor } from '@/features/merchants/form-fields'
import type { HoursDraft } from '@/features/merchants/forms'
import en from '@/features/merchants/en.json'
import { createI18n } from '@/i18n'

function testLocale() {
  const locale = createI18n('en')
  locale.addResourceBundle('en', 'translation', { manage: en }, true)
  return locale
}

function Coordinates() {
  const form = useForm({ defaultValues: { latitude: '31.4', longitude: '35.2' } })
  return (
    <BranchLocation bind={(key) => ({ field: form.register(key) })} setCoordinate={form.setValue} />
  )
}

test('device location is opt-in and delayed results cannot override manual coordinates', async () => {
  const callbacks: { success: PositionCallback; error?: PositionErrorCallback | null }[] = []
  const position: GeolocationPosition = {
    coords: {
      latitude: 31.5,
      longitude: 35.1,
      accuracy: 12.3,
      altitude: null,
      altitudeAccuracy: null,
      heading: null,
      speed: null,
      toJSON: () => ({}),
    },
    timestamp: 1,
    toJSON: () => ({}),
  }
  const getCurrentPosition: Geolocation['getCurrentPosition'] = vi.fn((success, error, options) => {
    expect(options).toEqual({ enableHighAccuracy: true, maximumAge: 0, timeout: 10_000 })
    callbacks.push({ success, error })
  })
  vi.stubGlobal('isSecureContext', true)
  const previous = Object.getOwnPropertyDescriptor(navigator, 'geolocation')
  Object.defineProperty(navigator, 'geolocation', {
    configurable: true,
    value: { getCurrentPosition },
  })
  try {
    const user = userEvent.setup()
    render(
      <I18nextProvider i18n={testLocale()}>
        <Coordinates />
      </I18nextProvider>,
    )
    const button = screen.getByRole('button', { name: 'Use my current location' })
    expect(callbacks).toHaveLength(0)
    await user.click(button)
    expect(callbacks).toHaveLength(1)
    const latitude = screen.getByRole('textbox', { name: /^Latitude/ })
    await user.clear(latitude)
    await user.type(latitude, '31.7')
    act(() => callbacks[0]?.success(position))
    expect(latitude).toHaveValue('31.7')
    await user.click(button)
    act(() => callbacks[1]?.success(position))
    expect(latitude).toHaveValue('31.5000000')
    expect(screen.getByRole('status')).toHaveTextContent('Reported accuracy: 12 meters')
    const geoError: GeolocationPositionError = {
      code: 1,
      message: 'internal browser details',
      PERMISSION_DENIED: 1,
      POSITION_UNAVAILABLE: 2,
      TIMEOUT: 3,
    }
    await user.click(button)
    act(() => callbacks[2]?.error?.(geoError))
    expect(screen.getByRole('status')).toHaveTextContent('Location permission was denied')
    await user.click(button)
    act(() => callbacks[3]?.error?.({ ...geoError, code: 3 }))
    expect(screen.getByRole('status')).toHaveTextContent('took too long')
    expect(latitude).toHaveValue('31.5000000')
  } finally {
    if (previous) Object.defineProperty(navigator, 'geolocation', previous)
    else Reflect.deleteProperty(navigator, 'geolocation')
  }
})

test('bulk hours update selected days and retain manual and overnight values on other days', async () => {
  function Hours() {
    const [value, setValue] = useState<HoursDraft>({
      wed: [{ id: 'wed-1', opens: '07:00', closes: '15:00' }],
    })
    return <WorkingHoursEditor value={value} onChange={setValue} onBlur={() => undefined} />
  }
  const user = userEvent.setup()
  render(
    <I18nextProvider i18n={testLocale()}>
      <Hours />
    </I18nextProvider>,
  )
  const bulk = within(screen.getByRole('group', { name: 'Set hours for several days' }))
  await user.click(bulk.getByRole('button', { name: 'Select all days' }))
  expect(bulk.getAllByRole('checkbox', { checked: true })).toHaveLength(7)
  await user.click(bulk.getByRole('button', { name: 'Clear selection' }))
  await user.click(bulk.getByRole('checkbox', { name: 'Monday' }))
  await user.click(bulk.getByRole('checkbox', { name: 'Tuesday' }))
  fireEvent.change(bulk.getByLabelText('Bulk opening time'), { target: { value: '21:00' } })
  fireEvent.change(bulk.getByLabelText('Bulk closing time'), { target: { value: '02:00' } })
  await user.click(bulk.getByRole('button', { name: 'Apply hours to selected days' }))
  await user.click(bulk.getByRole('checkbox', { name: 'Tuesday' }))
  await user.click(bulk.getByRole('button', { name: 'Mark selected days closed' }))
  expect(within(screen.getByRole('group', { name: 'Monday' })).getByRole('combobox')).toHaveValue(
    'closed',
  )
  expect(
    within(screen.getByRole('group', { name: 'Tuesday' })).getByLabelText('Closes'),
  ).toHaveValue('02:00')
  expect(
    within(screen.getByRole('group', { name: 'Wednesday' })).getByLabelText('Opens'),
  ).toHaveValue('07:00')
})
