import { expect, test } from '@playwright/test'

test('reagenda pela F03 em outra aba e limpa o player antes da confirmação de status', async ({ context, page, baseURL }) => {
  test.setTimeout(60_000)
  const event = process.env.SCRAPBOOK_TEST_CLOSURE_EVENT
  const audio = process.env.SCRAPBOOK_TEST_CLOSURE_AUDIO
  const date = process.env.SCRAPBOOK_TEST_CLOSURE_DATE
  const authorization = process.env.SCRAPBOOK_TEST_AUTHORIZATION
  if (!baseURL || !event || !audio || !date || !authorization
    || !/^[1-9][0-9]*$/.test(event) || !/^[1-9][0-9]*$/.test(audio)
    || !/^\d{4}-\d{2}-\d{2}$/.test(date) || !/^Development [a-f0-9]{64}$/.test(authorization)) {
    throw new Error('Execute o teste pela stack descartável de fechamento.')
  }

  const api = `/api/v1/events/${event}`
  const path = `/meus-eventos/${event}`
  const headers = { Authorization: authorization, Origin: baseURL }
  await context.route(`${baseURL}/api/v1/events/**`, route => route.continue({
    headers: { ...route.request().headers(), Authorization: authorization },
  }))
  const editor = await context.newPage()
  await editor.goto(path)
  await editor.getByLabel('Modo de abertura').selectOption('scheduled')
  await editor.getByLabel('Data de abertura das lembranças').fill(date)
  await editor.getByRole('button', { name: 'Salvar abertura' }).click()
  const confirm = editor.getByRole('button', { name: 'Confirmar mudança' })
  await expect(confirm).toBeVisible()

  await page.addInitScript(() => {
    Object.defineProperty(document, 'hidden', { get: () => false, configurable: true })
  })
  await page.goto(path + '/lembrancas')
  const gallery = page.getByRole('region', { name: 'Galeria de lembranças' })
  await gallery.locator(`#gallery-item-file-${audio}`).press('Enter')
  const viewer = page.getByRole('region', { name: 'Visualizar lembrança' })
  await viewer.getByRole('button', { name: 'Reproduzir', exact: true }).click()
  const player = viewer.locator('audio')
  await expect.poll(async () => await player.evaluate(node => !(node as HTMLAudioElement).paused)).toBe(true)

  let unblocked: () => void = () => {}
  const gate = new Promise<void>(resolve => { unblocked = resolve })
  await page.route(url => url.origin === baseURL && url.pathname === api + '/opening-status', async route => {
    await gate
    await route.fallback()
  })
  const saved = editor.waitForResponse(response => new URL(response.url()).pathname === api + '/opening-policy'
    && response.request().method() === 'PUT')
  await confirm.click()
  const result = await saved
  expect(result.status()).toBe(200)
  const updated = await result.json()

  try {
    await expect(page.getByText('Verificando a abertura…')).toBeVisible()
    await expect(viewer).toHaveCount(0)
    await expect(page.locator('audio[src], video[src], img[src*="Signature="]')).toHaveCount(0)
    unblocked()
    const timer = page.getByRole('timer', { name: 'Tempo até a abertura' })
    await expect(timer).toBeVisible()
    await expect(gallery).toHaveCount(0)

    for (const suffix of ['/gallery', `/gallery/file-${audio}`]) {
      expect((await page.request.get(api + suffix, { headers })).status()).toBe(403)
    }
    expect((await page.request.post(api + `/gallery/file-${audio}/media-access`, {
      headers, data: { variant: 'playback' },
    })).status()).toBe(403)

    await page.evaluate(() => {
      window.dispatchEvent(new PageTransitionEvent('pagehide', { persisted: true }))
      window.dispatchEvent(new PageTransitionEvent('pageshow', { persisted: true }))
      window.dispatchEvent(new Event('focus'))
    })
    await expect(timer).toBeVisible()
    await expect(viewer).toHaveCount(0)
    await expect(page.locator('audio[src], video[src], img[src*="Signature="]')).toHaveCount(0)
  } finally {
    unblocked()
    const reopened = await page.request.put(api + '/opening-policy', {
      headers, data: { mode: 'immediate', opensOn: null, expectedVersion: updated.version },
    })
    expect(reopened.status()).toBe(200)
    await editor.close()
  }
})
