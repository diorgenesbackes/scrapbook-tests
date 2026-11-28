import { expect, test } from '@playwright/test'
import { open } from 'node:fs/promises'

test('protege a galeria fechada, percorre as páginas e retorna ao depoimento', async ({ page }) => {
  const authorization = process.env.SCRAPBOOK_TEST_AUTHORIZATION
  const clockFile = process.env.SCRAPBOOK_TEST_CLOCK_FILE
  const eventId = process.env.SCRAPBOOK_TEST_GALLERY_EVENT_ID
  if (!authorization || !/^Development [a-f0-9]{64}$/.test(authorization)
    || !clockFile || !eventId || !/^[1-9][0-9]*$/.test(eventId)) {
    throw new Error('Execute a jornada pela stack descartável da galeria.')
  }

  async function setServerTime(value: string) {
    const file = await open(clockFile!, 'r+')
    try {
      await file.write(new Date(value).toISOString(), 0, 'ascii')
      await file.sync()
    } finally {
      await file.close()
    }
  }

  const before = '2028-01-02T02:59:58Z'
  let galleryRequests = 0
  page.on('request', request => {
    if (new URL(request.url()).pathname.includes('/gallery')) galleryRequests++
  })
  await setServerTime(before)
  await page.setExtraHTTPHeaders({ Authorization: authorization })
  await page.clock.install({ time: new Date('2041-03-01T12:00:00Z') })
  await page.clock.pauseAt(new Date('2041-03-01T12:01:00Z'))
  await page.goto('/meus-eventos/' + eventId + '/lembrancas')

  const timer = page.getByRole('timer', { name: 'Tempo até a abertura' })
  const gallery = page.getByRole('region', { name: 'Galeria de lembranças' })
  await expect(timer).toBeVisible()
  await expect(page.getByText('Remetente do conjunto')).toHaveCount(0)
  await expect(gallery).toHaveCount(0)
  expect(galleryRequests).toBe(0)
  await setServerTime('2028-01-02T03:00:00Z')
  await page.clock.runFor(2_010)
  await expect(gallery).toBeVisible()
  await expect(timer).toHaveCount(0)

  await expect(gallery.getByText('Legenda do conjunto', { exact: true })).toHaveCount(1)
  await gallery.getByRole('button', { name: 'Próxima página' }).click()
  await expect(gallery.getByText('Legenda do conjunto', { exact: true })).toHaveCount(3)
  await expect(gallery.getByText('Processando', { exact: true })).toBeVisible()
  await expect(gallery.getByText('Mídia temporariamente indisponível.', { exact: true })).toHaveCount(2)
  await gallery.getByRole('button', { name: 'Momentos' }).click()
  await expect(gallery.getByText('Legenda do conjunto', { exact: true })).toHaveCount(4)

  const testimonials = gallery.getByRole('button', { name: 'Depoimentos' })
  await testimonials.click()
  await expect(testimonials).toHaveAttribute('aria-pressed', 'true')
  const text = gallery.getByRole('button', { name: 'Abrir depoimento em texto de Remetente 1', exact: true })
  await text.focus()
  await page.keyboard.press('Enter')
  await expect(page.getByRole('heading', { name: 'Visualizar lembrança' })).toBeVisible()
  await expect(page.getByText('Depoimento sintético 1', { exact: true })).toBeVisible()
  const verifiedDetail = page.waitForResponse(response =>
    /\/gallery\/text-[1-9][0-9]*$/.test(new URL(response.url()).pathname) && response.status() === 200)
  await page.evaluate(() => window.dispatchEvent(new Event('focus')))
  await verifiedDetail
  await expect(page.getByText('Depoimento sintético 1', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Voltar à galeria' }).click()
  await expect(testimonials).toHaveAttribute('aria-pressed', 'true')
  await expect(text).toBeFocused()
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)

  await setServerTime(before)
  await page.clock.runFor(15_010)
  await expect(timer).toBeVisible()
  await expect(gallery).toHaveCount(0)
  await expect(page.getByText('Depoimento sintético 1', { exact: true })).toHaveCount(0)
})
