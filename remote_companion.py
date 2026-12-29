"""Two-machine LAN companion. Run with --role center or --role agent.

The center uses an operator-supplied TLS certificate; agents pin its SHA-256
fingerprint and authenticate with a shared pairing token. No shell execution.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import io
import json
import queue
import secrets
import socket
import ssl
import struct
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

from PIL import Image, ImageGrab, ImageTk

MAX_MESSAGE = 8 * 1024 * 1024
PORT = 8766
# Temporarily disabled; retain the A/B implementation for later use.
COMPANION_ENABLED = False
DISCOVERY_SERVICE = '_twistedgravity._tcp.local.'


def discover_centers(port, timeout=1.5):
    """Browse DNS-SD candidates; pinned TLS authenticates the selected host."""
    from zeroconf import ServiceBrowser, ServiceStateChange, Zeroconf
    addresses = []
    lock = threading.Lock()
    def changed(zeroconf, service_type, name, state_change):
        if state_change not in (ServiceStateChange.Added, ServiceStateChange.Updated):
            return
        info = zeroconf.get_service_info(service_type, name, timeout=1000)
        if info is None or info.port != port:
            return
        with lock:
            for address in info.parsed_addresses():
                if ':' not in address and address not in addresses:
                    addresses.append(address)
    with Zeroconf() as zc:
        browser = ServiceBrowser(zc, DISCOVERY_SERVICE, handlers=[changed])
        try:
            time.sleep(timeout)
        finally:
            browser.cancel()
    with lock:
        return list(addresses)


def send(sock, lock, payload):
    data = json.dumps(payload, separators=(',', ':')).encode('utf-8')
    if len(data) > MAX_MESSAGE:
        raise ValueError('message too large')
    with lock:
        sock.sendall(struct.pack('!I', len(data)) + data)


def receive(sock):
    def exact(n):
        chunks = bytearray()
        while len(chunks) < n:
            part = sock.recv(n - len(chunks))
            if not part:
                raise EOFError('connection closed')
            chunks.extend(part)
        return bytes(chunks)
    size = struct.unpack('!I', exact(4))[0]
    if size > MAX_MESSAGE:
        raise ValueError('message too large')
    return json.loads(exact(size))


def make_certificate(cert_path, key_path):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    from datetime import datetime, timedelta, timezone
    from pathlib import Path
    cert, key = Path(cert_path), Path(key_path)
    if cert.exists() and key.exists():
        return
    if cert.exists() or key.exists():
        raise RuntimeError('Certificate and key must both exist or both be absent')
    private = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'TwistedGravity companion')])
    now = datetime.now(timezone.utc)
    signed = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
              .public_key(private.public_key()).serial_number(x509.random_serial_number())
              .not_valid_before(now - timedelta(minutes=1))
              .not_valid_after(now + timedelta(days=3650)).sign(private, hashes.SHA256()))
    key.write_bytes(private.private_bytes(serialization.Encoding.PEM,
                    serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    cert.write_bytes(signed.public_bytes(serialization.Encoding.PEM))


class Center:
    def __init__(self, root, args):
        self.root, self.args = root, args
        self.clients = {}
        self.events = queue.Queue()
        self.selected = tk.StringVar()
        self.source = tk.StringVar(value='network')
        self.status = tk.StringVar(value='Starting server')
        self.frame = None
        root.title('TwistedGravity - Machine A')
        ttk.Label(root, textvariable=self.status).pack(anchor='w')
        ttk.Label(root, text='Certificate SHA-256 (enter on B):').pack(anchor='w')
        self.fingerprint = ttk.Entry(root, width=76)
        self.fingerprint.pack(fill='x')
        bar = ttk.Frame(root); bar.pack(fill='x')
        ttk.Label(bar, text='Machine B:').pack(side='left')
        self.choice = ttk.Combobox(bar, textvariable=self.selected, state='readonly', width=20)
        self.choice.pack(side='left')
        ttk.Radiobutton(bar, text='Network', variable=self.source, value='network').pack(side='left')
        ttk.Radiobutton(bar, text='HDMI capture', variable=self.source, value='hdmi').pack(side='left')
        ttk.Label(bar, text='Device:').pack(side='left')
        self.device = tk.StringVar(value='0'); ttk.Entry(bar, textvariable=self.device, width=4).pack(side='left')
        ttk.Button(bar, text='Open HDMI', command=self.open_hdmi).pack(side='left')
        self.canvas = tk.Label(root, text='Waiting for video', width=80, height=25, bg='black', fg='white')
        self.canvas.pack()
        self.canvas.bind('<Motion>', self.mouse_move)
        self.canvas.bind('<ButtonPress-1>', lambda e: self.button('left', True))
        self.canvas.bind('<ButtonRelease-1>', lambda e: self.button('left', False))
        self.canvas.bind('<ButtonPress-3>', lambda e: self.button('right', True))
        self.canvas.bind('<ButtonRelease-3>', lambda e: self.button('right', False))
        self.canvas.bind('<KeyPress>', lambda e: self.key(e, True))
        self.canvas.bind('<KeyRelease>', lambda e: self.key(e, False))
        self.canvas.bind('<FocusOut>', lambda e: self.command({'action':'release_all'}))
        self.canvas.bind('<Button-1>', lambda e: self.canvas.focus_set(), add='+')
        self.last_mouse = 0.0
        self.running = True
        self.capture = None
        root.protocol('WM_DELETE_WINDOW', self.close)
        threading.Thread(target=self.serve, daemon=True).start()
        root.after(50, self.poll)

    def serve(self):
        try:
            make_certificate(self.args.cert, self.args.key)
            pem = open(self.args.cert, encoding='ascii').read()
            fingerprint = hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest()
            self.events.put(('fingerprint', fingerprint))
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(self.args.cert, self.args.key)
            threading.Thread(target=self.discovery_server, daemon=True).start()
            with socket.socket() as server:
                server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                server.bind((self.args.bind, self.args.port)); server.listen(8); server.settimeout(1)
                self.events.put(('status', f'Listening on {self.args.bind}:{self.args.port}'))
                while self.running:
                    try: raw, addr = server.accept()
                    except socket.timeout: continue
                    threading.Thread(target=self.accept, args=(context, raw, addr), daemon=True).start()
        except Exception as exc:
            self.events.put(('status', f'Server error: {exc}'))

    def discovery_server(self):
        try:
            import psutil
            from zeroconf import ServiceInfo, Zeroconf
            addresses = []
            for records in psutil.net_if_addrs().values():
                for entry in records:
                    if entry.family == socket.AF_INET and not entry.address.startswith(('127.', '169.254.')):
                        if self.args.bind in ('0.0.0.0', entry.address):
                            addresses.append(socket.inet_aton(entry.address))
            if not addresses:
                raise RuntimeError('no active LAN IPv4 address found')
            instance = f"{socket.gethostname()}-{self.args.port}.{DISCOVERY_SERVICE}"
            info = ServiceInfo(DISCOVERY_SERVICE, instance, addresses=addresses,
                               port=self.args.port, properties={},
                               server=socket.gethostname().rstrip('.') + '.local.')
            with Zeroconf() as zc:
                zc.register_service(info)
                try:
                    while self.running:
                        time.sleep(0.5)
                finally:
                    zc.unregister_service(info)
        except Exception as exc:
            self.events.put(('status', f'Discovery unavailable: {exc}'))

    def accept(self, context, raw, addr):
        sock = None; name = None
        try:
            raw.settimeout(8); sock = context.wrap_socket(raw, server_side=True)
            hello = receive(sock)
            if hello.get('type') != 'hello' or not hmac.compare_digest(str(hello.get('token','')), self.args.token):
                raise ValueError('pairing rejected')
            name = str(hello.get('name','')).strip()[:48]
            if not name: raise ValueError('empty machine name')
            lock = threading.Lock()
            self.events.put(('connected', (name, sock, lock, addr)))
            send(sock, lock, {'type':'accepted'})
            sock.settimeout(12)
            while self.running:
                msg = receive(sock)
                if msg.get('type') == 'frame':
                    self.events.put(('frame', (name, msg.get('jpeg',''))))
                elif msg.get('type') == 'status':
                    self.events.put(('status', f'{name}: {str(msg.get("text", ""))[:100]}'))
        except Exception as exc:
            self.events.put(('status', f'{name or addr} disconnected: {exc}'))
        finally:
            if sock:
                try: sock.close()
                except OSError: pass
            else: raw.close()
            if name: self.events.put(('disconnected', (name, sock)))

    def poll(self):
        latest = None
        try:
            while True:
                typ, value = self.events.get_nowait()
                if typ == 'status': self.status.set(value)
                elif typ == 'fingerprint': self.fingerprint.delete(0,'end'); self.fingerprint.insert(0,value)
                elif typ == 'connected':
                    name, sock, lock, addr = value
                    old = self.clients.get(name)
                    if old:
                        try: old[0].close()
                        except OSError: pass
                    self.clients[name] = (sock, lock)
                    self.choice['values'] = tuple(self.clients)
                    if not self.selected.get(): self.selected.set(name)
                    self.status.set(f'{name} connected from {addr[0]}')
                elif typ == 'disconnected':
                    name, sock = value
                    if name in self.clients and self.clients[name][0] is sock:
                        del self.clients[name]; self.choice['values'] = tuple(self.clients)
                elif typ == 'frame' and value[0] == self.selected.get() and self.source.get() == 'network': latest = value[1]
        except queue.Empty: pass
        if latest:
            try:
                image = Image.open(io.BytesIO(base64.b64decode(latest, validate=True))).convert('RGB')
                self.display(image)
            except Exception: pass
        if self.capture is not None and self.source.get() == 'hdmi':
            ok, frame = self.capture.read()
            if ok:
                import cv2
                self.display(Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)))
        if self.running: self.root.after(50, self.poll)

    def display(self, image):
        image.thumbnail((960, 540))
        self.frame = ImageTk.PhotoImage(image)
        self.canvas.configure(image=self.frame, width=image.width, height=image.height)

    def open_hdmi(self):
        try:
            import cv2
            if self.capture: self.capture.release()
            self.capture = cv2.VideoCapture(int(self.device.get()), cv2.CAP_DSHOW)
            if not self.capture.isOpened(): raise RuntimeError('capture device unavailable')
            self.source.set('hdmi')
        except Exception as exc: self.status.set(f'HDMI: {exc}')

    def command(self, payload):
        item = self.clients.get(self.selected.get())
        if item:
            payload.update(type='input', id=secrets.token_hex(8), expires=time.time()+2)
            try: send(item[0], item[1], payload)
            except OSError: pass

    def mouse_move(self, event):
        if time.monotonic()-self.last_mouse < 0.05: return
        self.last_mouse = time.monotonic()
        self.command({'action':'move', 'x':max(0,min(1,event.x/max(1,self.canvas.winfo_width()))),
                      'y':max(0,min(1,event.y/max(1,self.canvas.winfo_height())))})
    def button(self, name, down): self.command({'action':'button', 'button':name, 'down':down})
    def key(self, event, down):
        if 1 <= int(event.keycode) <= 255: self.command({'action':'key', 'vk':int(event.keycode), 'down':down})
    def close(self):
        self.running = False
        if self.capture: self.capture.release()
        for sock, _ in self.clients.values():
            try: sock.close()
            except OSError: pass
        self.root.destroy()


class Agent:
    def __init__(self, root, args):
        self.root, self.args = root, args
        self.running = True; self.control = threading.Event(); self.events = queue.Queue()
        self.held = set(); self.buttons = set(); self.sock = None
        root.title('TwistedGravity - Machine B')
        self.status = tk.StringVar(value='Connecting')
        ttk.Label(root, textvariable=self.status).pack(padx=12, pady=8)
        self.enabled = tk.BooleanVar(value=False)
        ttk.Checkbutton(root, text='Allow remote mouse and keyboard', variable=self.enabled, command=self.toggle).pack(padx=12, pady=8)
        ttk.Label(root, text='Keep this window open. Disconnect releases held inputs.').pack(padx=12, pady=8)
        root.protocol('WM_DELETE_WINDOW', self.close)
        threading.Thread(target=self.run, daemon=True).start(); root.after(100, self.poll)

    def toggle(self):
        if self.enabled.get() and not self.args.simulate: self.control.set()
        else: self.control.clear(); self.release()
    def poll(self):
        try:
            while True: self.status.set(self.events.get_nowait())
        except queue.Empty: pass
        if self.running: self.root.after(100, self.poll)
    def release(self):
        if self.args.simulate: return
        import ctypes
        user = ctypes.windll.user32
        for vk in list(self.held): user.keybd_event(vk, 0, 2, 0)
        for button in list(self.buttons): user.mouse_event(4 if button == 'left' else 16, 0, 0, 0, 0)
        self.held.clear(); self.buttons.clear()
    def execute(self, m):
        if not self.control.is_set() or float(m.get('expires',0)) < time.time(): return
        import ctypes
        user = ctypes.windll.user32
        action = m.get('action')
        if action == 'release_all':
            self.release()
            return
        if action == 'move':
            x,y=float(m['x']),float(m['y'])
            if 0 <= x <= 1 and 0 <= y <= 1:
                user.SetCursorPos(int(x*(user.GetSystemMetrics(0)-1)), int(y*(user.GetSystemMetrics(1)-1)))
        elif action == 'key':
            vk=int(m['vk']); down=bool(m['down'])
            if 1 <= vk <= 255:
                user.keybd_event(vk,0,0 if down else 2,0)
                self.held.add(vk) if down else self.held.discard(vk)
        elif action == 'button' and m.get('button') in ('left','right'):
            button=m['button']; down=bool(m['down'])
            user.mouse_event((2 if down else 4) if button=='left' else (8 if down else 16),0,0,0,0)
            self.buttons.add(button) if down else self.buttons.discard(button)
    def run(self):
        while self.running:
            try:
                if self.args.host:
                    candidates = [self.args.host]
                else:
                    self.events.put('Searching local network for machine A…')
                    candidates = discover_centers(self.args.port)
                sock = None
                for host in candidates:
                    raw = None
                    try:
                        raw=socket.create_connection((host,self.args.port),timeout=3)
                        context=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT); context.check_hostname=False; context.verify_mode=ssl.CERT_NONE
                        candidate=context.wrap_socket(raw,server_hostname=host)
                        fingerprint=hashlib.sha256(candidate.getpeercert(binary_form=True)).hexdigest()
                        if not hmac.compare_digest(fingerprint, self.args.fingerprint.lower().replace(':','')):
                            candidate.close(); continue
                        sock=candidate
                        break
                    except (OSError, ssl.SSLError):
                        if raw: raw.close()
                if sock is None:
                    raise ConnectionError('no paired machine A found')
                self.sock=sock; lock=threading.Lock()
                send(sock,lock,{'type':'hello','token':self.args.token,'name':self.args.name})
                if receive(sock).get('type') != 'accepted': raise ValueError('pairing rejected')
                sock.settimeout(10); self.events.put('Connected to A' + (' (simulation)' if self.args.simulate else ''))
                done=threading.Event()
                seen = set()
                def frames():
                    try:
                        while self.running and not done.is_set():
                            if self.args.source == 'network':
                                image=ImageGrab.grab(); image.thumbnail((960,540))
                                buf=io.BytesIO(); image.save(buf,format='JPEG',quality=65)
                                send(sock,lock,{'type':'frame','jpeg':base64.b64encode(buf.getvalue()).decode('ascii')})
                            else: send(sock,lock,{'type':'status','text':'Connected; HDMI video selected'})
                            if done.wait(0.2): break
                    except Exception: done.set(); sock.close()
                threading.Thread(target=frames,daemon=True).start()
                try:
                    while self.running and not done.is_set():
                        msg=receive(sock)
                        if msg.get('type')=='input':
                            message_id = str(msg.get('id',''))
                            if not message_id or message_id in seen: continue
                            seen.add(message_id)
                            if len(seen) > 4096: seen.clear()
                            self.execute(msg)
                finally: done.set(); sock.close(); self.sock=None; self.control.clear(); self.release()
            except Exception as exc: self.events.put(f'Disconnected: {exc}; retrying')
            for _ in range(20):
                if not self.running: break
                time.sleep(0.1)
    def close(self):
        self.running=False; self.control.clear(); self.release()
        if self.sock:
            try: self.sock.shutdown(socket.SHUT_RDWR)
            except OSError: pass
        self.root.destroy()


def main():
    if not COMPANION_ENABLED:
        print('Machine A/B companion is temporarily disabled.')
        return
    parser=argparse.ArgumentParser(description='TwistedGravity two-machine companion')
    parser.add_argument('--role', choices=('center','agent'), required=True)
    parser.add_argument('--bind', default='0.0.0.0'); parser.add_argument('--host', default='', help='optional fixed host; default discovers A on the local network')
    parser.add_argument('--port', type=int, default=PORT)
    parser.add_argument('--token', required=True, help='shared pairing token')
    parser.add_argument('--cert', default='companion-cert.pem'); parser.add_argument('--key', default='companion-key.pem')
    parser.add_argument('--fingerprint', default='', help='center certificate SHA-256 fingerprint')
    parser.add_argument('--name', default=socket.gethostname())
    parser.add_argument('--source', choices=('network','hdmi'), default='network')
    parser.add_argument('--simulate', action='store_true', help='disable real input on this agent')
    args=parser.parse_args()
    if len(args.token) < 16: parser.error('pairing token must contain at least 16 characters')
    if args.role == 'agent' and len(args.fingerprint.replace(':','')) != 64:
        parser.error('agent requires center SHA-256 certificate fingerprint')
    root=tk.Tk()
    (Center if args.role=='center' else Agent)(root,args)
    root.mainloop()


if __name__ == '__main__': main()
