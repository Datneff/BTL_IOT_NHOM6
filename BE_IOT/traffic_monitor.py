import cv2
import numpy as np
from ultralytics import YOLO
from flask import Flask, render_template, Response, request, jsonify
from flask_socketio import SocketIO
import paho.mqtt.client as mqtt
import sqlite3
import threading
import time
import json
from datetime import datetime
from collections import deque

# Khởi tạo Flask và SocketIO
app = Flask(__name__)
socketio = SocketIO(app, cors_allowed_origins="*")

# Cấu hình MQTT
MQTT_BROKER = "192.168.0.102"
MQTT_PORT = 1883
MQTT_TOPIC_CONTROL = "traffic_lights/cycles"
MQTT_TOPIC_STATUS = "traffic_lights/status"
mqtt_client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
try:
    mqtt_client.connect(MQTT_BROKER, MQTT_PORT, 60)
except Exception as e:
    print(f"Lỗi kết nối MQTT: {e}")
    exit(1)

# Tải mô hình YOLO
model = YOLO("yolov8n.pt")

# Biến toàn cục
current_device_id = None
cap = None
vehicle_count_1 = 0
vehicle_count_2 = 0
density_1 = 0.0
density_2 = 0.0
GREEN_TIME_1 = 20000  # Mặc định 20s
GREEN_TIME_2 = 20000
YELLOW_TIME_1 = 5000  # Cố định 5s
YELLOW_TIME_2 = 5000
RED_TIME_1 = 45000   # Mặc định 45s
RED_TIME_2 = 45000
current_phase = "PHASE1_GREEN"
countdown = GREEN_TIME_1 / 1000
ROI_1 = [(46, 200, 1800, 1700)]
ROI_2 = [(1900, 200, 1400, 1600)]
density_history = deque(maxlen=10)

# Hàm kết nối SQLite an toàn
def get_db_connection():
    conn = sqlite3.connect("traffic.db", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn

# Tạo bảng nếu chưa có
with get_db_connection() as conn:
    cursor = conn.cursor()
    cursor.execute('''CREATE TABLE IF NOT EXISTS devices (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        name TEXT NOT NULL,
                        source TEXT NOT NULL)''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS stats (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        device_id INTEGER,
                        timestamp TEXT,
                        vehicle_count_1 INTEGER,
                        vehicle_count_2 INTEGER,
                        density_1 REAL,
                        density_2 REAL)''')
    cursor.execute("INSERT OR IGNORE INTO devices (name, source) VALUES (?, ?)", ("Camera 1", "27260-362770008_medium.mp4"))
    conn.commit()

# MQTT callback
def on_message(client, userdata, msg):
    global current_phase, countdown
    if msg.topic == MQTT_TOPIC_STATUS:
        try:
            payload = json.loads(msg.payload.decode())
            current_phase = payload.get("phase", current_phase)
            countdown = payload.get("countdown", countdown)
            print(f"Nhận trạng thái: phase={current_phase}, countdown={countdown}")
            # Gửi cập nhật qua SocketIO
            socketio.emit('update_status', {
                'phase': current_phase,
                'countdown': countdown,
                'green1': GREEN_TIME_1 / 1000,
                'green2': GREEN_TIME_2 / 1000,
                'red1': RED_TIME_1 / 1000,
                'red2': RED_TIME_2 / 1000,
                'count1': vehicle_count_1,
                'count2': vehicle_count_2,
                'density1': density_1,
                'density2': density_2
            })
        except Exception as e:
            print(f"Lỗi phân tích MQTT status: {e}")

mqtt_client.on_message = on_message
mqtt_client.subscribe(MQTT_TOPIC_STATUS)
mqtt_client.loop_start()

# Khởi tạo video capture
def init_capture(device_id):
    global cap, current_device_id
    if cap is not None:
        cap.release()
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT source FROM devices WHERE id = ?", (device_id,))
        source = cursor.fetchone()
        if source:
            cap = cv2.VideoCapture(source[0])
            current_device_id = device_id
            if not cap.isOpened():
                print(f"Lỗi: Không thể mở nguồn video {source[0]}")
                return False
            print(f"Đã khởi tạo video capture cho thiết bị {device_id} với nguồn {source[0]}")
            return True
    print(f"Lỗi: Không tìm thấy thiết bị với id {device_id}")
    return False

# === SỬA LỖI Ở ĐÂY ===
def analyze_density():
    global GREEN_TIME_1, GREEN_TIME_2, RED_TIME_1, RED_TIME_2
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT density_1, density_2 FROM stats WHERE device_id = ? ORDER BY timestamp DESC LIMIT 10", (current_device_id,))
        recent_densities = cursor.fetchall()
        if recent_densities:
            avg_density_1 = sum(d[0] for d in recent_densities) / len(recent_densities)
            avg_density_2 = sum(d[1] for d in recent_densities) / len(recent_densities)
            density_history.append((avg_density_1, avg_density_2))

            # Tính trung bình từ lịch sử
            if density_history:
                hist_avg_1 = sum(d[0] for d in density_history) / len(density_history)
                hist_avg_2 = sum(d[1] for d in density_history) / len(density_history)
            else:
                hist_avg_1, hist_avg_2 = avg_density_1, avg_density_2

            # Điều chỉnh thời gian dựa trên ngưỡng mật độ
            total_density = hist_avg_1 + hist_avg_2
            base_time = 15000  # 15s
            max_time = 60000   # 60s
            min_time = 10000   # 10s
            cycle_limit = 120000  # 120s

            # SỬA: Tránh chia gần 0, nếu tổng mật độ < 0.05 coi như không có xe
            if total_density > 0.05:
                if hist_avg_1 > 0.7 or hist_avg_2 > 0.7:  # Ngưỡng cao
                    GREEN_TIME_1 = min(max_time, base_time + int(30000 * (hist_avg_1 / total_density)))
                    GREEN_TIME_2 = min(max_time, base_time + int(30000 * (hist_avg_2 / total_density)))
                elif hist_avg_1 < 0.3 and hist_avg_2 < 0.3:  # Ngưỡng thấp
                    GREEN_TIME_1 = max(min_time, int(base_time * (hist_avg_1 / total_density)))
                    GREEN_TIME_2 = max(min_time, int(base_time * (hist_avg_2 / total_density)))
                else:  # Mật độ trung bình
                    GREEN_TIME_1 = max(min_time, base_time + int(15000 * (hist_avg_1 / total_density)))
                    GREEN_TIME_2 = max(min_time, base_time + int(15000 * (hist_avg_2 / total_density)))
            else:
                # Nếu gần như không có xe, trả về giá trị tối thiểu hợp lý
                GREEN_TIME_1 = min_time
                GREEN_TIME_2 = min_time

            # Tính thời gian đỏ dựa trên tổng chu kỳ (120s - xanh - vàng)
            total_time_1 = GREEN_TIME_1 + YELLOW_TIME_1
            total_time_2 = GREEN_TIME_2 + YELLOW_TIME_2
            RED_TIME_2 = max(min_time, cycle_limit - total_time_1 - YELLOW_TIME_2)
            RED_TIME_1 = max(min_time, cycle_limit - total_time_2 - YELLOW_TIME_1)

            # Đảm bảo không vượt max_time
            GREEN_TIME_1 = min(GREEN_TIME_1, max_time)
            GREEN_TIME_2 = min(GREEN_TIME_2, max_time)
            RED_TIME_1 = min(RED_TIME_1, max_time)
            RED_TIME_2 = min(RED_TIME_2, max_time)

            # Gửi thời gian qua MQTT
            mqtt_message = f"{GREEN_TIME_1},{YELLOW_TIME_1},{GREEN_TIME_2},{YELLOW_TIME_2},{RED_TIME_1},{RED_TIME_2}"
            mqtt_client.publish(MQTT_TOPIC_CONTROL, mqtt_message)
            print(f"Điều chỉnh thời gian: {mqtt_message}")
            # Cập nhật qua SocketIO
            socketio.emit('update_status', {
                'phase': current_phase,
                'countdown': countdown,
                'green1': GREEN_TIME_1 / 1000,
                'green2': GREEN_TIME_2 / 1000,
                'red1': RED_TIME_1 / 1000,
                'red2': RED_TIME_2 / 1000,
                'count1': vehicle_count_1,
                'count2': vehicle_count_2,
                'density1': density_1,
                'density2': density_2
            })

# Phân tích video
def analyze_traffic():
    global vehicle_count_1, vehicle_count_2, density_1, density_2
    while True:
        if cap is None or not cap.isOpened():
            time.sleep(1)
            continue
        ret, frame = cap.read()
        if not ret:
            print("Video đã kết thúc, phát lại từ đầu")
            cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            continue

        # Resize khung hình để tối ưu hiệu suất
        frame = cv2.resize(frame, (1280, 720))
        scale_x = 3840 / 1280
        scale_y = 2160 / 720
        scaled_ROI_1 = [(int(ROI_1[0][0]/scale_x), int(ROI_1[0][1]/scale_y),
                         int(ROI_1[0][2]/scale_x), int(ROI_1[0][3]/scale_y))]
        scaled_ROI_2 = [(int(ROI_2[0][0]/scale_x), int(ROI_2[0][1]/scale_y),
                         int(ROI_2[0][2]/scale_x), int(ROI_2[0][3]/scale_y))]

        # Phát hiện xe
        results = model(frame, classes=[2, 3, 5, 7])  # Car, motorcycle, bus, truck
        vehicle_count_1 = 0
        vehicle_count_2 = 0

        for result in results:
            boxes = result.boxes.xyxy.cpu().numpy()
            for box in boxes:
                x1, y1, x2, y2 = map(int, box[:4])
                if (x1 >= scaled_ROI_1[0][0] and x2 <= scaled_ROI_1[0][0] + scaled_ROI_1[0][2] and
                    y1 >= scaled_ROI_1[0][1] and y2 <= scaled_ROI_1[0][1] + scaled_ROI_1[0][3]):
                    vehicle_count_1 += 1
                elif (x1 >= scaled_ROI_2[0][0] and x2 <= scaled_ROI_2[0][0] + scaled_ROI_2[0][2] and
                      y1 >= scaled_ROI_2[0][1] and y2 <= scaled_ROI_2[0][1] + scaled_ROI_2[0][3]):
                    vehicle_count_2 += 1

        # Tính mật độ
        max_vehicles = 50
        density_1 = min(vehicle_count_1 / max_vehicles, 1.0)
        density_2 = min(vehicle_count_2 / max_vehicles, 1.0)

        # Lưu thống kê
        if current_device_id is not None:
            with get_db_connection() as conn:
                cursor = conn.cursor()
                cursor.execute('''INSERT INTO stats (device_id, timestamp, vehicle_count_1, vehicle_count_2, density_1, density_2)
                                VALUES (?, ?, ?, ?, ?, ?)''',
                              (current_device_id, datetime.now().isoformat(), vehicle_count_1, vehicle_count_2, density_1, density_2))
                conn.commit()

        # Phân tích và điều chỉnh thời gian
        analyze_density()

        # Vẽ ROI và thông tin
        cv2.rectangle(frame, (scaled_ROI_1[0][0], scaled_ROI_1[0][1]),
                      (scaled_ROI_1[0][0] + scaled_ROI_1[0][2], scaled_ROI_1[0][1] + scaled_ROI_1[0][3]), (0, 255, 0), 2)
        cv2.rectangle(frame, (scaled_ROI_2[0][0], scaled_ROI_2[0][1]),
                      (scaled_ROI_2[0][0] + scaled_ROI_2[0][2], scaled_ROI_2[0][1] + scaled_ROI_2[0][3]), (0, 0, 255), 2)
        cv2.putText(frame, f"H1: {vehicle_count_1} xe (Mật độ: {density_1:.2f})", (10, 30),
                    cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 255, 0), 2)
        cv2.putText(frame, f"H2: {vehicle_count_2} xe (Mật độ: {density_2:.2f})", (10, 60),
                    cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 0, 255), 2)

        # Mã hóa khung hình
        ret, buffer = cv2.imencode('.jpg', frame)
        frame = buffer.tobytes()
        yield (b'--frame\r\n'
               b'Content-Type: image/jpeg\r\n\r\n' + frame + b'\r\n')

# Routes
@app.route('/')
def index():
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id, name FROM devices")
        devices = cursor.fetchall()
        if not devices:
            return render_template('index.html', devices=devices, no_devices=True,
                                green1=GREEN_TIME_1/1000, green2=GREEN_TIME_2/1000,
                                red1=RED_TIME_1/1000, red2=RED_TIME_2/1000,
                                count1=vehicle_count_1, count2=vehicle_count_2,
                                density1=density_1, density2=density_2,
                                phase=current_phase, countdown=countdown)
        if current_device_id is None:
            init_capture(devices[0][0])
        if current_device_id is None:
            return render_template('index.html', devices=devices, error="Không thể khởi tạo thiết bị video",
                                green1=GREEN_TIME_1/1000, green2=GREEN_TIME_2/1000,
                                red1=RED_TIME_1/1000, red2=RED_TIME_2/1000,
                                count1=vehicle_count_1, count2=vehicle_count_2,
                                density1=density_1, density2=density_2,
                                phase=current_phase, countdown=countdown)
        return render_template('index.html', devices=devices, current_device_id=current_device_id,
                            green1=GREEN_TIME_1/1000, green2=GREEN_TIME_2/1000,
                            red1=RED_TIME_1/1000, red2=RED_TIME_2/1000,
                            count1=vehicle_count_1, count2=vehicle_count_2,
                            density1=density_1, density2=density_2,
                            phase=current_phase, countdown=countdown)

@app.route('/video_feed/<int:device_id>')
def video_feed(device_id):
    if init_capture(device_id):
        return Response(analyze_traffic(), mimetype='multipart/x-mixed-replace; boundary=frame')
    return "Lỗi: Không thể mở nguồn video.", 500

@app.route('/stats')
def stats():
    return render_template('stats.html')

@app.route('/api/stats')
def api_stats():
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT timestamp, vehicle_count_1, vehicle_count_2, density_1, density_2 FROM stats WHERE device_id = ? ORDER BY timestamp DESC LIMIT 100", (current_device_id,))
        data = cursor.fetchall()
        return jsonify([{"timestamp": row[0], "count1": row[1], "count2": row[2], "density1": row[3], "density2": row[4]} for row in data])

@app.route('/devices', methods=['GET', 'POST'])
def devices():
    with get_db_connection() as conn:
        cursor = conn.cursor()
        if request.method == 'POST':
            action = request.form.get('action')
            if action == 'add':
                name = request.form['name']
                source = request.form['source']
                cursor.execute("INSERT INTO devices (name, source) VALUES (?, ?)", (name, source))
                conn.commit()
            elif action == 'edit':
                device_id = request.form['id']
                name = request.form['name']
                source = request.form['source']
                cursor.execute("UPDATE devices SET name = ?, source = ? WHERE id = ?", (name, source, device_id))
                conn.commit()
            elif action == 'delete':
                device_id = request.form['id']
                cursor.execute("DELETE FROM devices WHERE id = ?", (device_id,))
                conn.commit()
        cursor.execute("SELECT id, name, source FROM devices")
        devices = cursor.fetchall()
        return render_template('devices.html', devices=devices)

@app.route('/update_timings', methods=['POST'])
def update_timings():
    global GREEN_TIME_1, GREEN_TIME_2, RED_TIME_1, RED_TIME_2
    GREEN_TIME_1 = int(float(request.form['green1']) * 1000)
    GREEN_TIME_2 = int(float(request.form['green2']) * 1000)
    RED_TIME_1 = int(float(request.form['red1']) * 1000)
    RED_TIME_2 = int(float(request.form['red2']) * 1000)
    # Đảm bảo tổng chu kỳ không vượt quá 120s
    cycle_limit = 120000
    total_time_1 = GREEN_TIME_1 + YELLOW_TIME_1 + RED_TIME_1
    total_time_2 = GREEN_TIME_2 + YELLOW_TIME_2 + RED_TIME_2
    if total_time_1 > cycle_limit:
        RED_TIME_1 = max(10000, cycle_limit - GREEN_TIME_1 - YELLOW_TIME_1)
    if total_time_2 > cycle_limit:
        RED_TIME_2 = max(10000, cycle_limit - GREEN_TIME_2 - YELLOW_TIME_2)
    mqtt_message = f"{GREEN_TIME_1},{YELLOW_TIME_1},{GREEN_TIME_2},{YELLOW_TIME_2},{RED_TIME_1},{RED_TIME_2}"
    mqtt_client.publish(MQTT_TOPIC_CONTROL, mqtt_message)
    socketio.emit('update_status', {
        'phase': current_phase,
        'countdown': countdown,
        'green1': GREEN_TIME_1 / 1000,
        'green2': GREEN_TIME_2 / 1000,
        'red1': RED_TIME_1 / 1000,
        'red2': RED_TIME_2 / 1000,
        'count1': vehicle_count_1,
        'count2': vehicle_count_2,
        'density1': density_1,
        'density2': density_2
    })
    return index()

if __name__ == '__main__':
    threading.Thread(target=analyze_traffic, daemon=True).start()
    socketio.run(app, host='0.0.0.0', port=5000)
