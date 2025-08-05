#include <WiFi.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>

// ======= Cấu hình WiFi và MQTT ===========
const char* ssid = "TP-Link_E668";
const char* password = "38315916";
const char* mqtt_server = "192.168.0.102";
const int mqtt_port = 1883;
const char* mqtt_topic_control = "traffic_lights/cycles";
const char* mqtt_topic_status = "traffic_lights/status";

// ======= Đèn giao thông - Hướng 1 =========
#define RED_LIGHT_1     18
#define YELLOW_LIGHT_1  19
#define GREEN_LIGHT_1   21

// ======= Đèn giao thông - Hướng 2 =========
#define RED_LIGHT_2     13
#define YELLOW_LIGHT_2  12
#define GREEN_LIGHT_2   14

// ========== LED 7 đoạn 2 số (10 chân, không dp) ==========
const int segments[] = {26, 27, 5, 4, 23, 25, 2};  // a, b, c, d, e, f, g
const int digits[] = {32, 33}; // DIG1 (hàng chục), DIG2 (hàng đơn vị)
const byte numbers[10][7] = {
  {0, 0, 0, 0, 0, 0, 1}, // 0
  {1, 0, 0, 1, 1, 1, 1}, // 1
  {0, 0, 1, 0, 0, 1, 0}, // 2
  {0, 0, 0, 0, 1, 1, 0}, // 3
  {1, 0, 0, 1, 1, 0, 0}, // 4
  {0, 1, 0, 0, 1, 0, 0}, // 5
  {0, 1, 0, 0, 0, 0, 0}, // 6
  {0, 0, 0, 1, 1, 1, 1}, // 7
  {0, 0, 0, 0, 0, 0, 0}, // 8
  {0, 0, 0, 0, 1, 0, 0}  // 9
};

// ========== Thời gian từng pha (ms) và biến tạm ==========
int GREEN_TIME_1 = 20000;
int YELLOW_TIME_1 = 5000;
int GREEN_TIME_2 = 20000;
int YELLOW_TIME_2 = 5000;
int NEW_GREEN_TIME_1 = GREEN_TIME_1;
int NEW_YELLOW_TIME_1 = YELLOW_TIME_1;
int NEW_GREEN_TIME_2 = GREEN_TIME_2;
int NEW_YELLOW_TIME_2 = YELLOW_TIME_2;
bool cycleChanged = false;

// ========== Đếm ngược, timer ==========
int countdown = GREEN_TIME_1 / 1000;
unsigned long previousMillis = 0;

// ========== Enum pha ==========
enum TrafficPhase {
  PHASE1_GREEN,
  PHASE1_YELLOW,
  PHASE2_GREEN,
  PHASE2_YELLOW
};
TrafficPhase currentPhase = PHASE1_GREEN;

// ========== MQTT ==========
WiFiClient espClient;
PubSubClient client(espClient);

// ========== Hàm LED 7 đoạn ==========
void displayDigit(int digit, int num) {
  digitalWrite(digits[0], LOW);
  digitalWrite(digits[1], LOW);
  digitalWrite(digits[digit], HIGH);
  for (int i = 0; i < 7; i++) {
    digitalWrite(segments[i], numbers[num][i]);
  }
  delayMicroseconds(500);
  digitalWrite(digits[digit], LOW);
}

void displayNumber(int num) {
  num = constrain(num, 0, 99);
  int digit1 = num / 10;
  int digit2 = num % 10;
  displayDigit(0, digit1);
  displayDigit(1, digit2);
}

// ========== Hàm giao thông ==========
void setAllLightsLow() {
  digitalWrite(RED_LIGHT_1, LOW);
  digitalWrite(YELLOW_LIGHT_1, LOW);
  digitalWrite(GREEN_LIGHT_1, LOW);
  digitalWrite(RED_LIGHT_2, LOW);
  digitalWrite(YELLOW_LIGHT_2, LOW);
  digitalWrite(GREEN_LIGHT_2, LOW);
}

void updateCycleIfNeeded() {
  if (cycleChanged) {
    // Kiểm tra giá trị hợp lệ
    if (NEW_GREEN_TIME_1 > 0 && NEW_YELLOW_TIME_1 > 0 && 
        NEW_GREEN_TIME_2 > 0 && NEW_YELLOW_TIME_2 > 0) {
      GREEN_TIME_1 = NEW_GREEN_TIME_1;
      YELLOW_TIME_1 = NEW_YELLOW_TIME_1;
      GREEN_TIME_2 = NEW_GREEN_TIME_2;
      YELLOW_TIME_2 = NEW_YELLOW_TIME_2;
      Serial.println("==> Đã cập nhật chu kỳ đèn mới từ MQTT!");
      Serial.print("H1 Xanh: "); Serial.print(GREEN_TIME_1/1000); Serial.print("s | Vàng: "); Serial.print(YELLOW_TIME_1/1000); Serial.println("s");
      Serial.print("H2 Xanh: "); Serial.print(GREEN_TIME_2/1000); Serial.print("s | Vàng: "); Serial.print(YELLOW_TIME_2/1000); Serial.println("s");
    } else {
      Serial.println("==> Lỗi: Giá trị thời gian MQTT không hợp lệ!");
    }
    cycleChanged = false;
  }
}

void updateTrafficPhase() {
  updateCycleIfNeeded();
  setAllLightsLow();
  String phaseStr;
  int redTime1 = GREEN_TIME_2 + YELLOW_TIME_2; // Đỏ H1 = Xanh H2 + Vàng H2
  int redTime2 = GREEN_TIME_1 + YELLOW_TIME_1; // Đỏ H2 = Xanh H1 + Vàng H1
  switch (currentPhase) {
    case PHASE1_GREEN:
      digitalWrite(GREEN_LIGHT_1, HIGH);
      digitalWrite(RED_LIGHT_2, HIGH);
      countdown = GREEN_TIME_1 / 1000;
      phaseStr = "PHASE1_GREEN";
      Serial.println("==> HƯỚNG 1: XANH | HƯỚNG 2: ĐỎ");
      currentPhase = PHASE1_YELLOW;
      break;
    case PHASE1_YELLOW:
      digitalWrite(YELLOW_LIGHT_1, HIGH);
      digitalWrite(RED_LIGHT_2, HIGH);
      countdown = YELLOW_TIME_1 / 1000;
      phaseStr = "PHASE1_YELLOW";
      Serial.println("==> HƯỚNG 1: VÀNG | HƯỚNG 2: ĐỎ");
      currentPhase = PHASE2_GREEN;
      break;
    case PHASE2_GREEN:
      digitalWrite(GREEN_LIGHT_2, HIGH);
      digitalWrite(RED_LIGHT_1, HIGH);
      countdown = GREEN_TIME_2 / 1000;
      phaseStr = "PHASE2_GREEN";
      Serial.println("==> HƯỚNG 2: XANH | HƯỚNG 1: ĐỎ");
      currentPhase = PHASE2_YELLOW;
      break;
    case PHASE2_YELLOW:
      digitalWrite(YELLOW_LIGHT_2, HIGH);
      digitalWrite(RED_LIGHT_1, HIGH);
      countdown = YELLOW_TIME_2 / 1000;
      phaseStr = "PHASE2_YELLOW";
      Serial.println("==> HƯỚNG 2: VÀNG | HƯỚNG 1: ĐỎ");
      currentPhase = PHASE1_GREEN;
      break;
  }
  // Log trạng thái đèn vật lý
  Serial.print("Đèn H1: R="); Serial.print(digitalRead(RED_LIGHT_1));
  Serial.print(", Y="); Serial.print(digitalRead(YELLOW_LIGHT_1));
  Serial.print(", G="); Serial.println(digitalRead(GREEN_LIGHT_1));
  Serial.print("Đèn H2: R="); Serial.print(digitalRead(RED_LIGHT_2));
  Serial.print(", Y="); Serial.print(digitalRead(YELLOW_LIGHT_2));
  Serial.print(", G="); Serial.println(digitalRead(GREEN_LIGHT_2));
  Serial.print("Thời gian đếm ngược: "); Serial.println(countdown);
  // Gửi trạng thái qua MQTT
  StaticJsonDocument<200> doc;
  doc["phase"] = phaseStr;
  doc["countdown"] = countdown;
  doc["green1"] = GREEN_TIME_1 / 1000;
  doc["red1"] = redTime1 / 1000;
  doc["green2"] = GREEN_TIME_2 / 1000;
  doc["red2"] = redTime2 / 1000;
  doc["yellow_time"] = YELLOW_TIME_1 / 1000; // Giả sử YELLOW_TIME_1 = YELLOW_TIME_2
  char buffer[256];
  serializeJson(doc, buffer);
  if (client.publish(mqtt_topic_status, buffer)) {
    Serial.println("==> Gửi trạng thái MQTT thành công!");
  } else {
    Serial.println("==> Lỗi: Không gửi được trạng thái MQTT!");
  }
}

// ========== MQTT callback ==========
void mqttCallback(char* topic, byte* payload, unsigned int length) {
  if (strcmp(topic, mqtt_topic_control) == 0) {
    String message = "";
    for (int i = 0; i < length; i++) message += (char)payload[i];
    int idx1 = message.indexOf(',');
    int idx2 = message.indexOf(',', idx1+1);
    int idx3 = message.indexOf(',', idx2+1);

    int newGreen1 = message.substring(0, idx1).toInt();
    int newYellow1 = message.substring(idx1+1, idx2).toInt();
    int newGreen2 = message.substring(idx2+1, idx3).toInt();
    int newYellow2 = message.substring(idx3+1).toInt();

    // Kiểm tra giá trị hợp lệ
    if (newGreen1 > 0 && newYellow1 > 0 && newGreen2 > 0 && newYellow2 > 0) {
      NEW_GREEN_TIME_1 = newGreen1;
      NEW_YELLOW_TIME_1 = newYellow1;
      NEW_GREEN_TIME_2 = newGreen2;
      NEW_YELLOW_TIME_2 = newYellow2;
      cycleChanged = true;
      Serial.println("==> Đã nhận chu kỳ đèn mới từ MQTT!");
      Serial.print("H1 Xanh: "); Serial.print(NEW_GREEN_TIME_1/1000); Serial.print("s | Vàng: "); Serial.print(NEW_YELLOW_TIME_1/1000); Serial.println("s");
      Serial.print("H2 Xanh: "); Serial.print(NEW_GREEN_TIME_2/1000); Serial.print("s | Vàng: "); Serial.print(NEW_YELLOW_TIME_2/1000); Serial.println("s");
    } else {
      Serial.println("==> Lỗi: Giá trị thời gian MQTT không hợp lệ!");
    }
  }
}

// ========== MQTT reconnect ==========
void reconnect() {
  while (!client.connected()) {
    Serial.print("Đang kết nối tới MQTT...");
    // Client ID độc đáo để tránh xung đột
    String clientId = "ESP32TrafficLight2Ways-" + String(random(0xffff), HEX);
    if (client.connect(clientId.c_str())) {
      Serial.println("Đã kết nối!");
      client.subscribe(mqtt_topic_control);
    } else {
      Serial.print("Lỗi, rc=");
      Serial.print(client.state());
      Serial.println(" thử lại sau 5 giây");
      delay(5000);
    }
  }
}

void setup() {
  Serial.begin(115200);

  // Thiết lập chân đèn
  pinMode(RED_LIGHT_1, OUTPUT);
  pinMode(YELLOW_LIGHT_1, OUTPUT);
  pinMode(GREEN_LIGHT_1, OUTPUT);
  pinMode(RED_LIGHT_2, OUTPUT);
  pinMode(YELLOW_LIGHT_2, OUTPUT);
  pinMode(GREEN_LIGHT_2, OUTPUT);

  // Thiết lập LED 7 đoạn
  for (int i = 0; i < 7; i++) {
    pinMode(segments[i], OUTPUT);
    digitalWrite(segments[i], HIGH); // Tắt tất cả (common anode)
  }
  pinMode(digits[0], OUTPUT);
  pinMode(digits[1], OUTPUT);
  digitalWrite(digits[0], LOW);
  digitalWrite(digits[1], LOW);

  // Khởi tạo trạng thái ban đầu
  setAllLightsLow();
  digitalWrite(GREEN_LIGHT_1, HIGH);
  digitalWrite(RED_LIGHT_2, HIGH);
  currentPhase = PHASE1_GREEN;
  countdown = GREEN_TIME_1 / 1000;

  Serial.println("HỆ THỐNG ĐÈN GIAO THÔNG 2 HƯỚNG + LED 7 ĐOẠN ĐÃ KHỞI ĐỘNG!");
  Serial.println("==> BẮT ĐẦU: HƯỚNG 1 XANH | HƯỚNG 2: ĐỎ");
  Serial.print("Thời gian đếm ngược: ");
  Serial.println(countdown);

  // Kết nối WiFi
  WiFi.begin(ssid, password);
  while (WiFi.status() != WL_CONNECTED) {
    delay(1000);
    Serial.println("Đang kết nối WiFi...");
  }
  Serial.println("WiFi đã kết nối!");

  // Thiết lập MQTT
  client.setServer(mqtt_server, mqtt_port);
  client.setCallback(mqttCallback);
}

void loop() {
  if (!client.connected()) {
    reconnect();
  }
  client.loop();

  // Quét LED 7 đoạn liên tục để tránh nhấp nháy
  for (int i = 0; i < 15; i++) {
    displayNumber(countdown);
  }

  // Cập nhật trạng thái mỗi giây
  unsigned long currentMillis = millis();
  if (currentMillis - previousMillis >= 1000) {
    previousMillis = currentMillis;
    if (countdown > 0) {
      countdown--;
      Serial.print("Pha hiện tại - Còn lại: ");
      Serial.println(countdown);
      // Gửi trạng thái qua MQTT
      String phaseStr = currentPhase == PHASE1_GREEN ? "PHASE1_GREEN" :
                        currentPhase == PHASE1_YELLOW ? "PHASE1_YELLOW" :
                        currentPhase == PHASE2_GREEN ? "PHASE2_GREEN" : "PHASE2_YELLOW";
      int redTime1 = GREEN_TIME_2 + YELLOW_TIME_2;
      int redTime2 = GREEN_TIME_1 + YELLOW_TIME_1;
      StaticJsonDocument<200> doc;
      doc["phase"] = phaseStr;
      doc["countdown"] = countdown;
      doc["green1"] = GREEN_TIME_1 / 1000;
      doc["red1"] = redTime1 / 1000;
      doc["green2"] = GREEN_TIME_2 / 1000;
      doc["red2"] = redTime2 / 1000;
      doc["yellow_time"] = YELLOW_TIME_1 / 1000;
      char buffer[256];
      serializeJson(doc, buffer);
      if (client.publish(mqtt_topic_status, buffer)) {
        Serial.println("==> Gửi trạng thái MQTT thành công!");
      } else {
        Serial.println("==> Lỗi: Không gửi được trạng thái MQTT!");
      }
    } else {
      updateTrafficPhase();
    }
  }
}