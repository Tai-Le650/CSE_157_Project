// The parts of the Web Serial API (Chrome and Edge on a computer) that services/webSerial.ts uses.
// TypeScript's DOM library leaves the API out because only Chromium browsers ship it.
interface SerialOptions {
  baudRate: number
}

interface SerialPort extends EventTarget {
  readonly readable: ReadableStream<Uint8Array<ArrayBuffer>> | null
  open(options: SerialOptions): Promise<void>
  close(): Promise<void>
}

interface Serial extends EventTarget {
  requestPort(): Promise<SerialPort>
}

interface Navigator {
  readonly serial?: Serial
}
