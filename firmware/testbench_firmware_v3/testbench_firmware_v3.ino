#include <Servo.h>
#include "HX711_ADC.h"
// #include <EEPROM.h>

// =====================================================================
// B.E.S.T. test bench firmware v3
//
// Telemetry line (one every REPORT_INTERVAL_MS):
//   STATE,torque,current,voltage,millis,rawCurrent,rawVoltage
//     torque      kgf.cm, straight from the load cell (no filter)
//     current     A, filtered (median of 5 + exponential filter)
//     voltage     V, filtered the same way
//     millis      ms since the board started, taken when the line is built
//     rawCurrent  A, oversampled only: the plain mean since the last line
//     rawVoltage  V, oversampled only
//
// On every connection, between INIT_BEGIN and INIT_COMPLETE, the firmware
// also sends one line per constant it was built with:
//   PARAM,name,value,unit
// The PC shows them in its serial monitor window.
// =====================================================================

enum SystemState {
  WAITING_FOR_CONNECTION,
  INITIALIZATION,
  IDLE,
  RUNNING,
  TARE,
  MAX_TORQUE_TEST,
  ERROR_STATE
};

// --- Sub-states for the torque test ---
enum TestPhase {
  NONE,
  DIRECTION_CHECK,
  STARTING,
  PULLING,
  COOLDOWN
};

TestPhase currentTestPhase = NONE;
SystemState currentState = WAITING_FOR_CONNECTION;

const int PWM_MAX = 1000;
const int PWM_MIN = 2000;

// Determined at runtime by the direction check: PWM_MAX or PWM_MIN
int PULL_PWM   = PWM_MAX;
int RETURN_PWM = PWM_MIN;

// --- Timing ---
const unsigned long REPORT_INTERVAL_MS = 50;  // one telemetry line (20 Hz). The PC assumes this value.
const unsigned long FAST_INTERVAL_MS   = 10;  // one analog sample fed to the filters (100 Hz)
const unsigned long VCC_INTERVAL_MS    = 500; // how often the supply voltage is re-measured

// --- Oversampling ---
// Each fast sample is the mean of this many ADC conversions per channel.
// One conversion takes about 0.11 ms, so 16 + 16 (+3 discarded) is about 4 ms.
const uint8_t CURRENT_OVERSAMPLE = 16;  // taken as two halves, before and after the voltage burst
const uint8_t VOLTAGE_OVERSAMPLE = 16;

// --- Filter ---
// Weight of the newest sample in the exponential filter, 0..1.
// Higher = faster and noisier. 0.4 at 100 Hz settles in a few tens of ms.
const float FILTER_ALPHA = 0.4;

const float SERVO_ARM = 1.5; //cm

// Hardware Pin Definitions
const int SERVO_PIN = 3;         // PD3
const int LOADCELL_DOUT_PIN = 6; // PD6 (DT)
const int LOADCELL_SCK_PIN = 7;  // PD7 (SCK)
const int CURRENT_PIN = A3;      // A3
const int VOLTAGE_PIN = A0;      // A0

// --- Sensor Configuration ---

// The ATmega328P's internal reference, nominally 1.1 V. It is stable but its
// exact value differs from chip to chip (1.0 to 1.2 V). To calibrate: open a
// the PC software's serial monitor, read "VCC (measured)", measure the Nano's
// 5V pin with a multimeter and set
//   BANDGAP_VOLTS = BANDGAP_VOLTS * (multimeter volts) / (VCC (measured) volts)
const float BANDGAP_VOLTS = 1.1 * 0.9964187; // Value measured 15/11/26

// Voltage Divider Constants
const float R1 = 980.0;
const float R2 = 222.6;
const float VOLTAGE_DIVIDER_RATIO = (R1 + R2) / R2;
// Hand corrections carried over from v2, where they were tuned against a fixed
// 4.75 V reference. Now that the reference is measured they probably need to be
// re-checked against a multimeter (and set to 0 if no longer needed).
const float V_OFFSET = 0.1966; //Value measured at 15/11/26 added to every voltage reading 
const float V_HIGH_THRESHOLD = 6.0;    // above this voltage...
const float V_HIGH_CORRECTION = 0.0;   // ...this much is subtracted

// ACS712 Constants
// Sensitivities at a 5 V supply: 5A module = 0.185 (V/A), 20A module = 0.100 (V/A), 30A module = 0.066 (V/A)
const float ACS712_SENSITIVITY = -0.066;
// The ACS712 is ratiometric: its zero point and its sensitivity both scale with
// its supply. Because it is powered from the same 5V pin the ADC uses as its
// reference, that scaling cancels out and one ADC count is always the same
// number of amps, whatever the supply voltage is.
const float AMPS_PER_COUNT = 5.0 / (1023.0 * ACS712_SENSITIVITY);
// Used if the zero measured at startup is implausible (sensor unplugged, current flowing)
const float CURRENT_ZERO_DEFAULT = 511.5;
const float CURRENT_ZERO_TOLERANCE = 100.0;
const unsigned int CURRENT_ZERO_SAMPLES = 600;  // about 67 ms: four full cycles of 60 Hz hum

// --- Direction check (start of the max torque test) ---
// The servo is driven to 100% for a short probe. The direction is correct if
// the torque rose AND was trending up. If only one of those is true, the
// current trend breaks the tie.
const unsigned long DIRECTION_PROBE_MS = 600;     // how long the probe lasts
const float DIRECTION_TORQUE_RISE_MIN = 0.50;     // kgf.cm: torque after the probe minus before
// A slope must be clearly above zero, otherwise sensor noise would decide its sign.
const float DIRECTION_TORQUE_SLOPE_MIN = 0.5;     // kgf.cm per second
const float DIRECTION_CURRENT_SLOPE_MIN = 0.1;    // A per second
// With fewer torque samples than this in the probe (counting the one taken
// just before it starts), the torque slope is not judged
const uint8_t DIRECTION_MIN_SAMPLES = 3;

// --- Spike-removing filter ---
// Median of the last 5 samples, then a light exponential filter.
// The median throws away isolated spikes without blurring a step; the
// exponential part smooths what is left. Together they lag by a few samples,
// where the 15-sample moving average used before lagged by 7 report periods.
class SpikeFilter {
  private:
    static const uint8_t WINDOW = 5;
    float window[WINDOW];
    uint8_t index = 0;
    uint8_t count = 0;
    float smoothed = 0.0;

  public:
    float update(float sample) {
      window[index] = sample;
      index = (index + 1) % WINDOW;
      if (count < WINDOW) count++;

      // Sort a copy of what we have so far and take the middle value
      float sorted[WINDOW];
      for (uint8_t i = 0; i < count; i++) sorted[i] = window[i];
      for (uint8_t i = 1; i < count; i++) {
        float value = sorted[i];
        int8_t j = i - 1;
        while (j >= 0 && sorted[j] > value) {
          sorted[j + 1] = sorted[j];
          j--;
        }
        sorted[j + 1] = value;
      }
      float median = sorted[count / 2];

      // The first sample starts the filter at the right level instead of at zero
      if (count == 1) smoothed = median;
      else smoothed += FILTER_ALPHA * (median - smoothed);
      return smoothed;
    }

    float value() { return smoothed; }
};

Servo Servo;
HX711_ADC LoadCell(LOADCELL_DOUT_PIN, LOADCELL_SCK_PIN);

const int calVal_eepromAdress = 0;

SpikeFilter currentFilter;
SpikeFilter voltageFilter;

// --- Trend of a signal over time ---
// Fits a straight line through the samples it is given (least squares) and
// returns its slope in units per second. It keeps running sums only, so it
// needs no buffer however many samples arrive.
class SlopeTracker {
  private:
    unsigned long startMillis = 0;
    uint16_t n = 0;
    float sumT = 0, sumY = 0, sumTT = 0, sumTY = 0;

  public:
    // Starts a new fit. valueBefore is the signal's value right now, stored as
    // the sample at time zero. Without it, a signal that jumps before its first
    // sample arrives would look flat (every sample already on the plateau).
    void reset(float valueBefore) {
      startMillis = millis();
      n = 1;
      sumY = valueBefore;
      sumT = sumTT = sumTY = 0;
    }

    void add(float y) {
      float t = (millis() - startMillis) * 0.001;  // seconds since reset
      n++;
      sumT += t;
      sumY += y;
      sumTT += t * t;
      sumTY += t * y;
    }

    uint16_t samples() { return n; }

    float slope() {
      float denominator = n * sumTT - sumT * sumT;
      if (n < 2 || denominator <= 0) return 0.0;
      return (n * sumTY - sumT * sumY) / denominator;
    }
};

// Filled by readAndSendTelemetry() while probeActive is true
SlopeTracker probeTorqueSlope;
SlopeTracker probeCurrentSlope;
bool probeActive = false;

// --- Measurement state ---
float vccVolts = 5.0;                         // measured supply = ADC reference
float currentZeroCounts = CURRENT_ZERO_DEFAULT; // ADC counts at 0 A, measured at startup

unsigned long lastReportMillis = 0;
unsigned long lastFastMillis = 0;
unsigned long lastVccMillis = 0;

// Plain sums since the last telemetry line, for the raw columns
float rawCurrentSum = 0.0;
float rawVoltageSum = 0.0;
uint8_t rawCount = 0;

// ---------------------------------------------------------------------
// ADC helpers
// ---------------------------------------------------------------------

// Mean of `samples` conversions on one pin, in ADC counts (0..1023).
// The first conversion after selecting a channel is thrown away: the ADC's
// sampling capacitor still holds charge from the previous channel.
float readCounts(uint8_t pin, unsigned int samples) {
  analogRead(pin);
  unsigned long sum = 0;
  for (unsigned int i = 0; i < samples; i++) {
    sum += analogRead(pin);
  }
  return (float)sum / samples;
}

// Measures the supply voltage (which is also the ADC reference) by reading the
// internal 1.1 V reference against it: the lower the supply, the larger the
// 1.1 V looks.
float readVcc(uint8_t samples) {
  // Reference = AVcc, input = internal 1.1 V bandgap
  ADMUX = _BV(REFS0) | _BV(MUX3) | _BV(MUX2) | _BV(MUX1);
  delay(2);  // the bandgap input needs time to settle after being selected

  unsigned long sum = 0;
  for (uint8_t i = 0; i <= samples; i++) {
    ADCSRA |= _BV(ADSC);                   // start a conversion
    while (bit_is_set(ADCSRA, ADSC)) {}    // wait for it to finish
    unsigned int reading = ADC;
    if (i > 0) sum += reading;             // the first one is discarded
  }
  float counts = (float)sum / samples;
  if (counts < 1.0) return vccVolts;       // should never happen; keep the last value
  return BANDGAP_VOLTS * 1023.0 / counts;
}

float countsToAmps(float counts) {
  return (counts - currentZeroCounts) * AMPS_PER_COUNT;
}

float countsToVolts(float counts) {
  float pinVolts = (counts / 1023.0) * vccVolts;
  float volts = (pinVolts * VOLTAGE_DIVIDER_RATIO) + V_OFFSET;
  if (volts > V_HIGH_THRESHOLD) {
    volts -= V_HIGH_CORRECTION;
  }
  return volts;
}

// One fast sample of current and voltage, fed to the filters.
// Order: half the current burst, the whole voltage burst, the other half of
// the current burst. That way both averages are centred on the same instant.
void sampleAnalog() {
  float currentA = readCounts(CURRENT_PIN, CURRENT_OVERSAMPLE / 2);
  float voltageCounts = readCounts(VOLTAGE_PIN, VOLTAGE_OVERSAMPLE);
  float currentB = readCounts(CURRENT_PIN, CURRENT_OVERSAMPLE / 2);

  float amps = countsToAmps((currentA + currentB) / 2.0);
  float volts = countsToVolts(voltageCounts);

  currentFilter.update(amps);
  voltageFilter.update(volts);

  rawCurrentSum += amps;
  rawVoltageSum += volts;
  rawCount++;
}

// ---------------------------------------------------------------------
// Parameter report
// ---------------------------------------------------------------------

// One line per parameter: PARAM,name,value,unit
// The names are kept in flash (F macro) so they do not use up the Nano's RAM.
void sendParam(const __FlashStringHelper *name, float value, uint8_t decimals,
               const __FlashStringHelper *unit) {
  Serial.print(F("PARAM,"));
  Serial.print(name);
  Serial.print(',');
  Serial.print(value, decimals);
  Serial.print(',');
  Serial.println(unit);
}

// Sent once on every connection, between INIT_BEGIN and INIT_COMPLETE.
// The PC shows this list in its serial monitor window. When a constant is
// added or renamed above, add or rename its line here too.
void sendParameters(float loadCellCalFactor) {
  sendParam(F("FIRMWARE_VERSION"), 3, 0, F(""));

  // Measured at startup
  sendParam(F("VCC (measured)"), vccVolts, 3, F("V"));
  sendParam(F("CURRENT_ZERO (measured)"), currentZeroCounts, 2, F("counts"));

  // Timing
  sendParam(F("REPORT_INTERVAL_MS"), REPORT_INTERVAL_MS, 0, F("ms"));
  sendParam(F("FAST_INTERVAL_MS"), FAST_INTERVAL_MS, 0, F("ms"));
  sendParam(F("VCC_INTERVAL_MS"), VCC_INTERVAL_MS, 0, F("ms"));

  // Oversampling and filter
  sendParam(F("CURRENT_OVERSAMPLE"), CURRENT_OVERSAMPLE, 0, F("samples"));
  sendParam(F("VOLTAGE_OVERSAMPLE"), VOLTAGE_OVERSAMPLE, 0, F("samples"));
  sendParam(F("FILTER_ALPHA"), FILTER_ALPHA, 2, F(""));

  // Servo and load cell
  sendParam(F("PWM_MIN"), PWM_MIN, 0, F("us"));
  sendParam(F("PWM_MAX"), PWM_MAX, 0, F("us"));
  sendParam(F("SERVO_ARM"), SERVO_ARM, 2, F("cm"));
  sendParam(F("LOADCELL_CAL_FACTOR"), loadCellCalFactor, 2, F(""));

  // Voltage
  sendParam(F("BANDGAP_VOLTS"), BANDGAP_VOLTS, 3, F("V"));
  sendParam(F("R1"), R1, 1, F("ohm"));
  sendParam(F("R2"), R2, 1, F("ohm"));
  sendParam(F("VOLTAGE_DIVIDER_RATIO"), VOLTAGE_DIVIDER_RATIO, 3, F(""));
  sendParam(F("V_OFFSET"), V_OFFSET, 3, F("V"));
  sendParam(F("V_HIGH_THRESHOLD"), V_HIGH_THRESHOLD, 2, F("V"));
  sendParam(F("V_HIGH_CORRECTION"), V_HIGH_CORRECTION, 3, F("V"));

  // Current
  sendParam(F("ACS712_SENSITIVITY"), ACS712_SENSITIVITY, 3, F("V/A"));
  sendParam(F("AMPS_PER_COUNT"), AMPS_PER_COUNT, 5, F("A"));
  sendParam(F("CURRENT_ZERO_DEFAULT"), CURRENT_ZERO_DEFAULT, 1, F("counts"));
  sendParam(F("CURRENT_ZERO_TOLERANCE"), CURRENT_ZERO_TOLERANCE, 1, F("counts"));
  sendParam(F("CURRENT_ZERO_SAMPLES"), CURRENT_ZERO_SAMPLES, 0, F("samples"));

  // Direction check
  sendParam(F("DIRECTION_PROBE_MS"), DIRECTION_PROBE_MS, 0, F("ms"));
  sendParam(F("DIRECTION_TORQUE_RISE_MIN"), DIRECTION_TORQUE_RISE_MIN, 2, F("kgf.cm"));
  sendParam(F("DIRECTION_TORQUE_SLOPE_MIN"), DIRECTION_TORQUE_SLOPE_MIN, 2, F("kgf.cm/s"));
  sendParam(F("DIRECTION_CURRENT_SLOPE_MIN"), DIRECTION_CURRENT_SLOPE_MIN, 2, F("A/s"));
  sendParam(F("DIRECTION_MIN_SAMPLES"), DIRECTION_MIN_SAMPLES, 0, F("samples"));

  // Pins
  sendParam(F("SERVO_PIN"), SERVO_PIN, 0, F(""));
  sendParam(F("LOADCELL_DOUT_PIN"), LOADCELL_DOUT_PIN, 0, F(""));
  sendParam(F("LOADCELL_SCK_PIN"), LOADCELL_SCK_PIN, 0, F(""));
  sendParam(F("CURRENT_PIN"), CURRENT_PIN, 0, F(""));
  sendParam(F("VOLTAGE_PIN"), VOLTAGE_PIN, 0, F(""));
}

// ---------------------------------------------------------------------

void setup() {
  Serial.begin(115200);
  // Serial.setTimeout(5);

  while (currentState == WAITING_FOR_CONNECTION) {
    if (Serial.available() > 0) {
      char incomingByte = Serial.read();
      if (incomingByte == 'C') {           // PC is requesting to connect
        currentState = INITIALIZATION;               // Transition state
        Serial.println("ACK_CONNECT");     // Acknowledge back to the PC
      }
    }
  }

  while (currentState == INITIALIZATION){

    Serial.println("INIT_BEGIN");

    // Supply voltage, averaged well since everything else depends on it
    vccVolts = readVcc(32);

    // Current sensor zero, taken before the servo gets a signal so it is not
    // driving anything. Same idea as taring the load cell.
    float zero = readCounts(CURRENT_PIN, CURRENT_ZERO_SAMPLES);
    if (abs(zero - CURRENT_ZERO_DEFAULT) <= CURRENT_ZERO_TOLERANCE) {
      currentZeroCounts = zero;
    }

    Servo.attach(SERVO_PIN);

    Servo.writeMicroseconds(0.1*PWM_MAX);
    delay(200);
    Servo.writeMicroseconds(0.5*PWM_MAX);

    float calibrationValue = 188.91;
    // EEPROM.get(calVal_eepromAdress, calibrationValue);

    // Tell the PC every constant this firmware was built with
    sendParameters(calibrationValue);

    LoadCell.begin();
    unsigned long stabilizingtime = 2000;
    LoadCell.start(stabilizingtime, true);

    if (LoadCell.getTareTimeoutFlag()) {
      // Note: We can route this to the ERROR_STATE later
    } else {
      LoadCell.setCalFactor(calibrationValue);
    }

    LoadCell.tare();
    while (LoadCell.getTareStatus() == false){
      delay(100);
    }

    // "Disables" the librarie moving average
    LoadCell.setSamplesInUse(1);

    Serial.println("INIT_COMPLETE");
    currentState = IDLE;
  }
}

const char* currentStateName() {
  switch (currentState) {
    case IDLE:            return "IDLE";
    case RUNNING:         return "RUNNING";
    case TARE:            return "TARE";
    case ERROR_STATE:     return "ERROR";

    case MAX_TORQUE_TEST:
      if (currentTestPhase == NONE) return "IDLE";
      if (currentTestPhase == DIRECTION_CHECK) return "DIRECTION_CHECK";
      if (currentTestPhase == STARTING) return "STARTING";
      if (currentTestPhase == PULLING) return "PULLING";
      if (currentTestPhase == COOLDOWN) return "COOLDOWN";
      return "MAX_TORQUE_TEST";

    default:              return "SYS";
  }
}

void sendFormattedTelemetry(float torque, float current, float voltage,
                            unsigned long timestamp, float rawCurrent, float rawVoltage) {
  Serial.print(currentStateName());
  Serial.print(",");
  Serial.print(torque);
  Serial.print(",");
  Serial.print(current, 3);
  Serial.print(",");
  Serial.print(voltage, 3);
  Serial.print(",");
  Serial.print(timestamp);
  Serial.print(",");
  Serial.print(rawCurrent, 3);
  Serial.print(",");
  Serial.println(rawVoltage, 3);
}

void readAndSendTelemetry() {
  unsigned long currentMillis = millis();
  static float actualTorque = 0.0; // Keep track of the latest torque

  // ASYNC POLLING: take a load cell reading the moment it is ready
  if (LoadCell.dataWaitingAsync()) {
    LoadCell.updateAsync();
    float rawTorque = LoadCell.getData();
    actualTorque = (rawTorque * 0.001) * SERVO_ARM;
    if (probeActive) probeTorqueSlope.add(actualTorque);
  }

  // Slow drift of the supply: re-measure now and then, lightly smoothed
  if (currentMillis - lastVccMillis >= VCC_INTERVAL_MS) {
    lastVccMillis = currentMillis;
    vccVolts += 0.2 * (readVcc(4) - vccVolts);
  }

  // Fast loop: sample and filter current and voltage at 100 Hz
  if (currentMillis - lastFastMillis >= FAST_INTERVAL_MS) {
    lastFastMillis = currentMillis;
    sampleAnalog();
    if (probeActive) probeCurrentSlope.add(currentFilter.value());
  }

  // Report loop: send the latest values at 20 Hz
  if (currentMillis - lastReportMillis >= REPORT_INTERVAL_MS) {
    lastReportMillis = currentMillis;

    if (rawCount == 0) {
      sampleAnalog();  // e.g. the first line after a long blocking step
    }
    float rawCurrent = rawCurrentSum / rawCount;
    float rawVoltage = rawVoltageSum / rawCount;
    rawCurrentSum = 0.0;
    rawVoltageSum = 0.0;
    rawCount = 0;

    // The timestamp is taken here, right where the three values are gathered
    sendFormattedTelemetry(actualTorque, currentFilter.value(), voltageFilter.value(),
                           millis(), rawCurrent, rawVoltage);
  }
}

// Returns true if the PC sent "STOP". Any other command that arrives during a
// test is discarded, so a stray SERVO command cannot disturb the measurement.
bool stopRequested() {
  while (Serial.available() > 0) {
    String incomingData = Serial.readStringUntil('\n');
    incomingData.trim();
    if (incomingData == "STOP") {
      return true;
    }
  }
  return false;
}

// Keeps sending telemetry for durationMs. Returns false as soon as a STOP arrives.
bool testWait(unsigned long durationMs) {
  unsigned long waitStart = millis();
  while (millis() - waitStart <= durationMs) {
    readAndSendTelemetry();
    if (stopRequested()) {
      return false;
    }
  }
  return true;
}

// Runs the whole max torque test. Returns true if it ran to the end and false
// if it was aborted. directionKnown tells the caller whether RETURN_PWM is valid.
bool runMaxTorqueTest(bool &directionKnown) {
  // -------------------------------------------------------
  // DIRECTION CHECK
  // Drive the servo to 100% for a short burst and watch the load
  // cell and the current sensor. Pulling against the load makes
  // the torque rise and keeps the current climbing. If that does
  // NOT happen, the servo is wired/mounted backwards, so we swap
  // PULL_PWM and RETURN_PWM for the whole test.
  // -------------------------------------------------------

  currentTestPhase = DIRECTION_CHECK;

  // Flush the load cell and capture a stable baseline
  if (!testWait(300)) return false;

  // Snapshot the load cell value before moving
  float baselineTorque = 0.0;
  if (LoadCell.dataWaitingAsync()) LoadCell.updateAsync();
  baselineTorque = (LoadCell.getData() * 0.001) * SERVO_ARM;

  // Drive the servo to 100% for the probe duration, recording both trends
  probeTorqueSlope.reset(baselineTorque);
  probeCurrentSlope.reset(currentFilter.value());
  probeActive = true;
  Servo.writeMicroseconds(PWM_MAX);
  bool probeFinished = testWait(DIRECTION_PROBE_MS);
  probeActive = false;
  if (!probeFinished) return false;

  // Read load cell after probe
  float probeTorque = 0.0;
  if (LoadCell.dataWaitingAsync()) LoadCell.updateAsync();
  probeTorque = (LoadCell.getData() * 0.001) * SERVO_ARM;

  // Return servo to neutral while we decide
  Servo.writeMicroseconds(PWM_MIN);

  // Evaluate direction. The load cell decides: it is the direct evidence of
  // pulling against the load. The current is only asked when the two torque
  // signs disagree, because its shape varies between servos (an inrush peak
  // that settles lower gives a flat or falling trend even on a correct pull).
  float torqueRise = probeTorque - baselineTorque;
  float torqueSlope = probeTorqueSlope.slope();
  float currentSlope = probeCurrentSlope.slope();

  bool torqueRose = torqueRise >= DIRECTION_TORQUE_RISE_MIN;
  // Too few load cell samples to fit a line: the slope then just follows the rise
  bool torqueClimbing = probeTorqueSlope.samples() < DIRECTION_MIN_SAMPLES
                        ? torqueRose
                        : torqueSlope > DIRECTION_TORQUE_SLOPE_MIN;
  bool currentClimbing = currentSlope > DIRECTION_CURRENT_SLOPE_MIN;

  bool tiebreakUsed = torqueRose != torqueClimbing;
  bool probeDirectionCorrect = tiebreakUsed ? currentClimbing : torqueRose;

  if (probeDirectionCorrect) {
    // The probe direction (100%) is the correct pull direction
    PULL_PWM   = PWM_MAX;
    RETURN_PWM = PWM_MIN;
  } else {
    // The load did not build up -> pull the other way
    PULL_PWM   = PWM_MIN;
    RETURN_PWM = PWM_MAX;
  }
  directionKnown = true;

  // What the check saw, for the PC's serial monitor
  sendParam(F("PROBE_TORQUE_RISE"), torqueRise, 2, F("kgf.cm"));
  sendParam(F("PROBE_TORQUE_SLOPE"), torqueSlope, 2, F("kgf.cm/s"));
  sendParam(F("PROBE_TORQUE_SAMPLES"), probeTorqueSlope.samples(), 0, F("samples"));
  sendParam(F("PROBE_CURRENT_SLOPE"), currentSlope, 2, F("A/s"));
  sendParam(F("PROBE_TIEBREAK_USED"), tiebreakUsed ? 1 : 0, 0, F("0=no 1=yes"));
  sendParam(F("PROBE_PULL_PWM"), PULL_PWM, 0, F("us"));

  // Short pause so the servo settles before the real test
  if (!testWait(500)) return false;

  // -------------------------------------------------------
  // MAIN TEST
  // -------------------------------------------------------
  currentTestPhase = STARTING;
  if (!testWait(1000)) return false;

  for (int pull = 1; pull <= 3; pull++) {
    Servo.writeMicroseconds(PULL_PWM);
    currentTestPhase = PULLING;
    if (!testWait(2000)) return false;

    Servo.writeMicroseconds(RETURN_PWM);
    // Cooldown after every pull, including the last one
    currentTestPhase = COOLDOWN;
    if (!testWait(15000)) return false;
  }

  return true;
}

void loop() {
  // COMMAND ROUTER
  if (Serial.available() > 0) {
    String incomingData = Serial.readStringUntil('\n');
    incomingData.trim(); // Remove any trailing \r or whitespace

    if (incomingData.length() > 0) {
      int commaIndex = incomingData.indexOf(',');
      String commandPrefix = "";
      String valueString = "";

      // Split the prefix and the value
      if (commaIndex > 0) {
        commandPrefix = incomingData.substring(0, commaIndex);
        valueString = incomingData.substring(commaIndex + 1);
      } else {
        commandPrefix = incomingData;
      }

      // Route the command based on the prefix
      if (commandPrefix == "SERVO") {
        float servoValue = valueString.toFloat();
        int PWM = PWM_MIN + ((PWM_MAX - PWM_MIN) * servoValue);
        Servo.writeMicroseconds(PWM);

      } else if (commandPrefix == "RUNNING") {
        currentState = RUNNING;

      } else if (commandPrefix == "IDLE") {
        currentState = IDLE;

      } else if (commandPrefix == "TARE") {
        currentState = TARE;

      } else if (commandPrefix == "MAX_TORQUE_TEST") {
        currentState = MAX_TORQUE_TEST;

      } else {
        // Ignore unknown prefixes
      }
    }
  }

  // 2. FSM ENGINE (Executes actions based on current state)
  switch (currentState) {

    case RUNNING:
      readAndSendTelemetry();
      break;

    case TARE:
      Serial.println("TARE");
      delay(300);
      LoadCell.tare();
      while (LoadCell.getTareStatus() == false){
        delay(100);
      }
      currentState = RUNNING;
      break;

    case MAX_TORQUE_TEST:
      {
        bool directionKnown = false;
        bool completed = runMaxTorqueTest(directionKnown);

        if (!completed) {
          // Aborted by the PC: release the load right away.
          // Before the direction check finishes, PWM_MIN is the neutral it uses.
          Servo.writeMicroseconds(directionKnown ? RETURN_PWM : PWM_MIN);
        }

        currentTestPhase = NONE;
        currentState = IDLE;
      }
      break;

    case ERROR_STATE:
      // Safe mode operations here
      break;

    case IDLE:
      readAndSendTelemetry();
      break;

    case WAITING_FOR_CONNECTION:
    case INITIALIZATION:
      // These are handled in setup(), do nothing here
      break;
  }
}
