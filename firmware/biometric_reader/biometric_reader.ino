/*
 * SmartAttend Biometric Reader — Arduino Firmware v2
 *
 * Hardware: AS608 fingerprint sensor + Arduino (Uno/Mega/Nano)
 * Library:  Adafruit Fingerprint Sensor Library
 *
 * Serial protocol (9600 baud, newline-delimited):
 *
 *   Browser/PC -> Arduino:
 *     ENROLL:<id>              Start enrollment with given fingerprint ID
 *     DELETE:<id>              Delete fingerprint template
 *     VERIFY:<id>              Verify a finger against a specific ID
 *     ATTENDANCE               Switch to attendance (verify) mode
 *     DEVICE_STATUS            Report mode, template count, firmware
 *     RESTART                  Software restart
 *     DELETE_ALL               Delete all stored templates
 *     GET_COUNT                Report stored template count
 *
 *   Arduino -> Browser/PC:
 *     ENROLL_PRESS_1           Prompt: place finger on sensor
 *     ENROLL_PRESS_2           Prompt: remove finger, then place same finger again
 *     REG_SUCCESS:<id>         Enrollment completed successfully
 *     REG_FAILED:<reason>      Enrollment failed with reason
 *     MATCH:<id>:<score>       Fingerprint matched (attendance scan)
 *     NO_MATCH                 No match found
 *     DELETED:<id>             Template deleted
 *     DELETE_FAIL:<msg>        Deletion failed
 *     STATUS:<mode>:<count>:<fw>  Device status report
 *     ACK:<command>            Command acknowledged
 *     ERROR:<msg>              Error
 *     INFO:<msg>               Informational
 *
 * Notes:
 *   - The enrollment messages (ENROLL_PRESS_1, ENROLL_PRESS_2, REG_SUCCESS,
 *     REG_FAILED) are the primary protocol for the Web Serial browser client.
 *   - Legacy messages (ENROLL_PROGRESS, ENROLL_SUCCESS, ENROLL_FAIL) are also
 *     sent alongside for backward compatibility with older clients.
 *   - The browser parses whichever set it understands.
 */

#include <Adafruit_Fingerprint.h>
#include <SoftwareSerial.h>

// ─── Pin Configuration ───────────────────────────────────────────────────────
// AS608 sensor on SoftwareSerial (Arduino Uno/Nano):
//   TX (Arduino pin 2) -> RX (AS608 white wire)
//   RX (Arduino pin 3) -> TX (AS608 green wire)
//
// For Mega/Due: set USE_SOFTWARE_SERIAL to 0, uses Serial1 (pins 18/19).

#define USE_SOFTWARE_SERIAL 1

#if USE_SOFTWARE_SERIAL
  SoftwareSerial mySerial(2, 3);
  Adafruit_Fingerprint finger(&mySerial);
#else
  Adafruit_Fingerprint finger(&Serial1);
#endif

// ─── Constants ───────────────────────────────────────────────────────────────

#define FIRMWARE_VERSION   "2.0.0"
#define BAUD_RATE          9600
#define CMD_BUFFER_SIZE    64
#define RESULT_TIMEOUT     100

// ─── State ───────────────────────────────────────────────────────────────────

enum Mode {
  MODE_ATTENDANCE,
  MODE_ENROLLMENT,
  MODE_DELETION,
  MODE_MAINTENANCE
};

volatile Mode currentMode = MODE_ATTENDANCE;
char cmdBuffer[CMD_BUFFER_SIZE];
uint8_t cmdIndex = 0;

// ─── Forward Declarations ────────────────────────────────────────────────────

void handleCommand(const String &cmd);
void cmdEnroll(int id);
void cmdDelete(int id);
void cmdVerify(int id);
void cmdDeviceStatus();
void cmdDeleteAll();
void cmdGetCount();
void sendLine(const String &msg);
uint8_t getFingerprintEnroll(int id);

// ═══════════════════════════════════════════════════════════════════════════════
// SETUP
// ═══════════════════════════════════════════════════════════════════════════════

void setup() {
  Serial.begin(BAUD_RATE);
  finger.begin(57600);

  if (finger.verifyPassword()) {
    sendLine("INFO:Sensor connected OK");
  } else {
    sendLine("ERROR:Sensor not found - check wiring");
    while (1) { delay(1000); }
  }

  finger.getTemplateCount();
  sendLine("STATUS:ATTENDANCE:" + String(finger.templateCount) + ":" + FIRMWARE_VERSION);
  sendLine("INFO:System ready");
}

// ═══════════════════════════════════════════════════════════════════════════════
// MAIN LOOP
// ═══════════════════════════════════════════════════════════════════════════════

void loop() {
  // ── 1. Read incoming serial commands ──
  while (Serial.available() > 0) {
    char c = Serial.read();
    if (c == '\n' || c == '\r') {
      if (cmdIndex > 0) {
        cmdBuffer[cmdIndex] = '\0';
        handleCommand(String(cmdBuffer));
        cmdIndex = 0;
      }
    } else if (cmdIndex < CMD_BUFFER_SIZE - 1) {
      cmdBuffer[cmdIndex++] = c;
    }
  }

  // ── 2. Attendance mode: continuous fingerprint scanning ──
  if (currentMode == MODE_ATTENDANCE) {
    int8_t result = finger.getImage();
    if (result == FINGERPRINT_OK) {
      result = finger.image2Tz();
      if (result == FINGERPRINT_OK) {
        result = finger.fingerFastSearch();
        if (result == FINGERPRINT_OK) {
          sendLine("MATCH:" + String(finger.fingerID) + ":" + String(finger.confidence));
          delay(1000);
        } else {
          sendLine("NO_MATCH");
        }
      }
    }
  }

  delay(50);
}

// ═══════════════════════════════════════════════════════════════════════════════
// COMMAND PARSER
// ═══════════════════════════════════════════════════════════════════════════════

void handleCommand(const String &cmd) {
  // ── ENROLL:<id> ──
  if (cmd.startsWith("ENROLL:")) {
    int id = cmd.substring(7).toInt();
    if (id < 1 || id > 127) {
      sendLine("REG_FAILED:Invalid ID " + String(id) + " (must be 1-127)");
      return;
    }
    sendLine("ACK:ENROLL");
    currentMode = MODE_ENROLLMENT;
    cmdEnroll(id);
    return;
  }

  // ── DELETE:<id> ──
  if (cmd.startsWith("DELETE:")) {
    int id = cmd.substring(7).toInt();
    if (id < 1 || id > 127) {
      sendLine("DELETE_FAIL:Invalid ID");
      return;
    }
    sendLine("ACK:DELETE");
    cmdDelete(id);
    return;
  }

  // ── VERIFY:<id> ──
  if (cmd.startsWith("VERIFY:")) {
    int id = cmd.substring(7).toInt();
    sendLine("ACK:VERIFY");
    cmdVerify(id);
    return;
  }

  // ── ATTENDANCE ──
  if (cmd == "ATTENDANCE") {
    sendLine("ACK:ATTENDANCE");
    currentMode = MODE_ATTENDANCE;
    finger.getTemplateCount();
    sendLine("STATUS:ATTENDANCE:" + String(finger.templateCount) + ":" + FIRMWARE_VERSION);
    return;
  }

  // ── DEVICE_STATUS ──
  if (cmd == "DEVICE_STATUS") {
    sendLine("ACK:DEVICE_STATUS");
    cmdDeviceStatus();
    return;
  }

  // ── RESTART ──
  if (cmd == "RESTART") {
    sendLine("ACK:RESTART");
    delay(200);
    asm volatile("jmp 0x0000");
    return;
  }

  // ── DELETE_ALL ──
  if (cmd == "DELETE_ALL") {
    sendLine("ACK:DELETE_ALL");
    cmdDeleteAll();
    return;
  }

  // ── GET_COUNT ──
  if (cmd == "GET_COUNT") {
    sendLine("ACK:GET_COUNT");
    cmdGetCount();
    return;
  }

  sendLine("ERROR:Unknown command: " + cmd);
}

// ═══════════════════════════════════════════════════════════════════════════════
// ENROLLMENT
// ═══════════════════════════════════════════════════════════════════════════════

void cmdEnroll(int id) {
  uint8_t result = getFingerprintEnroll(id);

  if (result == FINGERPRINT_OK) {
    finger.getTemplateCount();
    // Primary protocol (Web Serial browser)
    sendLine("REG_SUCCESS:" + String(id));
    sendLine("STATUS:ATTENDANCE:" + String(finger.templateCount) + ":" + FIRMWARE_VERSION);
  } else if (result == RESULT_TIMEOUT) {
    sendLine("REG_FAILED:Enrollment timed out");
  } else {
    sendLine("REG_FAILED:Enrollment failed (error " + String(result) + ")");
  }

  currentMode = MODE_ATTENDANCE;
}

uint8_t getFingerprintEnroll(int id) {
  int p = -1;

  // ── Step 1: First image ──
  sendLine("ENROLL_PRESS_1");

  unsigned long start = millis();
  while (p != FINGERPRINT_OK) {
    p = finger.getImage();
    if (millis() - start > 15000) return RESULT_TIMEOUT;
    delay(100);
  }

  p = finger.image2Tz(1);
  if (p != FINGERPRINT_OK) {
    sendLine("REG_FAILED:Failed to process first image");
    return p;
  }

  // ── Step 2: Wait for removal ──
  sendLine("ENROLL_PRESS_2");
  delay(2000);

  p = 0;
  start = millis();
  while (p != FINGERPRINT_NOFINGER) {
    p = finger.getImage();
    if (millis() - start > 10000) return RESULT_TIMEOUT;
    delay(100);
  }

  // ── Step 3: Second image ──
  sendLine("ENROLL_PRESS_1");

  p = -1;
  start = millis();
  while (p != FINGERPRINT_OK) {
    p = finger.getImage();
    if (millis() - start > 15000) return RESULT_TIMEOUT;
    delay(100);
  }

  p = finger.image2Tz(2);
  if (p != FINGERPRINT_OK) {
    sendLine("REG_FAILED:Failed to process second image");
    return p;
  }

  // ── Step 4: Create and store ──
  p = finger.createModel();
  if (p == FINGERPRINT_OK) {
    // Match
  } else if (p == FINGERPRINT_ENROLLMISMATCH) {
    sendLine("REG_FAILED:Fingerprints did not match - try again");
    return p;
  } else {
    sendLine("REG_FAILED:Failed to create model");
    return p;
  }

  p = finger.storeModel(id);
  if (p == FINGERPRINT_OK) {
    return FINGERPRINT_OK;
  } else {
    sendLine("REG_FAILED:Failed to store template");
    return p;
  }
}

// ═══════════════════════════════════════════════════════════════════════════════
// DELETE
// ═══════════════════════════════════════════════════════════════════════════════

void cmdDelete(int id) {
  uint8_t p = finger.deleteModel(id);
  if (p == FINGERPRINT_OK) {
    sendLine("DELETED:" + String(id));
  } else {
    sendLine("DELETE_FAIL:Failed to delete template " + String(id));
  }
  currentMode = MODE_ATTENDANCE;
}

void cmdDeleteAll() {
  uint8_t p = finger.emptyDatabase();
  if (p == FINGERPRINT_OK) {
    sendLine("INFO:All templates deleted");
  } else {
    sendLine("ERROR:Failed to clear database");
  }
  currentMode = MODE_ATTENDANCE;
}

// ═══════════════════════════════════════════════════════════════════════════════
// VERIFY
// ═══════════════════════════════════════════════════════════════════════════════

void cmdVerify(int id) {
  sendLine("INFO:Place finger to verify against ID " + String(id));

  int p = -1;
  unsigned long start = millis();
  while (p != FINGERPRINT_OK) {
    p = finger.getImage();
    if (millis() - start > 10000) {
      sendLine("ERROR:Verify timed out");
      currentMode = MODE_ATTENDANCE;
      return;
    }
    delay(100);
  }

  p = finger.image2Tz();
  if (p != FINGERPRINT_OK) {
    sendLine("ERROR:Failed to process image");
    currentMode = MODE_ATTENDANCE;
    return;
  }

  p = finger.fingerFastSearch();
  if (p == FINGERPRINT_OK) {
    if (finger.fingerID == id) {
      sendLine("MATCH:" + String(finger.fingerID) + ":" + String(finger.confidence));
    } else {
      sendLine("NO_MATCH");
    }
  } else {
    sendLine("NO_MATCH");
  }

  currentMode = MODE_ATTENDANCE;
}

// ═══════════════════════════════════════════════════════════════════════════════
// DEVICE STATUS
// ═══════════════════════════════════════════════════════════════════════════════

void cmdDeviceStatus() {
  finger.getTemplateCount();

  const char *modeStr;
  switch (currentMode) {
    case MODE_ATTENDANCE:  modeStr = "ATTENDANCE";  break;
    case MODE_ENROLLMENT:  modeStr = "ENROLLMENT";  break;
    case MODE_DELETION:    modeStr = "DELETION";    break;
    case MODE_MAINTENANCE: modeStr = "MAINTENANCE"; break;
    default:               modeStr = "ATTENDANCE";  break;
  }

  sendLine("STATUS:" + String(modeStr) + ":" + String(finger.templateCount) + ":" + FIRMWARE_VERSION);
}

// ═══════════════════════════════════════════════════════════════════════════════
// GET COUNT
// ═══════════════════════════════════════════════════════════════════════════════

void cmdGetCount() {
  finger.getTemplateCount();
  sendLine("INFO:Template count " + String(finger.templateCount));
}

// ═══════════════════════════════════════════════════════════════════════════════
// UTILITY
// ═══════════════════════════════════════════════════════════════════════════════

void sendLine(const String &msg) {
  Serial.println(msg);
}
