import { expect, test, type Page } from '@playwright/test'

async function waitForConnection(page: Page) {
  await expect(page.getByRole('note', { name: 'Online version' })).toBeVisible()
  await expect(page.getByText(/Connecting to the online demo|Connecting to the Gesture-to-PC backend/)).toHaveCount(0)
}

function storedToken(page: Page): Promise<string | null> {
  return page.evaluate(() => window.localStorage.getItem('gesture-to-pc.session-token'))
}

test('online version: private sandbox per visitor, real-board mode first, Demo Mode streams a simulated sensor', async ({ page, browser }) => {
  const errors: string[] = []
  page.on('pageerror', (error) => errors.push(error.message))

  await test.step('the banner explains the online version and links to the local app', async () => {
    await page.goto('/')
    await waitForConnection(page)
    await expect(page.getByRole('note', { name: 'Online version' })).toContainText('connect your XIAO board')
    await expect(page.getByRole('link', { name: /run it on your own PC/ })).toHaveAttribute('href', 'https://example.org/gesture-to-pc')
  })

  await test.step('a new visitor connects a board through the browser, not through a COM port', async () => {
    await page.getByRole('navigation').getByRole('link', { name: 'Sensor Connections', exact: true }).click()
    await expect(page.getByText('Connect a board through this browser')).toBeVisible()
    await expect(page.getByRole('button', { name: 'Choose board and connect' })).toBeVisible()
    await expect(page.getByText('COM port', { exact: true })).toHaveCount(0)
  })

  await test.step('Settings can turn Demo Mode on but cannot change the data folder', async () => {
    await page.goto('/settings')
    await waitForConnection(page)
    await expect(page.getByText('Storage', { exact: true })).toHaveCount(0)
    await page.getByRole('switch', { name: /^Demo Mode/ }).click()
    await page.getByRole('button', { name: 'Enable Demo Mode', exact: true }).click()
    await expect(page.getByRole('switch', { name: /^Demo Mode/ })).toBeChecked()
    await expect(page.getByRole('note', { name: 'Online version' })).toContainText('every keyboard/mouse action are simulated')
  })

  await test.step('a simulated sensor connects and streams live data', async () => {
    await page.getByRole('navigation').getByRole('link', { name: 'Sensor Connections', exact: true }).click()
    await page.getByRole('button', { name: 'Connect simulated sensor' }).click()
    await expect(page.getByText('DEMO-1').first()).toBeVisible({ timeout: 20_000 })
    await page.getByRole('navigation').getByRole('link', { name: 'Live Sensor Data', exact: true }).click()
    await expect(page.locator('.uplot canvas').first()).toBeVisible()
  })

  await test.step('a second visitor gets a separate, empty sandbox in real-board mode', async () => {
    const other = await browser.newContext()
    try {
      const otherPage = await other.newPage()
      await otherPage.goto('/sensors')
      await waitForConnection(otherPage)
      await expect(otherPage.getByRole('link', { name: 'No sensors connected' })).toBeVisible()
      await expect(otherPage.getByText('DEMO-1')).toHaveCount(0)
      await expect(otherPage.getByText('Connect a board through this browser')).toBeVisible()
      const [mine, theirs] = await Promise.all([storedToken(page), storedToken(otherPage)])
      expect(mine).toBeTruthy()
      expect(theirs).toBeTruthy()
      expect(mine).not.toBe(theirs)
    } finally {
      await other.close()
    }
  })

  expect(errors).toEqual([])
})
