import { defineConfig } from '@playwright/test'
import foundation from './playwright.config'

export default defineConfig({
  ...foundation,
  testDir: './gallery',
  workers: 1,
  reporter: [['list'], ['junit', { outputFile: 'test-results/event-gallery.xml' }]],
})
