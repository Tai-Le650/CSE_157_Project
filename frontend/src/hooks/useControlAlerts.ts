import { useEffect, useRef } from 'react'
import { toast } from 'sonner'
import { useAppState } from '@/hooks/useAppState'

const ALERT_TITLE_MS = 15000

// Plain-English reason for a disarm that the user did not ask for, or null when no alert is needed.
export function describeDisarm(reason: string | null): string | null {
  if (!reason || reason === 'user' || reason === 'shutdown') return null
  const [kind, detail] = reason.split(/:(.*)/s)
  if (kind === 'emergency_stop') {
    // Stops from this tab already show their own toast.
    if (detail === 'ui_button' || detail?.startsWith('websocket')) return null
    return detail === 'pyautogui_failsafe' ? 'Emergency Stop: the mouse reached a screen corner (fail-safe).' : 'Emergency Stop (global hotkey).'
  }
  const sensor = detail ? `Sensor ${detail}` : 'The sensor'
  const reasons: Record<string, string> = {
    sensor_lost: `${sensor} lost its USB connection.`,
    sensor_stalled: `${sensor} stopped sending data.`,
    sensor_disconnected: `${sensor} was disconnected.`,
    sensor_open_failed: `${sensor} could not be opened.`,
    control_session_heartbeat_lost: 'This Gesture-to-PC tab stopped answering (the browser may have paused it).',
    control_session_closed: 'The Gesture-to-PC tab that armed PC control closed or lost its connection.',
    idle_timeout: 'No action ran for the auto-disarm time set in Settings.',
    recognition_stopped: 'Live Recognition stopped.',
    mappings_changed: 'The active mapping profile changed.',
    mode_changed: 'Demo Mode was switched.',
    pc_control_disabled: 'PC control was turned off in Settings.',
    executor_error: 'A key or mouse action failed (see Recent action outcomes).',
  }
  return reasons[kind] ?? reason
}

function notifyDesktop(body: string) {
  if (typeof Notification === 'undefined' || Notification.permission !== 'granted') return
  if (document.visibilityState === 'visible' && document.hasFocus()) return
  try {
    new Notification('Gesture-to-PC: PC control disarmed', { body, tag: 'gesture-to-pc-disarm' })
  } catch {
    return
  }
}

// Ask once, from the Arm click, so a disarm can be announced while another window is in front.
export function requestDisarmNotifications() {
  if (typeof Notification === 'undefined' || Notification.permission !== 'default') return
  void Notification.requestPermission().catch(() => undefined)
}

// While armed the tab title says so; after an unexpected disarm it warns until the tab is looked at.
export function useControlAlerts() {
  const { control } = useAppState()
  const baseTitle = useRef(document.title)
  const wasArmed = useRef(false)
  const warning = useRef<ReturnType<typeof setTimeout> | null>(null)
  const armed = control?.armed ?? false
  const reason = control?.last_disarm_reason ?? null

  useEffect(() => {
    const clearWarning = () => {
      if (warning.current) clearTimeout(warning.current)
      warning.current = null
    }
    if (armed) {
      clearWarning()
      wasArmed.current = true
      document.title = `● ARMED · ${baseTitle.current}`
      return
    }
    const justDisarmed = wasArmed.current
    wasArmed.current = false
    const text = justDisarmed ? describeDisarm(reason) : null
    if (!text) {
      if (!warning.current) document.title = baseTitle.current
      return
    }
    toast.error(`PC control disarmed: ${text}`, { description: 'Gestures only preview now. Re-arm on Command Mapping when ready.', duration: ALERT_TITLE_MS })
    notifyDesktop(text)
    document.title = `⚠ DISARMED · ${baseTitle.current}`
    clearWarning()
    const restore = () => {
      clearWarning()
      if (!wasArmed.current) document.title = baseTitle.current
    }
    if (document.visibilityState === 'visible') warning.current = setTimeout(restore, ALERT_TITLE_MS)
    else {
      const onVisible = () => {
        if (document.visibilityState !== 'visible') return
        document.removeEventListener('visibilitychange', onVisible)
        warning.current = setTimeout(restore, ALERT_TITLE_MS)
      }
      document.addEventListener('visibilitychange', onVisible)
    }
  }, [armed, reason])
}
