import { expect, test } from '@playwright/test'
import { open } from 'node:fs/promises'

test('exibe foto privada, renova a imagem vencida e limpa a mídia ao fechar', async ({ page, baseURL }) => {
  const authorization = process.env.SCRAPBOOK_TEST_AUTHORIZATION
  const clockFile = process.env.SCRAPBOOK_TEST_CLOCK_FILE
  const eventId = process.env.SCRAPBOOK_TEST_PHOTO_EVENT_ID
  const fileId = process.env.SCRAPBOOK_TEST_PHOTO_FILE_ID
  const secondFileId = process.env.SCRAPBOOK_TEST_SECOND_PHOTO_FILE_ID
  const mediaOrigin = process.env.SCRAPBOOK_TEST_PHOTO_ORIGIN
  const initialTime = new Date(process.env.SCRAPBOOK_TEST_PHOTO_TIME ?? '')
  if (!baseURL || !authorization || !/^Development [a-f0-9]{64}$/.test(authorization)
    || !clockFile || !eventId || !/^[1-9][0-9]*$/.test(eventId)
    || !fileId || !/^[1-9][0-9]*$/.test(fileId)
    || !secondFileId || !/^[1-9][0-9]*$/.test(secondFileId)
    || !mediaOrigin || !/^http:\/\/127\.0\.0\.1:[1-9][0-9]{3,4}$/.test(mediaOrigin)
    || !Number.isFinite(initialTime.getTime())) {
    throw new Error('Execute o teste de fotos pela stack descartável da F11.')
  }

  async function setServerTime(value: Date) {
    const file = await open(clockFile!, 'r+')
    try {
      await file.write(value.toISOString(), 0, 'ascii')
      await file.sync()
    } finally {
      await file.close()
    }
  }

  const caption = 'Legenda sintética de um momento com fotos'
  const grantPath = `/api/v1/events/${eventId}/gallery/file-${fileId}/media-access`
  let grants = 0
  let photosWithoutCredentials = true
  page.on('request', request => {
    const target = new URL(request.url())
    if (target.origin === mediaOrigin && request.headers()['authorization']) photosWithoutCredentials = false
    if (target.origin === baseURL && target.pathname === grantPath && request.method() === 'POST') grants++
  })
  await page.route(`${baseURL}/api/v1/events/**`, route => route.continue({
    headers: { ...route.request().headers(), Authorization: authorization },
  }))
  await setServerTime(initialTime)
  const deviceTime = initialTime.getTime() + 21_600_000
  await page.clock.install({ time: new Date(deviceTime) })
  await page.clock.pauseAt(new Date(deviceTime + 1_000))
  await page.goto(`/meus-eventos/${eventId}/lembrancas`)

  const gallery = page.getByRole('region', { name: 'Galeria de lembranças' })
  const moments = gallery.getByRole('button', { name: 'Momentos' })
  await moments.click()
  const card = gallery.getByRole('listitem').filter({ has: page.locator(`#gallery-item-file-${fileId}`) })
  const thumbnail = card.locator('img')
  await expect(card.getByText(caption)).toBeVisible()
  await expect.poll(async () => await thumbnail.evaluate(image => (image as HTMLImageElement).naturalWidth)).toBe(200)
  expect(grants).toBe(0)

  const openPhoto = card.getByRole('button', { name: /Abrir foto/ })
  await openPhoto.focus()
  await page.keyboard.press('Enter')
  const viewer = page.getByRole('region', { name: 'Visualizar lembrança' })
  const image = viewer.locator('img')
  await expect(viewer.getByText(caption)).toBeVisible()
  await expect.poll(async () => await image.evaluate(node => (node as HTMLImageElement).naturalHeight)).toBe(2048)
  await expect(image).toHaveAttribute('referrerpolicy', 'no-referrer')
  expect(grants).toBe(1)
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)

  await setServerTime(new Date(initialTime.getTime() + 122_000))
  await page.clock.fastForward(122_000)
  const retry = viewer.getByRole('button', { name: /Tentar novamente/ })
  await expect(retry).toBeVisible()
  expect(grants).toBe(1)
  await retry.click()
  await expect.poll(async () => await image.evaluate(node => (node as HTMLImageElement).naturalHeight)).toBe(2048)
  expect(grants).toBe(2)

  await viewer.getByRole('button', { name: 'Voltar à galeria' }).click()
  await expect(moments).toHaveAttribute('aria-pressed', 'true')
  await expect(openPhoto).toBeFocused()
  await gallery.getByRole('button', { name: 'Atualizar miniaturas' }).click()
  await expect(thumbnail).toBeVisible()
  const second = gallery.locator(`#gallery-item-file-${secondFileId}`)
  await second.scrollIntoViewIfNeeded()
  await second.focus()
  await second.press('Enter')
  await expect.poll(async () => await image.evaluate(node => (node as HTMLImageElement).naturalHeight)).toBe(64)
  await viewer.getByRole('button', { name: 'Voltar à galeria' }).click()
  await expect(second).toBeFocused()
  await expect(second).toBeInViewport()

  await openPhoto.press('Enter')
  await expect.poll(async () => await image.evaluate(node => (node as HTMLImageElement).naturalHeight)).toBe(2048)
  expect(photosWithoutCredentials).toBe(true)

  const eventPath = `/api/v1/events/${eventId}`
  const event = await page.request.get(eventPath, { headers: { Authorization: authorization } })
  expect(event.status()).toBe(200)
  const current = await event.json()
  const future = new Date(initialTime.getTime() + 172_800_000).toISOString().slice(0, 10)
  const closing = await page.request.put(eventPath + '/opening-policy', {
    headers: { Authorization: authorization, Origin: baseURL },
    data: { mode: 'scheduled', opensOn: future, expectedVersion: current.version },
  })
  expect(closing.status()).toBe(200)
  const closed = await closing.json()
  try {
    await page.evaluate(() => window.dispatchEvent(new Event('focus')))
    await expect(page.getByRole('timer', { name: 'Tempo até a abertura' })).toBeVisible()
    await expect(viewer).toHaveCount(0)
    await expect(gallery).toHaveCount(0)
    await expect(page.locator('img[src*="Key-Pair-Id"]')).toHaveCount(0)
  } finally {
    const reopen = await page.request.put(eventPath + '/opening-policy', {
      headers: { Authorization: authorization, Origin: baseURL },
      data: { mode: 'immediate', opensOn: null, expectedVersion: closed.version },
    })
    expect(reopen.status()).toBe(200)
  }
})
