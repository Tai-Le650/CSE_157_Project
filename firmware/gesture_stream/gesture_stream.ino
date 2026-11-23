// XIAO MG24 Sense: stream six-axis IMU data over USB serial.
// Sensor output data rate: 104 Hz. Sampling: every 10 ms (100 rows/second).
// Protocol: t_us,ax,ay,az,gx,gy,gz
// Acceleration units: g; gyroscope units: degrees/second.
//
// Why lines are sent in short groups: the board's USB bridge chip (a SAMD11) forwards serial data to
// the PC in 64-byte USB packets and only sends a partly filled packet after 10 ms without serial
// traffic. Printing one line every 10 ms never leaves that much silence, so Windows received the data
// in ~4 KB chunks about 0.7 s apart. Each sample is still read on a fixed 10 ms schedule with its own
// timestamp, but queued lines are sent back to back and the serial line then stays quiet for at least
// QUIET_US, so the bridge passes every group on promptly (about 15-40 ms after the sample was read).

#include <LSM6DS3.h>
#include <Wire.h>

LSM6DS3 imu(I2C_MODE, 0x6A);
const unsigned long SAMPLE_INTERVAL_US = 10000UL; // 100 Hz host read cadence
const unsigned long QUIET_US = 15000UL;           // longer than the bridge's 10 ms flush timeout
const unsigned long BYTE_US = 87UL;               // one byte (10 bits on the wire) at 115200 baud
const uint8_t QUEUE_LEN = 16;

struct Reading {
  unsigned long t_us;
  float ax, ay, az, gx, gy, gz;
};

Reading queue[QUEUE_LEN];
uint8_t queueHead = 0;
uint8_t queueCount = 0;
unsigned long nextSampleUs = 0;
unsigned long quietFromUs = 0; // estimated time the last queued byte has left the serial line
bool sending = false;

void setup() {
  Serial.begin(115200);

  // Turn on the onboard IMU supply on the XIAO MG24 Sense.
  pinMode(PD5, OUTPUT);
  digitalWrite(PD5, HIGH);
  delay(300);

  // Configure BEFORE imu.begin().
  imu.settings.accelSampleRate = 104;
  imu.settings.gyroSampleRate = 104;
  imu.settings.accelRange = 16;
  imu.settings.gyroRange = 2000;

  if (imu.begin() != 0) {
    Serial.println("ERROR: IMU initialization failed");
    while (true) {
      delay(1000);
    }
  }

  size_t sent = Serial.println("t_us,ax,ay,az,gx,gy,gz");
  nextSampleUs = micros();
  quietFromUs = nextSampleUs + sent * BYTE_US;
}

void readSample(unsigned long now) {
  if (queueCount == QUEUE_LEN) {
    // Not expected (the serial line is under half busy); keep the newest data.
    queueHead = (queueHead + 1) % QUEUE_LEN;
    queueCount--;
  }
  Reading &r = queue[(queueHead + queueCount) % QUEUE_LEN];
  r.t_us = now;
  r.ax = imu.readFloatAccelX();
  r.ay = imu.readFloatAccelY();
  r.az = imu.readFloatAccelZ();
  r.gx = imu.readFloatGyroX();
  r.gy = imu.readFloatGyroY();
  r.gz = imu.readFloatGyroZ();
  queueCount++;
}

// Keep each record on one complete newline-terminated CSV line. Returns the bytes written.
size_t sendReading(const Reading &r) {
  size_t sent = Serial.print(r.t_us);
  sent += Serial.print(',');
  sent += Serial.print(r.ax, 3);
  sent += Serial.print(',');
  sent += Serial.print(r.ay, 3);
  sent += Serial.print(',');
  sent += Serial.print(r.az, 3);
  sent += Serial.print(',');
  sent += Serial.print(r.gx, 3);
  sent += Serial.print(',');
  sent += Serial.print(r.gy, 3);
  sent += Serial.print(',');
  sent += Serial.println(r.gz, 3);
  return sent;
}

void loop() {
  unsigned long now = micros();
  if ((long)(now - nextSampleUs) >= 0) {
    nextSampleUs += SAMPLE_INTERVAL_US;
    // If a read was delayed by a whole interval, restart the schedule instead of bursting catch-up samples.
    if ((long)(now - nextSampleUs) >= (long)SAMPLE_INTERVAL_US) {
      nextSampleUs = now + SAMPLE_INTERVAL_US;
    }
    readSample(now);
  }

  if (!sending && queueCount > 0 && (long)(micros() - quietFromUs) >= (long)QUIET_US) {
    sending = true;
  }
  if (sending) {
    if (queueCount == 0) {
      sending = false; // group finished; quietFromUs marks when its last byte leaves
    } else {
      // One line per pass, so a due sample is read at most one line (~5 ms) late and never skipped.
      unsigned long started = micros();
      size_t sent = sendReading(queue[queueHead]);
      queueHead = (queueHead + 1) % QUEUE_LEN;
      queueCount--;
      // Works whether Serial.print blocks or only buffers: the bytes leave at the baud rate from here on.
      if ((long)(started - quietFromUs) > 0) {
        quietFromUs = started;
      }
      quietFromUs += sent * BYTE_US;
    }
  }
}
