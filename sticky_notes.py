import tkinter as tk
import json
import os
import threading
import base64
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from PIL import Image, ImageDraw
import pystray
from pystray import MenuItem as item

# --- 設定・パス関連 ---
BASE_DIR = "notes"
CONFIG_FILE = "config.json"
PASSWORD_FILE = r"C:\pass_sticky.txt"
os.makedirs(BASE_DIR, exist_ok=True)


class CryptoManager:
    SALT = b"sticky_notes_v1_salt"

    def __init__(self, password: str):
        self.key = self._derive_key(password)
        self.fernet = Fernet(self.key)

    def _derive_key(self, password: str) -> bytes:
        kdf = PBKDF2HMAC(
            algorithm=hashes.SHA256(),
            length=32,
            salt=self.SALT,
            iterations=600000,
        )
        return base64.urlsafe_b64encode(kdf.derive(password.encode("utf-8")))

    def encrypt(self, plaintext: str) -> bytes:
        return self.fernet.encrypt(plaintext.encode("utf-8"))

    def decrypt(self, token: bytes) -> str:
        return self.fernet.decrypt(token).decode("utf-8")


def load_password() -> str:
    if not os.path.exists(PASSWORD_FILE):
        raise FileNotFoundError(f"パスワードファイルが見つかりません: {PASSWORD_FILE}")
    with open(PASSWORD_FILE, "r", encoding="utf-8") as f:
        return f.read().strip()


def migrate_plaintext_notes(crypto: CryptoManager):
    """既存の平文 .txt を暗号化 .enc に移行"""
    for filename in os.listdir(BASE_DIR):
        if filename.endswith(".txt"):
            txt_path = os.path.join(BASE_DIR, filename)
            enc_path = os.path.join(BASE_DIR, filename.replace(".txt", ".enc"))
            if not os.path.exists(enc_path):
                with open(txt_path, "r", encoding="utf-8") as f:
                    plaintext = f.read()
                with open(enc_path, "wb") as f:
                    f.write(crypto.encrypt(plaintext))
            os.remove(txt_path)

class StickyNote(tk.Toplevel):
    def __init__(self, master, note_id, config, font_settings, always_on_top, save_callback, crypto):
        super().__init__(master)
        self.note_id = str(note_id)
        self.save_callback = save_callback
        self.crypto = crypto
        self.file_path = os.path.join(BASE_DIR, f"{self.note_id}.enc")
        
        # ウィンドウの基本設定
        self.overrideredirect(True)
        self.attributes("-toolwindow", True)
        self.set_always_on_top(always_on_top)
        self.geometry(f"{config['w']}x{config['h']}+{config['x']}+{config['y']}")
        
        # メインフレーム
        self.main_frame = tk.Frame(self, bg="#e6e6ad", bd=1)
        self.main_frame.pack(expand=True, fill="both")

        # フォント設定
        font_tuple = (font_settings["family"], font_settings["size"], font_settings["weight"])

        # テキストエリア
        self.text_area = tk.Text(
            self.main_frame, bg="#ffffd2", font=font_tuple,
            undo=True, bd=0, padx=10, pady=10
        )
        self.text_area.pack(expand=True, fill="both", padx=1, pady=1)
        
        # 右下のリサイズグリップ
        self.grip = tk.Label(self.text_area, bg="#e6e6ad", cursor="size_nw_se")
        self.grip.place(relx=1.0, rely=1.0, anchor="se", width=10, height=10)

        if os.path.exists(self.file_path):
            with open(self.file_path, "rb") as f:
                self.text_area.insert(tk.END, self.crypto.decrypt(f.read()))

        self.text_area.bind("<KeyRelease>", lambda e: self.save_text())
        self.text_area.bind("<Button-1>", self.start_move)
        self.text_area.bind("<B1-Motion>", self.do_move)
        self.text_area.bind("<MouseWheel>", self.on_mousewheel)
        self.text_area.bind("<Button-3>", self.show_context_menu)
        
        self.grip.bind("<Button-1>", self.start_resize)
        self.grip.bind("<B1-Motion>", self.do_resize)

    def set_always_on_top(self, enable):
        self.attributes("-topmost", enable)

    def start_move(self, event):
        self.x = event.x
        self.y = event.y

    def do_move(self, event):
        deltax = event.x - self.x
        deltay = event.y - self.y
        self.geometry(f"+{self.winfo_x() + deltax}+{self.winfo_y() + deltay}")
        self.save_geometry()

    def start_resize(self, event):
        self.start_x = event.x_root
        self.start_y = event.y_root
        self.start_w = self.winfo_width()
        self.start_h = self.winfo_height()

    def do_resize(self, event):
        new_w = max(100, self.start_w + (event.x_root - self.start_x))
        new_h = max(100, self.start_h + (event.y_root - self.start_y))
        self.geometry(f"{new_w}x{new_h}")
        self.save_geometry()

    def show_context_menu(self, event):
        menu = tk.Menu(self, tearoff=0)
        menu.add_command(label="この付箋を消す (非表示)", command=self.hide_note)
        menu.post(event.x_root, event.y_root)

    def hide_note(self):
        self.save_callback(self.note_id, self.winfo_x(), self.winfo_y(), self.winfo_width(), self.winfo_height(), visible=False)
        self.destroy()

    def on_mousewheel(self, event):
        self.text_area.yview_scroll(int(-1 * (event.delta / 120)), "units")

    def save_text(self):
        with open(self.file_path, "wb") as f:
            f.write(self.crypto.encrypt(self.text_area.get("1.0", tk.END).strip()))

    def save_geometry(self):
        self.save_callback(self.note_id, self.winfo_x(), self.winfo_y(), self.winfo_width(), self.winfo_height())

class StickyApp:
    def __init__(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.notes = {}

        # 暗号化の初期化
        password = load_password()
        self.crypto = CryptoManager(password)
        migrate_plaintext_notes(self.crypto)
        
        # データの読み込み
        full_data = self.load_config()
        self.config_data = full_data.get("notes", {})
        
        # 共通設定（フォントと最前面）
        common = full_data.get("common_config", {})
        self.font_settings = common.get("font", {"family": "MS Gothic", "size": 9, "weight": "normal"})
        self.always_on_top = common.get("always_on_top", False)
        
        for note_id, conf in self.config_data.items():
            if conf.get("visible", True):
                self.create_note_window(note_id, conf)

        self.tray_thread = threading.Thread(target=self.setup_tray, daemon=True)
        self.tray_thread.start()

    def load_config(self):
        if os.path.exists(CONFIG_FILE):
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                try: return json.load(f)
                except: return {}
        return {}

    def save_config(self):
        data = {
            "common_config": {
                "font": self.font_settings,
                "always_on_top": self.always_on_top
            },
            "notes": self.config_data
        }
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)

    def toggle_always_on_top(self):
        self.always_on_top = not self.always_on_top
        for note in self.notes.values():
            if note.winfo_exists():
                note.set_always_on_top(self.always_on_top)
        self.save_config()

    def update_note_geometry(self, note_id, x, y, w, h, visible=True):
        if note_id in self.config_data:
            self.config_data[note_id].update({"x": x, "y": y, "w": w, "h": h, "visible": visible})
            self.save_config()

    def create_note_window(self, note_id, conf):
        note = StickyNote(self.root, note_id, conf, self.font_settings, self.always_on_top, self.update_note_geometry, self.crypto)
        self.notes[note_id] = note

    def add_new_note(self):
        existing_ids = [int(i) for i in self.config_data.keys()]
        new_id = str(max(existing_ids + [-1]) + 1)
        conf = {"x": 100, "y": 100, "w": 250, "h": 250, "visible": True}
        self.config_data[new_id] = conf
        self.save_config()
        self.create_note_window(new_id, conf)

    def bring_all_to_front(self):
        for note in self.notes.values():
            if note.winfo_exists():
                note.deiconify()
                # 一時的に最前面にしてから、設定値に戻すことで「浮上」させる
                note.attributes("-topmost", True)
                note.lift()
                if not self.always_on_top:
                    # 0.1秒後に最前面解除（通常のウィンドウ順序に戻る）
                    self.root.after(100, lambda n=note: n.attributes("-topmost", False))

    def setup_tray(self):
        img = Image.new('RGB', (64, 64), (255, 255, 150))
        d = ImageDraw.Draw(img)
        d.rectangle([10, 10, 54, 54], outline=(0, 0, 0), width=2)
        
        def get_on_top_label(item):
            return "✓ 常に最前面" if self.always_on_top else "  常に最前面"

        menu = (
            item('全ての付箋を前面へ', self.bring_all_to_front, default=True),
            item(get_on_top_label, self.toggle_always_on_top),
            item('新規付箋を追加', self.add_new_note),
            item('終了', self.exit_app)
        )
        self.icon = pystray.Icon("sticky_app", img, "Simple Sticky", menu)
        self.icon.run()

    def exit_app(self):
        self.icon.stop()
        self.root.after(0, self.root.destroy)

    def run(self):
        self.root.mainloop()

if __name__ == "__main__":
    app = StickyApp()
    app.run()