# Offline LAN-Based Real-Time Chat Application Using TCP/IP and Socket Programming

## 1. Project Introduction

**LAN-Chat** is a complete offline Local Area Network (LAN) real-time messaging and file-sharing web application built with **Python**, **Flask**, **Flask-SocketIO**, **Socket.IO**, **SQLite**, **HTML5**, **CSS3**, and **JavaScript**.

It allows multiple computers connected to the same Wi-Fi router, Ethernet switch, or local hotspot to chat privately, collaborate in groups, transfer files locally, and monitor live application-level network activity **without any internet connection or cloud service**.

---

## 2. Features

- **Professional Dark Landing Page**: Explains offline LAN messaging, TCP/IP architecture, and links directly to `/login`.
- **User Registration & Login**: Unique usernames, secure password hashing (`werkzeug.security`), session authentication, and online/offline status tracking.
- **Real-Time Private Chat (1-to-1)**: Instant messaging via Socket.IO WebSockets, sender/receiver labels, timestamps, unread message counters, and persistent history.
- **Real-Time Group Chat**: Create named groups, add members, view member status, and restrict group access exclusively to group members.
- **Local File Sharing**: Upload and download files (up to 10 MB, configurable) stored locally in `uploads/` with filename sanitization, extension allowlisting, and access control.
- **SQLite Persistence (`instance/chat.db`)**: Stores `users`, `messages`, `groups`, `group_members`, and `files` across server restarts.
- **Read-Only Database Admin Page (`/admin/database`)**: Restricted to administrator users (first registered user automatically receives admin privileges) with password hashes never exposed.
- **Network Monitoring Dashboard (`/network-monitor`)**: Shows server status, dynamically detected LAN IPv4, port, connected Socket.IO clients (username, IP, connection time), and real-time application event logs (clearly distinguished from raw TCP packets).

---

## 3. Technologies Used

- **Backend**: Python, Flask, Flask-SocketIO, Socket.IO, SQLite (`sqlite3`)
- **Frontend**: HTML5, CSS3 (strict `#111827` dark charcoal + `#3B82F6` blue theme), JavaScript (bundled local `socket.io.min.js` — zero CDN dependency)
- **Networking**: TCP/IP, Socket Programming (`0.0.0.0:5000`), WebSockets, LAN IPv4 communication
- **Tools**: Visual Studio Code, Python, DB Browser for SQLite, Wireshark, TShark

---

## 4. Project Architecture

```text
cn project/
├── app.py                  # Flask routes, Socket.IO handlers, LAN IP detection, NetworkMonitor
├── config.py               # Configuration (host, port, SQLite path, upload limits, allowed files)
├── db.py                   # SQLite schema initialization and parameterized database queries
├── requirements.txt        # Python dependencies
├── README.md               # Complete beginner guide, Firewall, DB Browser, and Wireshark docs
├── instance/
│   └── chat.db             # SQLite database (auto-created on first startup)
├── uploads/                # Local storage for uploaded chat files
├── templates/
│   ├── base.html
│   ├── index.html          # Landing page
│   ├── login.html          # Sign in / Register page
│   ├── dashboard.html      # Main LAN hub
│   ├── private_chat.html   # 1-to-1 real-time chat + file sharing
│   ├── group_chat.html     # Group chat + member management + file sharing
│   ├── network_monitor.html# Real-time Network Monitoring dashboard
│   ├── admin_database.html # Admin-only read-only SQLite inspector
│   └── error.html          # 403 / 404 error template
├── static/
│   ├── css/
│   │   └── style.css
│   └── js/
│       ├── socket.io.min.js# Bundled offline Socket.IO client
│       ├── main.js
│       ├── chat.js
│       └── monitor.js
└── tests/
    ├── test_database.py    # SQLite schema, hashing, persistence tests
    └── test_app.py         # Auth, Socket.IO chat, groups, files, monitor, restart tests
```

---

## 5. Prerequisites

- Windows 10 or Windows 11 (or another OS with Python 3.10+)
- Python installed and added to `PATH`
- Visual Studio Code (recommended editor/terminal)
- Two or more devices connected to the same LAN (Wi-Fi or Ethernet) for multi-computer testing
- Optional inspection tools:
  - **DB Browser for SQLite** (to inspect `instance/chat.db`)
  - **Wireshark / TShark** (to capture and inspect TCP/IP packets on port `5000`)

---

## 6. Installation Instructions (Windows CMD)

Open **Command Prompt (CMD)** inside the `cn project` folder (or open the integrated CMD terminal in VS Code):

```cmd
cd /d "C:\Users\Kavya\Desktop\cn project"
```

### Step 1: Create a Python Virtual Environment

```cmd
python -m venv .venv
```

### Step 2: Activate the Virtual Environment (CMD)

```cmd
.venv\Scripts\activate.bat
```

### Step 3: Install Required Dependencies

```cmd
pip install -r requirements.txt
```

*(Note: In this workspace, `.venv` and the required packages are already installed.)*

---

## 7. Running the Server

With `.venv` activated in Windows CMD:

```cmd
python app.py
```

Or run directly without activating:

```cmd
.venv\Scripts\python.exe app.py
```

When the server starts, it binds to `0.0.0.0:5000`, dynamically detects your LAN IPv4 address, and prints:

```text
  Bind Address   : 0.0.0.0:5000
  Local URL      : http://127.0.0.1:5000
  LAN Share URL  : http://<YOUR_LAN_IP>:5000
```

---

## 8. Finding Your Server IP & Connecting Other LAN Computers

### Finding the Server IPv4 Address Manually (Windows CMD)

Run:

```cmd
ipconfig
```

Look under your active adapter (**Wireless LAN adapter Wi-Fi** or **Ethernet adapter**) for the **IPv4 Address** (for example, `192.168.1.5` or `192.168.0.104`).

### Connecting Client Computers

On a second computer connected to the **same Wi-Fi/LAN**, open a web browser and go to:

```text
http://SERVER_LAN_IP:5000
```

Replace `SERVER_LAN_IP` with the actual IP printed by `app.py` (for example, `http://192.168.1.5:5000`). Do **not** use `127.0.0.1` or `localhost` on the second computer, because `127.0.0.1` always refers to the local device itself.

> **Note on Role Assignment:** The **first user** registered on a fresh database is automatically given Administrator privileges so they can open `/admin/database`. Every subsequent user is an ordinary user (`403 Forbidden` on `/admin/database`).

---

## 9. Configuring Windows Firewall (Important for Real LAN Access)

Windows Firewall blocks incoming connections on port `5000` from other LAN computers by default. **Do not turn off Windows Firewall.** Instead, allow only TCP port `5000` on your **Private** network profile:

1. Open **Windows Defender Firewall with Advanced Security** (press `Win + R`, type `wf.msc`, press Enter).
2. Click **Inbound Rules** on the left, then click **New Rule...** on the right.
3. Choose **Port** -> **Next**.
4. Select **TCP**, choose **Specific local ports**, and enter `5000` -> **Next**.
5. Choose **Allow the connection** -> **Next**.
6. Check **Private** (uncheck Public if on untrusted Wi-Fi) -> **Next**.
7. Name the rule `LAN-Chat Port 5000` -> **Finish**.

### Wi-Fi Client Isolation Warning

If two devices are on the same Wi-Fi network and Firewall port `5000` is open, yet the second computer still gets a connection timeout:

- Many college/campus Wi-Fi networks, guest Wi-Fi routers, and some mobile hotspots enable **AP Isolation / Client Isolation**, which blocks wireless clients from talking directly to each other at Layer 2/Layer 3.
- **Fix**: Connect using a home/lab router with Client Isolation disabled, an Ethernet switch, or a personal mobile hotspot that permits device-to-device LAN traffic.

---

## 10. Using SQLite & DB Browser for SQLite

All application data is stored in:

```text
instance\chat.db
```

Tables created automatically:

- `users` (`id`, `username`, `password_hash`, `is_admin`, `is_online`, `last_seen`, `created_at`)
- `messages` (`id`, `sender_id`, `receiver_id`, `group_id`, `content`, `file_id`, `is_read`, `created_at`)
- `groups` (`id`, `name`, `created_by`, `created_at`)
- `group_members` (`id`, `group_id`, `user_id`, `added_at`)
- `files` (`id`, `original_filename`, `stored_filename`, `file_size`, `mime_type`, `uploader_id`, `receiver_id`, `group_id`, `created_at`)

### Opening `chat.db` in DB Browser for SQLite

1. Launch **DB Browser for SQLite**.
2. Click **Open Database** and browse to `cn project\instance\chat.db`.
3. Click **Database Structure** to verify the 5 tables and foreign keys.
4. Click **Browse Data** and select `messages` or `users` to inspect stored rows.
5. Note: Passwords are stored as salted cryptographic hashes (`scrypt` / `pbkdf2`) and never in plaintext.

---

## 11. Wireshark & TShark Packet Analysis Guide

The **Network Monitor** page inside the app displays *application-level events* (Socket.IO connect/disconnect, message send, file transfer). To inspect **real raw TCP/IP packets on the wire**, use **Wireshark**.

### Step-by-Step Capture Instructions

1. **Open Wireshark** on the server computer (or a client computer).
2. **Select the active network interface**:
   - Choose **Wi-Fi** or **Ethernet** (whichever carries your LAN traffic; avoid Loopback unless testing on one machine).
3. **Start packet capture**: Click the blue shark-fin icon (**Start capturing packets**).
4. **Filter traffic** in the display filter bar at the top:
   ```text
   tcp.port == 5000
   ```
   Press Enter.
5. **Communicate between two LAN computers**:
   - Open `http://SERVER_LAN_IP:5000` on the second computer, log in, send private/group messages, and upload a file.
6. **Stop and save the capture**:
   - Click the red square (**Stop**), then go to **File -> Save As...** to save a `.pcapng` file for lab submission.

### Optional TShark CLI Capture (Windows CMD)

```cmd
"C:\Program Files\Wireshark\tshark.exe" -i "Wi-Fi" -f "tcp port 5000"
```

### Understanding What You See in Wireshark

- **Source IP & Destination IP**: Show the LAN IPv4 addresses of the client computer and the Flask server.
- **Source Port & Destination Port**: The client uses an ephemeral source port (e.g., `54321`), while the server listens on destination port `5000`.
- **TCP Flags**:
  - `[SYN]`, `[SYN, ACK]`, `[ACK]`: **TCP 3-way handshake** establishing the connection before any HTTP or WebSocket data is sent.
  - `[PSH, ACK]`: Data payload pushed across the socket (HTTP requests, Socket.IO/WebSocket frames).
  - `[FIN, ACK]`: Graceful TCP connection teardown when a client closes or disconnects.
- **Packet Length**: Total frame size on the wire (Ethernet + IP + TCP headers + payload).
- **WebSocket Communication**: Initially appears as `HTTP/1.1 101 Switching Protocols` (Socket.IO upgrading from HTTP polling to WebSocket), followed by TCP/WebSocket frames carrying chat events.
- **Important TCP Principle (Segmentation & Coalescing)**: **One chat message does not necessarily correspond to one TCP packet.** Because TCP is a stream-oriented protocol (not message-oriented), a large message or uploaded file is **segmented** into multiple TCP packets (up to the network MTU, typically ~1500 bytes), while very small rapid messages may be **combined** into a single TCP segment.

---

## 12. Testing the Application

Run the automated test suite in Windows CMD:

```cmd
.venv\Scripts\python.exe -m unittest discover -s tests -v
```

### Manual Multi-Computer Verification Checklist

1. Start `python app.py` on Computer A.
2. Open `http://SERVER_LAN_IP:5000` on Computer B on the same LAN.
3. Register User 1 on Computer A (admin) and User 2 on Computer B.
4. Send private messages and share a file between Computer A and Computer B.
5. Create a group, add User 2, and exchange group messages.
6. Open `/network-monitor` to watch live client IPs and events, and capture `tcp.port == 5000` in Wireshark.
7. Stop the server (`Ctrl+C`), restart `python app.py`, log back in, and verify all chat history remains intact.

---

## 13. Troubleshooting

- **`python` is not recognized**: Use `.venv\Scripts\python.exe` or add Python to your Windows `PATH`.
- **Port 5000 already in use**: Stop any previous Python process or run `python app.py --port 5001` (and update your firewall/Wireshark port filter to `5001`).
- **Second computer cannot connect**:
  - Verify both devices are on the same Wi-Fi/LAN subnet (`ipconfig`).
  - Confirm Windows Firewall allows TCP inbound port `5000` on Private networks.
  - Ensure Wi-Fi AP/Client Isolation is not enabled on the router/hotspot.
- **Upload fails with 413**: Default max upload size is `10 MB` (configurable via `MAX_UPLOAD_MB` environment variable).
