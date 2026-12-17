# course-project

璇剧▼椤圭洰 / 灏忕粍鍗忎綔浠撳簱銆?
## 椤圭洰鍒楄〃

| 椤圭洰 | 鐩綍 | 璇存槑 |
| --- | --- | --- |
| ESP32 + PC 浜鸿劯/璇煶鑱斿姩 | [`Linux/`](Linux/) | 鎵嬫満褰撴憚鍍忓ご鍜岄害鍏嬮锛孭ython 鍋氫汉鑴告娴嬩笌璇煶鎸囦护璇嗗埆锛岀粡 USB 涓插彛鎺у埗 ESP32 鐨?LED |

## 鐩綍缁撴瀯

```
course-project/
鈹溾攢鈹€ .gitignore
鈹斺攢鈹€ Linux/                        ESP32 + PC 鑱斿姩瀹為獙
    鈹溾攢鈹€ README.md                 閮ㄧ讲璇存槑锛堟楠?/ 鏁呴殰鎺掓煡 / 楠屾敹娓呭崟锛?    鈹溾攢鈹€ esp32/
    鈹?  鈹斺攢鈹€ esp32_serial_controller/
    鈹?      鈹斺攢鈹€ esp32_serial_controller.ino    ESP32 鍥轰欢
    鈹斺攢鈹€ pc_app/
        鈹溾攢鈹€ main.py               涓荤▼搴忥紙閰嶇疆鍖?+ 涓诲惊鐜級
        鈹溾攢鈹€ face_engine.py        浜鸿劯妫€娴嬶紙mediapipe / face_recognition锛?        鈹溾攢鈹€ voice_worker.py       璇煶璇嗗埆鍚庡彴绾跨▼
        鈹溾攢鈹€ serial_link.py        涓插彛閫氫俊灏佽
        鈹溾攢鈹€ device_probe.py       鎽勫儚澶?/ 楹﹀厠椋?/ 涓插彛鎺㈡祴
        鈹溾攢鈹€ requirements.txt      Python 渚濊禆
        鈹斺攢鈹€ probe_snapshots/      璁惧鎺㈡祴蹇収
```

## 蹇€熷紑濮?
瀹屾暣姝ラ瑙?[Linux/README.md](Linux/README.md)銆?
```powershell
cd Linux/pc_app
python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt
python device_probe.py     # 纭鎽勫儚澶?/ 楹﹀厠椋?/ 涓插彛绱㈠紩
python main.py             # 杩愯涓荤▼搴?```

## 绯荤粺闇€姹?
- Python 3.10 / 3.11锛?4 浣嶏級
- ESP32 寮€鍙戞澘锛圓rduino IDE + ESP32 寮€鍙戞澘鏀寔锛屾尝鐗圭巼 115200锛?- 鎵嬫満绔?DroidCam 鎴?Iriun Webcam锛堣櫄鎷熸憚鍍忓ご / 楹﹀厠椋庯級
- 鍙€夛細VB-CABLE 铏氭嫙澹板崱锛堟妸鎵嬫満澹伴煶鍙樻垚鐢佃剳鍙綍闊崇殑杈撳叆璁惧锛?
## 鍗忎綔璇存槑

- 鎻愪氦鍓嶅厛鏈湴璺戦€氾紝鎻愪氦淇℃伅鍐欐竻妤氭敼浜嗕粈涔?- 鏂伴」鐩鍦ㄦ牴鐩綍寤虹嫭绔嬪瓙鐩綍锛屽苟鍦ㄤ笂闈㈢殑椤圭洰鍒楄〃閲岀櫥璁?- 涓嶈鎻愪氦 `__pycache__`銆佽櫄鎷熺幆澧冦€佹湰鍦版棩蹇楋紙宸插湪 `.gitignore` 鎺掗櫎锛?
## 鎴愬憳

- @fuxia2006