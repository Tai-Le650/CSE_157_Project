import { describe, expect, it } from 'vitest'
import { describeDisarm } from './useControlAlerts'

describe('describeDisarm', () => {
  it('explains disarms the user did not ask for', () => {
    expect(describeDisarm('sensor_lost:S1')).toBe('Sensor S1 lost its USB connection.')
    expect(describeDisarm('control_session_heartbeat_lost')).toMatch(/stopped answering/)
    expect(describeDisarm('emergency_stop:global_hotkey')).toMatch(/global hotkey/)
    expect(describeDisarm('emergency_stop:pyautogui_failsafe')).toMatch(/screen corner/)
    expect(describeDisarm('something_new')).toBe('something_new')
  })

  it('stays quiet for the user\'s own disarm and for stops pressed in this tab', () => {
    expect(describeDisarm('user')).toBeNull()
    expect(describeDisarm(null)).toBeNull()
    expect(describeDisarm('emergency_stop:ui_button')).toBeNull()
    expect(describeDisarm('emergency_stop:websocket:abc123')).toBeNull()
  })
})
