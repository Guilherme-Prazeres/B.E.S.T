#include <Servo.h>
#include "HX711_ADC.h"
// #include <EEPROM.h>

// --- Moving Average Filter Class ---
// Change this value to make the filter stronger (higher number = smoother but slower to react)
#define FILTER_SIZE 15

enum SystemState {
  WAITING_FOR_CONNECTION,
  INITIALIZATION,
  IDLE,
  RUNNING,
  TARE,
  MAX_TORQUE_TEST,
  ERROR_STATE
};

// --- NEW: Sub-states for the torque test ---
enum TestPhase {
  NONE,
  DIRECTION_CHECK,
  STARTING,
  PULLING,
  COOLDOWN
};

TestPhase currentTestPhase = NONE;

const int PWM_MAX = 1000;
const int PWM_MIN = 2000;

// Determined at runtime by the direction check: PWM_MAX or PWM_MIN
int PULL_PWM   = PWM_MAX;
int RETURN_PWM = PWM_MIN;

SystemState currentState = WAITING_FOR_CONNECTION;
class MovingAverage {
  private:
    float readings[FILTER_SIZE];
    int readIndex = 0;
    float total = 0;

  public:
    MovingAverage() {
      // Initialize all readings to 0
      for (int i = 0; i < FILTER_SIZE; i++) {
        readings[i] = 0.0;
      }
    }

    // Adds a new reading and returns the current average
    float update(float newReading) {
      total = total - readings[readIndex];       // Subtract the oldest reading
      readings[readIndex] = newReading;          // Add the new reading to the array
      total = total + readings[readIndex];       // Add the new reading to the total
      readIndex = (readIndex + 1) % FILTER_SIZE; // Advance to the next position, wrap around
      
      return total / FILTER_SIZE;                // Return the mean
    }
};



Servo Servo;
unsigned long previousMillis = 0;
const long interval = 50;
const int SERVO_ARM = 1.5; //cm

// Hardware Pin Definitions
const int SERVO_PIN = 3;         // PD3
const int LOADCELL_DOUT_PIN = 6; // PD6 (DT)
const int LOADCELL_SCK_PIN = 7;  // PD7 (SCK)
const int CURRENT_PIN = A3;      // A3
const int VOLTAGE_PIN = A0;      // A0

HX711_ADC LoadCell(LOADCELL_DOUT_PIN, LOADCELL_SCK_PIN);

const int calVal_eepromAdress = 0;

// --- Filter Instances ---
// MovingAverage torqueFilter;
MovingAverage currentFilter;
MovingAverage voltageFilter;

// --- Sensor Configuration ---
const float VREF = 4.75; // Arduino reference voltage

// Voltage Divider Constants
const float R1 = 980.0; // 1000 Ohm
const float R2 = 200.0;  // 200 Ohm
const float VOLTAGE_DIVIDER_RATIO = (R1 + R2) / R2; 
const float V_OFFSET = - 0.2;

// ACS712 Constants
// Sensitivities: 5A module = 0.185 (V/A), 20A module = 0.100 (V/A), 30A module = 0.066 (V/A)
const float ACS712_SENSITIVITY = -0.066; 
const float ACS712_OFFSET = VREF / 2.0; // ACS712 outputs Vcc/2 at 0 Amps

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
    Servo.attach(SERVO_PIN);

    Servo.writeMicroseconds(0.1*PWM_MAX);
    delay(200);
    Servo.writeMicroseconds(0.5*PWM_MAX);

    float calibrationValue = -188.91;
    // EEPROM.get(calVal_eepromAdress, calibrationValue); 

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

void sendFormattedTelemetry(float torque, float current, float voltage) {
  
  String stateName = "";
  switch (currentState) {
    case IDLE:            stateName = "IDLE"; break;
    case RUNNING:         stateName = "RUNNING"; break;
    case TARE:            stateName = "TARE"; break;
    case ERROR_STATE:     stateName = "ERROR"; break;
    
    case MAX_TORQUE_TEST: 
      if (currentTestPhase == NONE) stateName = "IDLE";
      else if (currentTestPhase == DIRECTION_CHECK) stateName = "DIRECTION_CHECK";
      else if (currentTestPhase == STARTING) stateName = "STARTING";
      else if (currentTestPhase == PULLING) stateName = "PULLING";
      else if (currentTestPhase == COOLDOWN) stateName = "COOLDOWN";
      else stateName = "MAX_TORQUE_TEST"; 
      break;
      
    default:              stateName = "SYS"; break;
  }

  // Output the concatenated data
  Serial.print(stateName);
  Serial.print(",");
  Serial.print(torque);
  Serial.print(",");
  Serial.print(current, 2); 
  Serial.print(",");
  Serial.println(voltage, 2); 
}

void readAndSendTelemetry() {
  unsigned long currentMillis = millis();
  static boolean newDataReady = false;
  static float actualTorque = 0.0; // Keep track of the latest filtered torque

  // ASYNC POLLING: Run continuously
  if (LoadCell.dataWaitingAsync()) {
    LoadCell.updateAsync();
    newDataReady = true;
  }

  // Process new torque data the exact millisecond it arrives
  if (newDataReady) {
    float rawTorque = LoadCell.getData(); 
    actualTorque = (rawTorque * 0.001) * SERVO_ARM; 
    
    // Feed your custom filter at the maximum hardware sampling rate
    newDataReady = false;
  }

  // Read analog pins and send data at the set interval
  if (currentMillis - previousMillis >= interval) {
    previousMillis = currentMillis;

    // --- Current Reading & Filtering ---
    int rawCurrent = analogRead(CURRENT_PIN);
    float pinVoltageCurrent = (rawCurrent / 1023.0) * VREF;
    float instantCurrent = (pinVoltageCurrent - ACS712_OFFSET) / ACS712_SENSITIVITY;
    float actualCurrent = currentFilter.update(instantCurrent); 

    // --- Voltage Reading & Filtering ---
    int rawVoltage = analogRead(VOLTAGE_PIN);
    float pinVoltageDivider = (rawVoltage / 1023.0) * VREF;
    float instantVoltage = (pinVoltageDivider * VOLTAGE_DIVIDER_RATIO) + V_OFFSET;

    if (instantVoltage > 6.0) {
      instantVoltage -= 0.2; 
    }
    // if (instantVoltage <= 3.0) {
    //   instantVoltage += 0.1; 
    // }
    
    float actualVoltage = voltageFilter.update(instantVoltage);

    sendFormattedTelemetry(actualTorque, actualCurrent, actualVoltage);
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
  // Probe the servo for a short burst and measure whether the
  // load cell reading increases significantly. If it does NOT,
  // the servo is wired/mounted backwards, so we swap PULL_PWM
  // and RETURN_PWM for the whole test.
  // -------------------------------------------------------
  const float DIRECTION_THRESHOLD = 0.50;       // kgf.cm
  const unsigned long DIRECTION_PROBE_MS = 600; // ms to probe

  currentTestPhase = DIRECTION_CHECK;

  // Flush the load cell and capture a stable baseline
  if (!testWait(300)) return false;

  // Snapshot the load cell value before moving
  float baselineTorque = 0.0;
  if (LoadCell.dataWaitingAsync()) LoadCell.updateAsync();
  baselineTorque = (LoadCell.getData() * 0.001) * SERVO_ARM;

  // Drive the servo for the probe duration
  Servo.writeMicroseconds(PWM_MAX*0.7);
  if (!testWait(DIRECTION_PROBE_MS)) return false;

  // Read load cell after probe
  float probeTorque = 0.0;
  if (LoadCell.dataWaitingAsync()) LoadCell.updateAsync();
  probeTorque = (LoadCell.getData() * 0.001) * SERVO_ARM;

  // Return servo to neutral while we decide
  Servo.writeMicroseconds(PWM_MIN);

  // Evaluate direction
  if ((probeTorque - abs(baselineTorque)) >= DIRECTION_THRESHOLD) {
    // Load increased -> the probe direction is the correct pull direction
    PULL_PWM   = PWM_MAX;
    RETURN_PWM = PWM_MIN;
  } else {
    // Load did NOT increase (or went the wrong way) -> flip
    PULL_PWM   = PWM_MIN;
    RETURN_PWM = PWM_MAX;
  }
  directionKnown = true;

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

