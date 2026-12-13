// ELEGOO UNO R3 + DHT11 + LCD1602 + RGB LED + Push Button firmware for example-org/home-infra.
// Wiring:
//   DHT11  : S -> D2, VCC -> 5V, GND -> GND
//   RGB LED: R -> D3 (220 ohm), G -> D5 (220 ohm), B -> D6 (220 ohm), Common Cathode -> GND
//   Button : D4 (INPUT_PULLUP) <-> GND (diagonal legs across breadboard trench)
//   LCD1602: RS -> D7, E -> D8, D4 -> D9, D5 -> D10, D6 -> D11, D7 -> D12
//            VSS/RW/K/V0 -> GND, VDD -> 5V, A -> 220 ohm -> 5V
// Serial (9600 bps):
//   TX every 2500 ms: {"ok":true,"temp_c":...,"humidity_pct":...}
//   RX commands:
//     READ
//     SYNC|<level 0|1|2>|<p1_l1>|<p1_l2>|<p2_l1>|<p2_l2>[|<night 0|1>]

#include <DHT.h>
#include <EEPROM.h>
#include <LiquidCrystal.h>
#include <stdlib.h>
#include <string.h>

constexpr uint8_t DHT_PIN = 2;
constexpr uint8_t DHT_TYPE = DHT11;

constexpr uint8_t LED_R_PIN = 3;
constexpr uint8_t BTN_PIN = 4;
constexpr uint8_t LED_G_PIN = 5;
constexpr uint8_t LED_B_PIN = 6;

constexpr uint8_t LCD_RS = 7;
constexpr uint8_t LCD_E = 8;
constexpr uint8_t LCD_D4 = 9;
constexpr uint8_t LCD_D5 = 10;
constexpr uint8_t LCD_D6 = 11;
constexpr uint8_t LCD_D7 = 12;

constexpr unsigned long SAMPLE_INTERVAL_MS = 2500;
constexpr unsigned long STARTUP_DELAY_MS = 1400;
constexpr unsigned long DEBOUNCE_MS = 40;
constexpr unsigned long BLINK_INTERVAL_MS = 500;
constexpr uint8_t NUM_PAGES = 3;

constexpr int EEPROM_MAGIC_ADDR = 0;
constexpr int EEPROM_NIGHT_ADDR = 1;
constexpr uint8_t EEPROM_MAGIC_VAL = 0xA5;

DHT dht(DHT_PIN, DHT_TYPE);
LiquidCrystal lcd(LCD_RS, LCD_E, LCD_D4, LCD_D5, LCD_D6, LCD_D7);

char p0Line1[17] = "home-infra ENV";
char p0Line2[17] = "Starting...";
char p1Line1[17] = "Server Status";
char p1Line2[17] = "Waiting sync...";
char p2Line1[17] = "Zabbix & Backup";
char p2Line2[17] = "Waiting sync...";

uint8_t currentPage = 0;
uint8_t sensorLevel = 0;  // 0=OK, 1=WARN, 2=CRIT
uint8_t infraLevel = 0;   // 0=OK, 1=WARN, 2=CRIT
bool nightMode = false;   // true=00:00-06:00 JST (Plan A: OK off, WARN/CRIT dim)

unsigned long lastSampleMs = 0;
unsigned long lastBlinkMs = 0;
bool blinkState = true;

int lastRawBtn = HIGH;
int stableBtn = HIGH;
unsigned long lastDebounceMs = 0;

char rxBuf[128];
uint8_t rxLen = 0;

void copyFixed(char* dst, const char* src) {
  size_t len = strlen(src);
  if (len > 16) {
    len = 16;
  }
  memcpy(dst, src, len);
  dst[len] = '\0';
}

void lcdWriteLine(uint8_t row, const char* text) {
  char buf[17];
  size_t len = strlen(text);
  if (len > 16) {
    len = 16;
  }
  memcpy(buf, text, len);
  memset(buf + len, ' ', 16 - len);
  buf[16] = '\0';
  lcd.setCursor(0, row);
  lcd.print(buf);
}

void renderCurrentPage() {
  if (currentPage == 0) {
    lcdWriteLine(0, p0Line1);
    lcdWriteLine(1, p0Line2);
  } else if (currentPage == 1) {
    lcdWriteLine(0, p1Line1);
    lcdWriteLine(1, p1Line2);
  } else {
    lcdWriteLine(0, p2Line1);
    lcdWriteLine(1, p2Line2);
  }
}

void loadNightModeFromEeprom() {
  if (EEPROM.read(EEPROM_MAGIC_ADDR) == EEPROM_MAGIC_VAL) {
    nightMode = (EEPROM.read(EEPROM_NIGHT_ADDR) == 1);
  } else {
    nightMode = false;
  }
}

void saveNightModeToEeprom(bool enabled) {
  EEPROM.update(EEPROM_MAGIC_ADDR, EEPROM_MAGIC_VAL);
  EEPROM.update(EEPROM_NIGHT_ADDR, enabled ? 1 : 0);
}

void setRgb(uint8_t r, uint8_t g, uint8_t b) {
  analogWrite(LED_R_PIN, r);
  analogWrite(LED_G_PIN, g);
  analogWrite(LED_B_PIN, b);
}

void updateLed(bool force) {
  const uint8_t level = (sensorLevel > infraLevel) ? sensorLevel : infraLevel;
  if (level == 0) {
    if (nightMode) {
      setRgb(0, 0, 0);
    } else {
      setRgb(0, 32, 0);
    }
    return;
  }
  if (level == 1) {
    if (nightMode) {
      setRgb(12, 6, 0);
    } else {
      setRgb(50, 26, 0);
    }
    return;
  }
  const unsigned long now = millis();
  if (force || (now - lastBlinkMs >= BLINK_INTERVAL_MS)) {
    lastBlinkMs = now;
    if (!force) {
      blinkState = !blinkState;
    } else {
      blinkState = true;
    }
    if (blinkState) {
      if (nightMode) {
        setRgb(18, 0, 0);
      } else {
        setRgb(75, 0, 0);
      }
    } else {
      setRgb(0, 0, 0);
    }
  }
}

const char* statusTagFor(float tempC, float humidity, uint8_t& outLevel) {
  if (tempC >= 36.0f) {
    outLevel = 2;
    return "HOT!";
  }
  if (tempC >= 32.0f) {
    outLevel = 1;
    return "WARN";
  }
  if (humidity >= 80.0f) {
    outLevel = 1;
    return "HUM!";
  }
  outLevel = 0;
  return "OK";
}

void emitReading() {
  const float humidity = dht.readHumidity();
  const float tempC = dht.readTemperature();

  if (isnan(humidity) || isnan(tempC)) {
    sensorLevel = 2;
    copyFixed(p0Line1, "DHT11 Read Error");
    copyFixed(p0Line2, "Check Sensor D2");
    if (currentPage == 0) {
      renderCurrentPage();
    }
    updateLed(true);
    Serial.println(F("{\"ok\":false,\"error\":\"dht_read_failed\"}"));
    return;
  }

  char tempStr[8];
  char humStr[8];
  char line1[24];
  char line2[24];
  uint8_t lvl = 0;
  const char* tag = statusTagFor(tempC, humidity, lvl);
  sensorLevel = lvl;

  dtostrf(tempC, 4, 1, tempStr);
  dtostrf(humidity, 4, 1, humStr);

  snprintf(line1, sizeof(line1), "Temp: %s%cC", tempStr, (char)223);
  snprintf(line2, sizeof(line2), "Hum : %s%%  %s", humStr, tag);

  copyFixed(p0Line1, line1);
  copyFixed(p0Line2, line2);
  if (currentPage == 0) {
    renderCurrentPage();
  }
  updateLed(false);

  Serial.print(F("{\"ok\":true,\"temp_c\":"));
  Serial.print(tempC, 1);
  Serial.print(F(",\"humidity_pct\":"));
  Serial.print(humidity, 1);
  Serial.println(F("}"));
}

void handleSyncCommand(char* payload) {
  // Expected: <level>|<p1_l1>|<p1_l2>|<p2_l1>|<p2_l2>[|<night 0|1>]
  char* parts[6];
  uint8_t count = 0;
  char* cursor = payload;
  while (count < 6) {
    parts[count++] = cursor;
    char* sep = strchr(cursor, '|');
    if (sep == nullptr) {
      break;
    }
    *sep = '\0';
    cursor = sep + 1;
  }
  if (count < 5) {
    Serial.println(F("{\"sync\":\"error\",\"reason\":\"bad_args\"}"));
    return;
  }

  int parsedLevel = atoi(parts[0]);
  if (parsedLevel < 0) parsedLevel = 0;
  if (parsedLevel > 2) parsedLevel = 2;
  infraLevel = static_cast<uint8_t>(parsedLevel);

  copyFixed(p1Line1, parts[1]);
  copyFixed(p1Line2, parts[2]);
  copyFixed(p2Line1, parts[3]);
  copyFixed(p2Line2, parts[4]);

  if (count >= 6) {
    nightMode = (atoi(parts[5]) != 0);
    saveNightModeToEeprom(nightMode);
  }

  renderCurrentPage();
  updateLed(true);
  Serial.print(F("{\"sync\":\"ok\",\"night\":"));
  Serial.print(nightMode ? F("true") : F("false"));
  Serial.println(F("}"));
}

void handleSerialLine(char* line) {
  // Trim trailing CR/spaces
  size_t len = strlen(line);
  while (len > 0 && (line[len - 1] == '\r' || line[len - 1] == ' ' || line[len - 1] == '\t')) {
    line[--len] = '\0';
  }
  if (len == 0) {
    return;
  }
  if (strcmp(line, "READ") == 0) {
    emitReading();
    lastSampleMs = millis();
    return;
  }
  if (strncmp(line, "SYNC|", 5) == 0) {
    handleSyncCommand(line + 5);
    return;
  }
}

void pollSerial() {
  while (Serial.available() > 0) {
    const char c = static_cast<char>(Serial.read());
    if (c == '\n') {
      rxBuf[rxLen] = '\0';
      handleSerialLine(rxBuf);
      rxLen = 0;
    } else if (rxLen < sizeof(rxBuf) - 1) {
      rxBuf[rxLen++] = c;
    }
  }
}

void pollButton() {
  const int reading = digitalRead(BTN_PIN);
  const unsigned long now = millis();
  if (reading != lastRawBtn) {
    lastDebounceMs = now;
    lastRawBtn = reading;
  }
  if ((now - lastDebounceMs) >= DEBOUNCE_MS && reading != stableBtn) {
    stableBtn = reading;
    if (stableBtn == LOW) {
      currentPage = (currentPage + 1) % NUM_PAGES;
      renderCurrentPage();
    }
  }
}

void setup() {
  pinMode(LED_R_PIN, OUTPUT);
  pinMode(LED_G_PIN, OUTPUT);
  pinMode(LED_B_PIN, OUTPUT);
  pinMode(BTN_PIN, INPUT_PULLUP);
  setRgb(0, 0, 0);

  loadNightModeFromEeprom();

  Serial.begin(9600);
  lcd.begin(16, 2);
  renderCurrentPage();

  // Brief RGB LED self-test on boot (skipped during night mode to avoid 5-min cron flashes)
  if (!nightMode) {
    setRgb(45, 0, 0);
    delay(180);
    setRgb(0, 45, 0);
    delay(180);
    setRgb(0, 0, 45);
    delay(180);
  }
  updateLed(true);

  dht.begin();
  delay(STARTUP_DELAY_MS);
  emitReading();
  lastSampleMs = millis();
}

void loop() {
  pollButton();
  pollSerial();
  updateLed(false);

  const unsigned long now = millis();
  if (now - lastSampleMs >= SAMPLE_INTERVAL_MS) {
    lastSampleMs = now;
    emitReading();
  }
}
