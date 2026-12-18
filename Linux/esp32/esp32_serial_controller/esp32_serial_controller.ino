/*
 * ESP32 USB 串口指令执行器
 * ---------------------------------------------------------------------------
 * 硬件：ESP32 开发板通过 USB 数据线连电脑（Arduino IDE 里选择对应 COM 口）
 * 通信：115200 8N1，ASCII 文本按行传输，行尾 '\n'（自动兼容 '\r\n'）
 *
 * PC -> ESP32 指令（不区分大小写）：
 *   PING                回复 PONG
 *   LED_ON              点亮 LED（保持常亮）
 *   LED_OFF             熄灭 LED
 *   BLINK [n]           闪烁 n 次（默认 3 次，1~20）
 *   FACE                电脑端检测到人脸：闪 1 下示意（结束后恢复原常亮状态）
 *   FACE_LOST           电脑端人脸消失：仅回执，不改变 LED
 *   STATUS              回报当前状态
 *   ECHO <文本>         原样回显文本（串口链路自检用）
 *
 * ESP32 -> PC 回执：
 *   ACK:<指令>[:附加]   指令执行成功
 *   ERR:<原因>[:指令]   指令无法识别或参数非法
 *   STATE:LED=0|1,BLINK=<剩余次数>,UPTIME=<秒>
 *   PONG
 * ---------------------------------------------------------------------------
 * 闪烁用状态机实现，loop() 里不做 delay，保证接收串口不卡顿。
 */

#include <Arduino.h>

// ========================= 可按板子修改的配置 =========================
static const uint8_t LED_PIN = 2;              // 外接 LED 引脚（多数 ESP32 DevKit 板载 LED 为 GPIO2）
static const bool LED_ACTIVE_LOW = false;      // 板载 LED 低电平点亮时改成 true
// ESP32-S3 开发板板载 WS2812 彩灯：没有外接 LED 时用它当指示灯。
// 不需要板载彩灯就把 RGB_LED_ENABLED 改成 false。
static const bool RGB_LED_ENABLED = true;
static const uint8_t RGB_LED_PIN = 48;         // ESP32-S3 DevKit 板载 RGB 灯一般为 GPIO48
static const uint8_t RGB_ON_R = 0;             // 点亮颜色（0~255）：绿色
static const uint8_t RGB_ON_G = 64;
static const uint8_t RGB_ON_B = 0;
static const uint32_t SERIAL_BAUD = 115200;    // 必须与电脑端 BAUD_RATE 一致
static const uint16_t BLINK_ON_MS = 120;       // 闪烁：亮 / 灭 各持续时长
static const uint16_t BLINK_OFF_MS = 120;
static const uint8_t BLINK_DEFAULT = 3;
static const size_t MAX_LINE = 64;             // 单行最大长度，超出丢弃
// =====================================================================

char lineBuf[MAX_LINE + 1];
size_t lineLen = 0;

bool desiredLedOn = false;      // 语音指令设定的常亮状态（闪烁结束后恢复到此状态）
bool ledPinLevel = false;       // 当前 LED 逻辑状态
uint8_t blinkLeft = 0;          // 剩余闪烁次数
bool blinkLit = false;          // 当前是否处于“亮”的半周期
uint32_t blinkStamp = 0;        // 上一个半周期的起始时间

void ledWrite(bool on) {
  ledPinLevel = on;
  digitalWrite(LED_PIN, LED_ACTIVE_LOW ? (on ? LOW : HIGH) : (on ? HIGH : LOW));
  if (RGB_LED_ENABLED) {
    // 板载 WS2812：亮=绿色，灭=全黑（neopixelWrite 由 ESP32 内核提供）
    if (on) {
      neopixelWrite(RGB_LED_PIN, RGB_ON_R, RGB_ON_G, RGB_ON_B);
    } else {
      neopixelWrite(RGB_LED_PIN, 0, 0, 0);
    }
  }
}

void printState() {
  Serial.print(F("STATE:LED="));
  Serial.print(desiredLedOn ? 1 : 0);
  Serial.print(F(",BLINK="));
  Serial.print(blinkLeft);
  Serial.print(F(",UPTIME="));
  Serial.println(millis() / 1000UL);
}

void ack(const char *cmd, const char *extra = nullptr) {
  Serial.print(F("ACK:"));
  Serial.print(cmd);
  if (extra != nullptr && *extra != '\0') {
    Serial.print(':');
    Serial.print(extra);
  }
  Serial.println();
}

void fail(const char *reason, const char *cmd = nullptr) {
  Serial.print(F("ERR:"));
  Serial.print(reason);
  if (cmd != nullptr && *cmd != '\0') {
    Serial.print(':');
    Serial.print(cmd);
  }
  Serial.println();
}

// 立即设定常亮状态，并取消进行中的闪烁
void setLed(bool on) {
  desiredLedOn = on;
  blinkLeft = 0;
  blinkLit = false;
  ledWrite(on);
}

void startBlink(uint8_t times) {
  if (times == 0) {
    blinkLeft = 0;
    ledWrite(desiredLedOn);
    return;
  }
  blinkLeft = times;
  blinkLit = true;
  ledWrite(true);
  blinkStamp = millis();
}

void serviceBlink() {
  if (blinkLeft == 0) {
    return;
  }
  uint32_t now = millis();
  if (blinkLit) {
    if (now - blinkStamp >= BLINK_ON_MS) {
      blinkLit = false;
      ledWrite(false);
      blinkStamp = now;
    }
  } else {
    if (now - blinkStamp >= BLINK_OFF_MS) {
      blinkLeft--;
      if (blinkLeft == 0) {
        ledWrite(desiredLedOn);   // 闪完恢复到指令设定的状态
        return;
      }
      blinkLit = true;
      ledWrite(true);
      blinkStamp = now;
    }
  }
}

// 解析一行并执行。line 会被就地修改。
void processLine(char *line) {
  while (*line == ' ' || *line == '\t') {
    line++;
  }
  size_t len = strlen(line);
  while (len > 0 && (line[len - 1] == ' ' || line[len - 1] == '\t' || line[len - 1] == '\r')) {
    line[--len] = '\0';
  }
  if (len == 0) {
    return;
  }

  // 关键字统一转大写，参数保留原文（ECHO 需要原样返回）
  char upper[MAX_LINE + 1];
  for (size_t i = 0; i <= len; i++) {
    upper[i] = (char)toupper((unsigned char)line[i]);
  }

  char *arg = upper;
  while (*arg != '\0' && *arg != ' ' && *arg != ':') {
    arg++;
  }
  if (*arg != '\0') {
    *arg = '\0';
    arg++;
    while (*arg == ' ' || *arg == ':') {
      arg++;
    }
  }
  const char *rawArg = line + (arg - upper);

  if (strcmp(upper, "PING") == 0) {
    Serial.println(F("PONG"));
    return;
  }

  if (strcmp(upper, "LED_ON") == 0) {
    setLed(true);
    ack("LED_ON");
    printState();
    return;
  }

  if (strcmp(upper, "LED_OFF") == 0) {
    setLed(false);
    ack("LED_OFF");
    printState();
    return;
  }

  if (strcmp(upper, "BLINK") == 0) {
    long times = (*rawArg != '\0') ? atol(rawArg) : BLINK_DEFAULT;
    if (times < 1) {
      times = 1;
    }
    if (times > 20) {
      times = 20;
    }
    startBlink((uint8_t)times);
    char buf[8];
    snprintf(buf, sizeof(buf), "%ld", times);
    ack("BLINK", buf);
    return;
  }

  if (strcmp(upper, "FACE") == 0) {
    ack("FACE");
    startBlink(1);          // 闪一下表示检测到人脸，结束后恢复常亮状态
    return;
  }

  if (strcmp(upper, "FACE_LOST") == 0) {
    ack("FACE_LOST");
    return;
  }

  if (strcmp(upper, "STATUS") == 0) {
    ack("STATUS");
    printState();
    return;
  }

  if (strcmp(upper, "ECHO") == 0) {
    ack("ECHO", rawArg);
    return;
  }

  fail("UNKNOWN", line);
}

void setup() {
  pinMode(LED_PIN, OUTPUT);
  ledWrite(false);
  Serial.begin(SERIAL_BAUD);
  Serial.setTimeout(50);
  delay(300);

  Serial.println();
  Serial.println(F("ESP32 serial controller ready (vision+voice v1)"));
  Serial.print(F("BAUD="));
  Serial.println(SERIAL_BAUD);
  Serial.println(F("CMD> PING | LED_ON | LED_OFF | BLINK [n] | FACE | FACE_LOST | STATUS | ECHO <text>"));
  printState();
}

void loop() {
  serviceBlink();

  while (Serial.available() > 0) {
    char ch = (char)Serial.read();
    if (ch == '\n') {
      lineBuf[lineLen] = '\0';
      if (lineLen > 0) {
        processLine(lineBuf);
      }
      lineLen = 0;
    } else if (ch != '\r') {
      if (lineLen < MAX_LINE) {
        lineBuf[lineLen++] = ch;
      } else {
        lineLen = 0;              // 超长行整行丢弃，避免解析错乱
        fail("LINE_TOO_LONG");
      }
    }
  }
}
