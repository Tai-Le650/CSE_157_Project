import type { ConnectionState } from '@/services/ws'
import type {
  ActionOutcome,
  ActivityEntry,
  AppSettings,
  ControlState,
  Detection,
  RecognitionState,
  RecorderSnapshot,
  SensorState,
  Snapshot,
  SystemStatus,
  TrainingJob,
  TrainingSnapshot,
} from '@/types/api'

export interface AppState {
  connection: ConnectionState
  clientId: string | null
  loaded: boolean
  status: SystemStatus | null
  sensors: SensorState[]
  control: ControlState | null
  settings: AppSettings | null
  log: ActivityEntry[]
  recorder: RecorderSnapshot | null
  training: TrainingSnapshot | null
  recognition: RecognitionState | null
  detections: Detection[]
}

export type Action =
  | { kind: 'connection'; value: ConnectionState }
  | { kind: 'hello'; clientId: string; snapshot: Snapshot }
  | { kind: 'status'; value: SystemStatus }
  | { kind: 'control'; value: ControlState }
  | { kind: 'settings'; value: AppSettings }
  | { kind: 'sensors'; value: SensorState[] }
  | { kind: 'log'; value: ActivityEntry }
  | { kind: 'recorder'; value: RecorderSnapshot }
  | { kind: 'training'; value: TrainingJob }
  | { kind: 'recognition'; value: RecognitionState }
  | { kind: 'detection'; value: Detection }
  | { kind: 'action'; value: ActionOutcome }

export const initial: AppState = {
  connection: 'connecting',
  clientId: null,
  loaded: false,
  status: null,
  sensors: [],
  control: null,
  settings: null,
  log: [],
  recorder: null,
  training: null,
  recognition: null,
  detections: [],
}

// A detection is first reported as "queued"; the executor's result (executed, blocked + reason) arrives on
// the actions topic, sometimes before the detection itself.
function withResult(detection: Detection, history: ActionOutcome[] | undefined): Detection {
  const result = history?.filter((h) => h.detection_id === detection.detection_id).at(-1)
  return result ? { ...detection, outcome: result.outcome, reason: result.reason } : detection
}

export function reduce(state: AppState, action: Action): AppState {
  switch (action.kind) {
    case 'connection':
      return { ...state, connection: action.value, clientId: action.value === 'open' ? state.clientId : null }
    case 'hello': {
      const s = action.snapshot
      return {
        ...state,
        loaded: true,
        clientId: action.clientId,
        status: s.status,
        sensors: s.sensors,
        control: s.control,
        settings: s.settings,
        log: s.recent_log ?? [],
        recorder: s.recorder ?? null,
        training: s.training ?? null,
        recognition: s.recognition ?? null,
        detections: (s.recognition?.detections ?? []).map((d) => withResult(d, s.control?.history)),
      }
    }
    case 'status':
      return { ...state, status: action.value }
    case 'control':
      return { ...state, control: action.value }
    case 'settings':
      return { ...state, settings: action.value }
    case 'sensors':
      return { ...state, sensors: action.value }
    case 'log':
      return { ...state, log: [...state.log.slice(-199), action.value] }
    case 'recorder':
      return { ...state, recorder: action.value }
    case 'training': {
      const job = action.value
      const recent = [job, ...(state.training?.recent ?? []).filter((j) => j.job_id !== job.job_id)].slice(0, 10)
      const active = job.status === 'running' ? job : state.training?.active_job?.job_id === job.job_id ? null : state.training?.active_job ?? null
      return { ...state, training: { active_job: active, recent } }
    }
    case 'recognition':
      return { ...state, recognition: action.value }
    case 'detection':
      return { ...state, detections: [...state.detections.slice(-49), withResult(action.value, state.control?.history)] }
    case 'action': {
      const result = action.value
      const detections = result.detection_id
        ? state.detections.map((d) => (d.detection_id === result.detection_id ? { ...d, outcome: result.outcome, reason: result.reason } : d))
        : state.detections
      if (!state.control) return { ...state, detections }
      const history = [...state.control.history.slice(-49), result]
      return { ...state, detections, control: { ...state.control, history } }
    }
    default:
      return state
  }
}
