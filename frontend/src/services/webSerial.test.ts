import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { openBoard, startLink, stopLink } from './webSerial'

vi.mock('./api', () => ({
  getToken: vi.fn(async () => 'tok'),
}))

class FakeSocket {
  static CONNECTING = 0
  static OPEN = 1
  static instances: FakeSocket[] = []
  readyState = 0
  sent: Uint8Array[] = []
  url: string
  onopen: (() => void) | null = null
  onclose: ((event: { code: number; reason: string }) => void) | null = null

  constructor(url: string) {
    this.url = url
    FakeSocket.instances.push(this)
  }

  send(data: Uint8Array) {
    this.sent.push(data)
  }

  close(code = 1000, reason = '') {
    if (this.readyState === 3) return
    this.readyState = 3
    this.onclose?.({ code, reason })
  }

  open() {
    this.readyState = 1
    this.onopen?.()
  }
}

function fakePort() {
  let controller!: ReadableStreamDefaultController<Uint8Array>
  const readable = new ReadableStream<Uint8Array>({ start: (c) => void (controller = c) })
  const port = { readable, open: vi.fn(async () => undefined), close: vi.fn(async () => undefined) }
  return {
    port,
    serialPort: port as unknown as SerialPort,
    push: (text: string) => controller.enqueue(new TextEncoder().encode(text)),
    unplug: () => controller.error(new DOMException('The device has been lost.', 'NetworkError')),
  }
}

async function linked(board: ReturnType<typeof fakePort>): Promise<FakeSocket> {
  const started = startLink('S1', board.serialPort)
  await vi.waitFor(() => expect(FakeSocket.instances).toHaveLength(1))
  const socket = FakeSocket.instances[0]
  socket.open()
  await started
  return socket
}

const text = (chunks: Uint8Array[]) => chunks.map((chunk) => new TextDecoder().decode(chunk)).join('')

beforeEach(() => {
  FakeSocket.instances = []
  vi.stubGlobal('WebSocket', FakeSocket)
})

afterEach(async () => {
  await stopLink('S1')
  vi.unstubAllGlobals()
})

describe('webSerial relay', () => {
  it('relays the board bytes to the sensor relay socket with the session token', async () => {
    const board = fakePort()
    const socket = await linked(board)
    expect(socket.url).toMatch(/\/ws\/serial\/S1\?token=tok$/)
    board.push('t_us,ax,ay,az,gx,gy,gz\n')
    board.push('1000,0.010,-0.020,0.990,0.50,-1.10,0.30\n')
    await vi.waitFor(() => expect(text(socket.sent)).toBe('t_us,ax,ay,az,gx,gy,gz\n1000,0.010,-0.020,0.990,0.50,-1.10,0.30\n'))
  })

  it('closes the port when the server closes the relay', async () => {
    const board = fakePort()
    const socket = await linked(board)
    socket.close(1008, 'too_much_data')
    await vi.waitFor(() => expect(board.port.close).toHaveBeenCalled())
  })

  it('closes the relay and the port when the board is unplugged', async () => {
    const board = fakePort()
    const socket = await linked(board)
    board.unplug()
    await vi.waitFor(() => expect(socket.readyState).toBe(3))
    await vi.waitFor(() => expect(board.port.close).toHaveBeenCalled())
  })

  it('stopLink closes the relay and releases the port', async () => {
    const board = fakePort()
    const socket = await linked(board)
    await stopLink('S1')
    expect(socket.readyState).toBe(3)
    expect(board.port.close).toHaveBeenCalled()
  })

  it('rejects when the server refuses the relay', async () => {
    const board = fakePort()
    const started = startLink('S1', board.serialPort)
    await vi.waitFor(() => expect(FakeSocket.instances).toHaveLength(1))
    FakeSocket.instances[0].close(1008, 'sensor_not_connected')
    await expect(started).rejects.toThrow(/sensor_not_connected/)
  })
})

describe('openBoard', () => {
  it('explains when the browser has no Web Serial', async () => {
    vi.stubGlobal('navigator', {})
    await expect(openBoard(115200)).rejects.toThrow(/Chrome or Edge/)
  })

  it('turns chooser and busy-port errors into readable messages', async () => {
    const busy = { open: vi.fn(async () => Promise.reject(new DOMException('Failed to open serial port.', 'NetworkError'))) }
    const requestPort = vi.fn()
    requestPort.mockRejectedValueOnce(new DOMException('No port selected by the user.', 'NotFoundError'))
    requestPort.mockResolvedValueOnce(busy)
    vi.stubGlobal('navigator', { serial: { requestPort } })
    await expect(openBoard(115200)).rejects.toThrow('No board was chosen.')
    await expect(openBoard(115200)).rejects.toThrow(/Serial Monitor/)
    expect(busy.open).toHaveBeenCalledWith({ baudRate: 115200 })
  })
})
