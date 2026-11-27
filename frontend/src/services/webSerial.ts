import { getToken } from './api'

// A XIAO board plugged into this computer, read with the Web Serial API (Chrome and Edge) and relayed as raw bytes
// over /ws/serial/<sensor id> to the online server, which parses them exactly like a COM port it opened itself.

type Link = {
  port: SerialPort
  socket: WebSocket
  reader: ReadableStreamDefaultReader<Uint8Array<ArrayBuffer>> | null
  stopped: boolean
  pumping: Promise<void>
}

const links = new Map<string, Link>()

export function webSerialSupported(): boolean {
  return typeof navigator !== 'undefined' && navigator.serial !== undefined
}

function friendlyError(error: unknown): Error {
  if (error instanceof DOMException) {
    if (error.name === 'NotFoundError') return new Error('No board was chosen.')
    if (error.name === 'InvalidStateError') return new Error('This board is already open in this tab.')
    if (error.name === 'NetworkError') return new Error("Could not open the board's port. Close Arduino Serial Monitor/Plotter, the CLI scripts and other tabs that use it, then try again.")
    if (error.name === 'SecurityError') return new Error('This page is not allowed to use USB serial ports.')
  }
  return error instanceof Error ? error : new Error(String(error))
}

// Call from a click handler: the browser shows its port chooser only right after a user gesture.
export async function openBoard(baud: number): Promise<SerialPort> {
  if (!navigator.serial) throw new Error('This browser cannot read USB boards. Use Chrome or Edge on a computer.')
  try {
    const port = await navigator.serial.requestPort()
    await port.open({ baudRate: baud })
    return port
  } catch (error) {
    throw friendlyError(error)
  }
}

export async function closePort(port: SerialPort): Promise<void> {
  try {
    await port.close()
  } catch {
    // Already closed, or the board was unplugged.
  }
}

function finish(sensorId: string, link: Link) {
  link.stopped = true
  if (links.get(sensorId) === link) links.delete(sensorId)
  link.socket.onclose = null
  if (link.socket.readyState === WebSocket.CONNECTING || link.socket.readyState === WebSocket.OPEN) link.socket.close()
}

async function pump(sensorId: string, link: Link): Promise<void> {
  let stream = link.port.readable
  while (stream && !link.stopped) {
    const reader = stream.getReader()
    link.reader = reader
    try {
      for (;;) {
        const { value, done } = await reader.read()
        if (done) break
        if (value.byteLength && link.socket.readyState === WebSocket.OPEN) link.socket.send(value)
      }
    } catch {
      // A framing or overrun error gives the port a new readable stream; an unplugged board leaves none.
    } finally {
      reader.releaseLock()
      link.reader = null
    }
    stream = link.port.readable === stream ? null : link.port.readable
  }
  finish(sensorId, link)
  await closePort(link.port)
}

// Takes over an open port: from now on its bytes go to the server, until stopLink, the server closing the relay,
// or the board being unplugged, each of which closes the port.
export async function startLink(sensorId: string, port: SerialPort): Promise<void> {
  await stopLink(sensorId)
  const token = await getToken()
  const protocol = window.location.protocol === 'https:' ? 'wss' : 'ws'
  const socket = new WebSocket(`${protocol}://${window.location.host}/ws/serial/${encodeURIComponent(sensorId)}?token=${encodeURIComponent(token)}`)
  await new Promise<void>((resolve, reject) => {
    socket.onopen = () => resolve()
    socket.onclose = (event) => reject(new Error(`The server did not accept the board's data (${event.reason || `code ${event.code}`}).`))
  })
  const link: Link = { port, socket, reader: null, stopped: false, pumping: Promise.resolve() }
  socket.onclose = () => {
    link.stopped = true
    void link.reader?.cancel().catch(() => undefined)
  }
  links.set(sensorId, link)
  link.pumping = pump(sensorId, link)
}

export async function stopLink(sensorId: string): Promise<void> {
  const link = links.get(sensorId)
  if (!link) return
  finish(sensorId, link)
  await link.reader?.cancel().catch(() => undefined)
  await link.pumping
}
