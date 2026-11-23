import { createContext, useContext, useEffect, useReducer, type ReactNode } from 'react'
import { wsClient } from '@/services/ws'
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
  WsEnvelope,
} from '@/types/api'
import { initial, reduce, type AppState } from './appState'

export type { AppState } from './appState'

const StateContext = createContext<AppState>(initial)

const BASE_TOPICS = ['status', 'connections', 'log', 'recorder', 'training', 'predictions', 'detections', 'actions']

export function AppStateProvider({ children }: { children: ReactNode }) {
  const [state, dispatch] = useReducer(reduce, initial)

  useEffect(() => {
    const handlers: Record<string, (message: WsEnvelope) => void> = {
      status: (m) => {
        if (m.type === 'hello') {
          const data = m.data as { client_id: string; snapshot: Snapshot }
          dispatch({ kind: 'hello', clientId: data.client_id, snapshot: data.snapshot })
        } else if (m.type === 'status') dispatch({ kind: 'status', value: m.data as SystemStatus })
        else if (m.type === 'control') dispatch({ kind: 'control', value: m.data as ControlState })
        else if (m.type === 'settings') dispatch({ kind: 'settings', value: m.data as AppSettings })
      },
      connections: (m) => dispatch({ kind: 'sensors', value: (m.data as { sensors: SensorState[] }).sensors }),
      log: (m) => dispatch({ kind: 'log', value: m.data as ActivityEntry }),
      recorder: (m) => dispatch({ kind: 'recorder', value: m.data as RecorderSnapshot }),
      training: (m) => dispatch({ kind: 'training', value: m.data as TrainingJob }),
      predictions: (m) => {
        if (m.type === 'recognition') dispatch({ kind: 'recognition', value: m.data as RecognitionState })
      },
      detections: (m) => dispatch({ kind: 'detection', value: m.data as Detection }),
      actions: (m) => dispatch({ kind: 'action', value: m.data as ActionOutcome }),
    }
    const unsubscribers = BASE_TOPICS.map((topic) => wsClient.subscribe(topic, handlers[topic]))
    const unsubscribeState = wsClient.onState((value) => dispatch({ kind: 'connection', value }))
    wsClient.start()
    return () => {
      unsubscribers.forEach((fn) => fn())
      unsubscribeState()
    }
  }, [])

  return <StateContext.Provider value={state}>{children}</StateContext.Provider>
}

export function useAppState(): AppState {
  return useContext(StateContext)
}

export function useWorkspaceIsDemo(): boolean {
  const { status, settings } = useAppState()
  return status?.workspace === 'demo' || settings?.demo_mode === true
}

export function useStreamingSensors(): SensorState[] {
  return useAppState().sensors.filter((s) => s.status === 'streaming')
}
