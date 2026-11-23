import { describe, expect, it } from 'vitest'
import type { ActionOutcome, ControlState, Detection } from '@/types/api'
import { reduce, type AppState } from './appState'

const control = { armed: true, history: [] } as unknown as ControlState

const base: AppState = {
  connection: 'open',
  clientId: 'tab1',
  loaded: true,
  status: null,
  sensors: [],
  control,
  settings: null,
  log: [],
  recorder: null,
  training: null,
  recognition: null,
  detections: [],
}

const detection: Detection = { detection_id: 'd1', label: 'swipe_right', score: 0.93, at: 1, mapped_action: 'Press Alt+Left Arrow', outcome: 'queued', simulated: false, sensor_id: 'S1' }

function result(outcome: ActionOutcome['outcome'], reason: string): ActionOutcome {
  return { at: 2, label: 'swipe_right', action: null, description: 'Press Alt+Left Arrow', detection_id: 'd1', source: 'gesture', outcome, reason, workspace: 'real' }
}

describe('detection results', () => {
  it('replaces "queued" with what the executor did', () => {
    const queued = reduce(base, { kind: 'detection', value: detection })
    const done = reduce(queued, { kind: 'action', value: result('blocked', 'control_session_lost') })
    expect(done.detections[0]).toMatchObject({ outcome: 'blocked', reason: 'control_session_lost' })
    expect(done.control?.history).toHaveLength(1)
  })

  it('applies a result that arrived before its detection', () => {
    const early = reduce(base, { kind: 'action', value: result('executed', 'ok') })
    const later = reduce(early, { kind: 'detection', value: detection })
    expect(later.detections[0]).toMatchObject({ outcome: 'executed', reason: 'ok' })
  })

  it('leaves other detections alone', () => {
    const other = { ...detection, detection_id: 'd2' }
    const state = reduce(reduce(base, { kind: 'detection', value: other }), { kind: 'action', value: result('executed', 'ok') })
    expect(state.detections[0].outcome).toBe('queued')
  })
})
