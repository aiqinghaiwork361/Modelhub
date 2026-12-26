#!/usr/bin/env python3
"""ModelHub desktop launcher: ensure WebUI running (hidden, pythonw), open browser. No console window.
Build: pyinstaller --noconsole --onefile --icon modelhub.ico ModelHub.py
"""
import socket, subprocess, time, webbrowser, os

URL = "http://127.0.0.1:8901"
APP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.py")

def up():
    s = socket.socket(); s.settimeout(0.8)
    try: return s.connect_ex(("127.0.0.1", 8901)) == 0
    finally: s.close()

if not up():
    # Prefer scheduled task (pythonw, hidden); fall back to direct pythonw spawn.
    r = subprocess.run(["schtasks", "/Run", "/TN", "ModelHubWebUI"],
                       capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    for _ in range(20):
        if up(): break
        time.sleep(0.5)
    if not up():
        pyw = None
        try:
            out = subprocess.run(["py", "-3", "-c", "import sys;print(sys.executable)"],
                                 capture_output=True, text=True,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.strip()
            cand = out.replace("python.exe", "pythonw.exe")
            if os.path.exists(cand): pyw = cand
        except Exception:
            pass
        if pyw:
            subprocess.Popen([pyw, APP], cwd=os.path.dirname(APP),
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            for _ in range(20):
                if up(): break
                time.sleep(0.5)
webbrowser.open(URL)
