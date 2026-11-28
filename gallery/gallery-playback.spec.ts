import { expect, test } from '@playwright/test'
import { open } from 'node:fs/promises'

test('reproduz M4A e MP4 sob ação, renova o Range vencido e atravessa páginas', async ({ page, baseURL }) => {
  test.setTimeout(60_000)
  const authorization = process.env.SCRAPBOOK_TEST_AUTHORIZATION
  const clockFile = process.env.SCRAPBOOK_TEST_CLOCK_FILE
  const eventId = process.env.SCRAPBOOK_TEST_PLAYBACK_EVENT
  const audio = process.env.SCRAPBOOK_TEST_PLAYBACK_AUDIO
  const photo = process.env.SCRAPBOOK_TEST_PLAYBACK_PHOTO
  const video = process.env.SCRAPBOOK_TEST_PLAYBACK_VIDEO
  const edge = process.env.SCRAPBOOK_TEST_PLAYBACK_ORIGIN
  const initial = new Date(process.env.SCRAPBOOK_TEST_PLAYBACK_TIME ?? '')
  if (!baseURL || !authorization || !/^Development [a-f0-9]{64}$/.test(authorization) || !clockFile
    || [eventId, audio, photo, video].some(id => !id || !/^[1-9][0-9]*$/.test(id))
    || !edge || !/^http:\/\/127\.0\.0\.1:[1-9][0-9]{3,4}$/.test(edge) || !Number.isFinite(initial.getTime())) {
    throw new Error('Execute a reprodução pela stack descartável da galeria.')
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

  await setServerTime(initial)
  const basePath = `/api/v1/events/${eventId}/gallery`
  const grantPaths = [audio, video].map(id => `${basePath}/file-${id}/media-access`)
  const grants: string[] = []
  let playbackRequests = 0
  let firstVideoRangeExpired = false
  let expireNextVideoRequest = false
  let hadRange = false
  page.on('request', request => {
    const target = new URL(request.url())
    if (target.origin === baseURL && grantPaths.includes(target.pathname) && request.method() === 'POST') {
      grants.push(target.pathname)
    }
    if (target.origin === edge && /\/playback\.(m4a|mp4)$/.test(target.pathname)) {
      playbackRequests++
      if (request.headers()['range']?.startsWith('bytes=')) hadRange = true
    }
  })
  page.on('response', response => {
    const target = new URL(response.url())
    if (target.origin === edge && target.pathname.endsWith('/playback.mp4') && response.status() === 403) {
      firstVideoRangeExpired = true
    }
  })
  await page.route(`${baseURL}/api/v1/events/**`, route => route.continue({
    headers: { ...route.request().headers(), Authorization: authorization },
  }))
  await page.route(`${edge}/**`, async route => {
    if (expireNextVideoRequest && new URL(route.request().url()).pathname.endsWith('/playback.mp4')) {
      expireNextVideoRequest = false
      await setServerTime(new Date(initial.getTime() + 121_000))
    }
    await route.continue()
  })

  await page.goto(`/meus-eventos/${eventId}/lembrancas`)
  const gallery = page.getByRole('region', { name: 'Galeria de lembranças' })
  const testimonials = gallery.getByRole('button', { name: 'Depoimentos' })
  await testimonials.click()
  const audioCard = gallery.locator(`#gallery-item-file-${audio}`)
  await audioCard.focus()
  await audioCard.press('Enter')
  const viewer = page.getByRole('region', { name: 'Visualizar lembrança' })
  const play = viewer.getByRole('button', { name: 'Reproduzir', exact: true })
  const pause = viewer.getByRole('button', { name: 'Pausar', exact: true })
  const next = viewer.getByRole('button', { name: 'Próximo', exact: true })
  const previous = viewer.getByRole('button', { name: 'Anterior', exact: true })
  const back = viewer.getByRole('button', { name: 'Voltar à galeria' })
  const audioElement = viewer.locator('audio')
  const videoElement = viewer.locator('video')

  await expect(play).toBeEnabled()
  expect(grants).toHaveLength(0)
  expect(playbackRequests).toBe(0)
  const playbackStart = performance.now()
  await play.click()
  await expect.poll(async () => await audioElement.evaluate(node => {
    const media = node as HTMLMediaElement
    return !media.paused && media.currentTime > 0
  })).toBe(true)
  const audioStartMs = performance.now() - playbackStart
  expect(grants).toEqual([grantPaths[0]])
  await pause.click()
  await expect.poll(async () => await audioElement.evaluate(node => (node as HTMLMediaElement).paused)).toBe(true)

  const position = viewer.getByRole('slider', { name: 'Posição de reprodução' })
  await expect(position).toBeEnabled()
  await position.press('Home')
  await expect.poll(async () => await audioElement.evaluate(node => !(node as HTMLMediaElement).seeking)).toBe(true)
  await audioElement.evaluate(node => {
    node.addEventListener('seeked', () => node.setAttribute('data-fixture-seeked', 'true'), { once: true })
  })
  const seekStart = performance.now()
  await position.press('ArrowRight')
  await expect(audioElement).toHaveAttribute('data-fixture-seeked', 'true')
  await expect.poll(async () => await audioElement.evaluate(node => (node as HTMLMediaElement).currentTime)).toBeGreaterThan(0)
  const seekMs = performance.now() - seekStart
  const known = await audioElement.evaluate(node => (node as HTMLMediaElement).currentTime)
  await audioElement.dispatchEvent('error')
  const retry = viewer.getByRole('button', { name: 'Tentar novamente' })
  await expect(retry).toBeEnabled()
  await retry.click()
  await expect.poll(async () => await audioElement.evaluate(node => (node as HTMLMediaElement).currentTime)).toBeGreaterThanOrEqual(known)
  expect(grants).toEqual([grantPaths[0], grantPaths[0]])

  const isNextPage = (url: URL) => url.origin === baseURL && url.pathname === basePath && url.searchParams.has('cursor')
  let releasePage: () => void = () => {}
  const pendingPage = new Promise<void>(resolve => { releasePage = resolve })
  await page.route(isNextPage, async route => {
    await pendingPage
    await route.fallback()
  })
  try {
    await expect(viewer.locator('audio[src]')).toHaveCount(1)
    await next.click()
    await expect(viewer.locator('audio[src]')).toHaveCount(0)
    await expect(viewer.getByText('Consultando a sequência…')).toBeVisible()
  } finally {
    releasePage()
  }
  await page.unroute(isNextPage)
  await expect(viewer.getByText('vídeo', { exact: true })).toBeVisible()
  await expect(play).toBeEnabled()
  await expect(viewer.locator('audio[src]')).toHaveCount(0)
  expect(grants).toHaveLength(2)
  await previous.click()
  await expect(viewer.getByText('áudio', { exact: true })).toBeVisible()
  await expect(play).toBeEnabled()
  expect(grants).toHaveLength(2)
  await next.click()
  await expect(viewer.getByText('vídeo', { exact: true })).toBeVisible()

  expireNextVideoRequest = true
  await play.click()
  await expect(retry).toBeEnabled()
  expect(firstVideoRangeExpired).toBe(true)
  const videoStart = performance.now()
  await retry.click()
  await expect.poll(async () => await videoElement.evaluate(node => {
    const media = node as HTMLMediaElement
    return !media.paused && media.currentTime > 0
  })).toBe(true)
  const videoStartMs = performance.now() - videoStart
  expect(grants).toEqual([grantPaths[0], grantPaths[0], grantPaths[1], grantPaths[1]])
  expect(hadRange).toBe(true)
  await expect.poll(async () => await videoElement.evaluate(node => (node as HTMLMediaElement).ended)).toBe(true)
  await expect(viewer.getByText('vídeo', { exact: true })).toBeVisible()
  await expect(viewer.getByRole('link', { name: /download|baixar/i })).toHaveCount(0)
  expect(await videoElement.evaluate(node => (node as HTMLVideoElement).controls)).toBe(false)

  await back.click()
  await expect(testimonials).toHaveAttribute('aria-pressed', 'true')
  await expect(audioCard).toBeFocused()

  await gallery.getByRole('button', { name: 'Tudo', exact: true }).click()
  await audioCard.press('Enter')
  await expect(play).toBeEnabled()
  await previous.click()
  await expect(viewer.getByText('Depoimento da sequência 9', { exact: true })).toBeVisible()
  await next.click()
  await expect(play).toBeEnabled()
  await next.click()
  await expect(viewer.getByText('foto', { exact: true })).toBeVisible()
  await expect(viewer.getByRole('img', { name: /^Foto de / })).toBeVisible()
  expect(grants).toHaveLength(4)
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)

  console.log(`Medições locais em ms: início de áudio=${audioStartMs.toFixed(1)}, busca=${seekMs.toFixed(1)}, início de vídeo após renovação=${videoStartMs.toFixed(1)}.`)
})
