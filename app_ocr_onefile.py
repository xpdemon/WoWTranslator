
import os, sys, time, json, threading, queue, tkinter as tk
from tkinter import ttk, messagebox
import pyperclip

# Optional imports
try:
    import keyboard
except Exception:
    keyboard = None

import mss
from PIL import Image, ImageOps, ImageFilter
import pytesseract
import requests

# ===================== Bootstrap (APPDATA config + first-run + tesseract deploy) =====================

def _appdata_dir():
    import platform
    if platform.system().lower().startswith("win"):
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    else:
        base = os.path.join(os.path.expanduser("~"), ".config")
    path = os.path.join(base, "WoWTranslator")
    try:
        os.makedirs(path, exist_ok=True)
    except Exception:
        pass
    return path

def _resource_path(relpath):
    base = getattr(sys, "_MEIPASS", os.path.abspath(os.path.dirname(__file__)))
    return os.path.join(base, relpath)

def _ensure_tesseract_installed():
    # Copy bundled tesseract_portable to %APPDATA% if missing. Return exe path (or '').
    dest_root = os.path.join(_appdata_dir(), "_internal", "tesseract")
    dest_exe = os.path.join(dest_root, "tesseract.exe")
    if os.path.exists(dest_exe):
        return dest_exe
    src_folder = _resource_path("tesseract_portable")
    if not os.path.isdir(src_folder):
        return ""  # not bundled
    try:
        os.makedirs(dest_root, exist_ok=True)
        for root, dirs, files in os.walk(src_folder):
            rel = os.path.relpath(root, src_folder)
            target_dir = os.path.join(dest_root, rel) if rel != "." else dest_root
            os.makedirs(target_dir, exist_ok=True)
            for fn in files:
                from shutil import copy2
                copy2(os.path.join(root, fn), os.path.join(target_dir, fn))
    except Exception:
        pass
    return dest_exe if os.path.exists(dest_exe) else ""

CONFIG_PATH = os.path.join(_appdata_dir(), "config_ocr.json")

DEFAULTS = {
    "engine": "libretranslate",            # libretranslate | ollama
    "libretranslate_url": "http://localhost:5000/translate",
    "ollama_url": "http://localhost:11434",
    "ollama_model": "qwen2.5:7b",
    "ollama_use_chat": True,
    "ollama_temperature": 0.0,
    "force_source_lang_in": "en",          # "en" -> source anglais; "" ou "auto" -> auto
    "poll_ms": 500,
    "roi": {"left": 100, "top": 100, "width": 500, "height": 250},
    "tesseract_cmd": "",
    "tesseract_config": "--oem 3 --psm 6",
    "always_on_top": True,
    "click_through": False,
    "send_to_addon": False,
    "max_chat_chunk": 220,
    "enter_before_send": True,
    "min_seconds_between_pushes": 0.50,
    "pre_paste_ms": 150,
    "post_paste_ms": 140,
    "between_lines_ms": 160,
    "paste_method": "ctrlv",               # ctrlv | shiftinsert | type
    "send_method": "keyboard",             # keyboard | sendinput
    "wow_window_title_contains": "Warcraft",
    "wow_window_class": "GxWindowClass",
    "debug": True,
    "ui_manual_src": "fr",
    "ui_manual_dst": "en",
    "manual_auto_send": False
}

def _first_run_setup_if_needed():
    if os.path.exists(CONFIG_PATH):
        return
    # Ask only LT URL at first run (engine can be changed later via UI)
    import tkinter as _tk
    from tkinter import simpledialog as _sd, messagebox as _mb
    root = _tk.Tk(); root.withdraw()
    url = _sd.askstring("WoW Translator OCR",
                        "URL LibreTranslate (ex: http://192.168.1.50:5000/translate):",
                        initialvalue=DEFAULTS["libretranslate_url"])
    if not url:
        _mb.showerror("WoW Translator OCR", "Installation annulée (URL manquante).")
        sys.exit(1)
    tess = _ensure_tesseract_installed()
    cfg = DEFAULTS.copy()
    cfg["libretranslate_url"] = url
    if tess:
        cfg["tesseract_cmd"] = tess
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
    except Exception as e:
        _mb.showerror("WoW Translator OCR", f"Impossible d'écrire la config:\n{e}")
        sys.exit(1)

_first_run_setup_if_needed()

def load_config():
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg = json.load(f)
    except Exception:
        cfg = {}
    # merge defaults
    for k,v in DEFAULTS.items():
        if k not in cfg:
            cfg[k] = v
    return cfg

def save_config(cfg):
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
    except Exception:
        pass

CFG = load_config()

# Hook tesseract path
if CFG.get("tesseract_cmd"):
    try:
        pytesseract.pytesseract.tesseract_cmd = CFG["tesseract_cmd"]
    except Exception:
        pass

# ===================== Windows SendInput (safe ULONG_PTR) =====================
IS_WIN = os.name == "nt"
if IS_WIN:
    import ctypes
    from ctypes import wintypes as _w
    user32 = ctypes.windll.user32
    shell32 = ctypes.windll.shell32
    SW_RESTORE = 9

    try:
        ULONG_PTR = _w.ULONG_PTR
    except AttributeError:
        ULONG_PTR = ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", _w.WORD),
                    ("wScan", _w.WORD),
                    ("dwFlags", _w.DWORD),
                    ("time", _w.DWORD),
                    ("dwExtraInfo", ULONG_PTR)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", _w.DWORD),
                    ("ki", KEYBDINPUT)]

    SendInput = user32.SendInput
    MAPVK_VK_TO_VSC = 0
    def _press_vk(vk):
        scan = user32.MapVirtualKeyW(vk, MAPVK_VK_TO_VSC)
        ii = INPUT(type=1, ki=KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=0, time=0, dwExtraInfo=0))
        SendInput(1, ctypes.byref(ii), ctypes.sizeof(ii))
    def _release_vk(vk):
        scan = user32.MapVirtualKeyW(vk, MAPVK_VK_TO_VSC)
        ii = INPUT(type=1, ki=KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=2, time=0, dwExtraInfo=0))
        SendInput(1, ctypes.byref(ii), ctypes.sizeof(ii))
    def send_enter_si():
        VK_RETURN = 0x0D
        _press_vk(VK_RETURN); _release_vk(VK_RETURN)
    def send_ctrl_v_si():
        VK_CONTROL = 0x11; VK_V = 0x56
        _press_vk(VK_CONTROL); _press_vk(VK_V)
        _release_vk(VK_V); _release_vk(VK_CONTROL)
    def send_shift_insert_si():
        VK_SHIFT = 0x10; VK_INSERT = 0x2D
        _press_vk(VK_SHIFT); _press_vk(VK_INSERT)
        _release_vk(VK_INSERT); _release_vk(VK_SHIFT)

    # Window helpers
    def enum_windows():
        wins = []
        EnumWindows = user32.EnumWindows
        EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def foreach(hwnd, lParam):
            if user32.IsWindowVisible(hwnd):
                length = user32.GetWindowTextLengthW(hwnd)
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                title = buf.value
                cbuf = ctypes.create_unicode_buffer(256)
                user32.GetClassNameW(hwnd, cbuf, 256)
                cls = cbuf.value
                if title or cls:
                    wins.append((hwnd, title, cls))
            return True
        EnumWindows(EnumWindowsProc(foreach), 0)
        return wins

    def find_wow_window():
        title_sub = (CFG.get("wow_window_title_contains") or "").lower()
        want_class = CFG.get("wow_window_class") or ""
        for hwnd, title, cls in enum_windows():
            if title_sub and title_sub not in title.lower():
                continue
            if want_class and cls != want_class:
                continue
            return hwnd, title, cls
        return None

    def bring_wow_to_front():
        found = find_wow_window()
        if not found: return False
        hwnd, title, cls = found
        user32.ShowWindow(hwnd, SW_RESTORE)
        user32.SetForegroundWindow(hwnd)
        return True
else:
    def bring_wow_to_front(): return False
    def send_enter_si(): pass
    def send_ctrl_v_si(): pass
    def send_shift_insert_si(): pass

def is_admin():
    if not IS_WIN: return False
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False

# ===================== Translation engines =====================

def translate_text(text, target_lang, source_lang="auto"):
    engine = (CFG.get("engine") or "libretranslate").lower()
    if engine == "ollama":
        try:
            return _translate_via_ollama(text, target_lang, source_lang)
        except Exception as e:
            # fallback to LT
            try:
                return _translate_via_libretranslate(text, target_lang, source_lang)
            except Exception:
                return f"[ERR ollama] {e}\n{text}"
    else:
        return _translate_via_libretranslate(text, target_lang, source_lang)

def _translate_via_libretranslate(text, target_lang, source_lang="auto"):
    url = (CFG.get("libretranslate_url") or "http://localhost:5000/translate").strip()
    r = requests.post(url, json={"q": text, "source": source_lang, "target": target_lang, "format": "text"}, timeout=30)
    r.raise_for_status()
    data = r.json()
    return data.get("translatedText", text)

import requests as _req
def _translate_via_ollama(_text, target_lang, source_lang="auto"):
    import re as __re
    model = (CFG.get("ollama_model") or "qwen2.5:7b")
    base = (CFG.get("ollama_url") or "http://localhost:11434").rstrip("/")
    use_chat = bool(CFG.get("ollama_use_chat", True))
    try:
        temperature = float(CFG.get("ollama_temperature", 0.0))
    except Exception:
        temperature = 0.0

    sys_prompt = CFG.get("ollama_system_prompt") or (
        f"You are a professional translator. Translate ALL user-provided text into {target_lang.upper()}."
        " Return ONLY the translation in the target language, with no quotes, no explanations, no prefixes."
        " Keep names/game terms intact. If the source is already in the target language, return it unchanged."
    )

    if (source_lang or "").lower() in ("en","english"):
        user_text = f"Source language: English.\nTranslate into {target_lang.upper()}:\n\n{_text}"
    else:
        user_text = f"Translate into {target_lang.upper()}:\n\n{_text}"

    if use_chat:
        url = f"{base}/api/chat"
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": user_text}
            ],
            "options": {"temperature": temperature},
            "stream": False
        }
        r = _req.post(url, json=payload, timeout=60)
        r.raise_for_status()
        data = r.json()
        out = (data.get("message") or {}).get("content", "")
    else:
        url = f"{base}/api/generate"
        prompt = sys_prompt + "\n\n" + user_text + "\n"
        payload = {"model": model, "prompt": prompt, "stream": False, "options": {"temperature": temperature}}
        r = _req.post(url, json=payload, timeout=60)
        r.raise_for_status()
        data = r.json()
        out = data.get("response", "")

    out = (out or "").strip()

    def _looks_english(s: str) -> bool:
        words = __re.findall(r"[A-Za-z]{3,}", s)
        if not words: return False
        return (len(words) >= 4 and sum(1 for w in words if __re.match(r"^[A-Za-z]+$", w)) / max(1,len(words)) > 0.7)

    needs_retry = (not out) or (out.strip() == _text.strip()) or (_looks_english(out) and target_lang.lower().startswith("fr"))
    if needs_retry:
        try:
            if use_chat:
                payload["messages"] = [
                    {"role": "system", "content": "Tu es un traducteur FR vers EN spécialisé jeux vidéo/MMO."
                                                  "Règles :"
                                                  " - Préserve les noms propres, tags et codes : [Item], {Ability}, <Quest>, noms de boss, /commandes."
                                                  " - Conserve le formatage, les couleurs, les balises, les emotes, les liens."
                                                  " - Traduction idiomatique orientée jeu (éviter le mot-à-mot)."
                                                  "- Glossaire (prioritaire) :- Glossaire (prioritaire) :"
                                                  "aggro = aggro ; wipe = wipe ; proc = proc ; AoE = AoE ; DoT = DoT ; HoT = HoT ;"
                                                  "crowd control = contrôle ; cooldown = temps de recharge ; raid = raid ; trash = trash ;"
                                                  "loot = butin ; pull = pull ; kiting = kiting ; socket = châsse ; stat stick = bâton à stats."
                                                  "- Si un terme est inconnu, garde l’original entre « … » et propose 1 alternative en parenthèses."
                                                  "- Réponds uniquement par la traduction, sans ajout."
                                                  "- Réponds uniquement en " + target_lang.upper() + "."},
                    {"role": "user", "content": "TRADUIS UNIQUEMENT EN " + target_lang.upper() + " (aucun mot dans une autre langue).\nTexte:\n" + _text}
                ]
            else:
                payload["prompt"] = "Réponds uniquement en " + target_lang.upper() + ". Ne renvoie que la traduction.\nTexte:\n" + _text
            r = _req.post(url, json=payload, timeout=60)
            r.raise_for_status()
            data = r.json()
            out2 = ( (data.get("message") or {}).get("content", "") if use_chat else data.get("response","") ).strip()
            if out2:
                out = out2
        except Exception:
            pass

    return out or _text

# ===================== OCR worker =====================
class OCRWorker(threading.Thread):
    def __init__(self, roi_getter, out_queue, status_cb, poll_ms=500):
        super().__init__(daemon=True)
        self.roi_getter = roi_getter
        self.out_queue = out_queue
        self.status_cb = status_cb
        self.poll_ms = poll_ms
        self.stop_flag = threading.Event()
        self.last_text = ""

    def run(self):
        with mss.mss() as sct:
            while not self.stop_flag.is_set():
                roi = self.roi_getter()
                mon = {"left": roi["left"], "top": roi["top"], "width": roi["width"], "height": roi["height"]}
                try:
                    img = sct.grab(mon)
                    im = Image.frombytes("RGB", img.size, img.rgb)
                    gray = ImageOps.grayscale(im)
                    gray = ImageOps.autocontrast(gray, cutoff=2)
                    gray = gray.filter(ImageFilter.MedianFilter(size=3))
                    cfg = CFG.get("tesseract_config", "--oem 3 --psm 6")
                    text = pytesseract.image_to_string(gray, lang="eng", config=cfg).strip()
                    if text and text != self.last_text:
                        self.last_text = text
                        self.out_queue.put(text)
                        self.status_cb("📑 OCR ok")
                    else:
                        self.status_cb("⏳ OCR en veille")
                except Exception as e:
                    self.status_cb(f"⚠️ OCR: {e}")
                time.sleep(max(0.05, self.poll_ms/1000.0))

    def stop(self):
        self.stop_flag.set()

# ===================== Sender (/th into WoW) =====================
class Sender(threading.Thread):
    def __init__(self, status_cb):
        super().__init__(daemon=True)
        self.q = queue.Queue()
        self.stop_flag = threading.Event()
        self.last_push_time = 0.0
        self.status_cb = status_cb

    def run(self):
        while not self.stop_flag.is_set():
            try:
                text = self.q.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                self._send_to_chat(text)
            except Exception as e:
                self.status_cb(f"⚠️ Envoi: {e}")

    def stop(self):
        self.stop_flag.set()

    def enqueue(self, text):
        if not text: return
        self.q.put(text)

    def _chunks(self, s, limit):
        for para in s.splitlines():
            para = para.strip()
            if not para:
                continue
            while len(para) > limit:
                yield para[:limit]
                para = para[limit:]
            if para:
                yield para

    def _paste_clipboard(self):
        method = (CFG.get("paste_method","ctrlv") or "ctrlv").lower()
        if CFG.get("send_method","keyboard") == "sendinput" and IS_WIN:
            if method == "ctrlv":
                send_ctrl_v_si()
            elif method == "shiftinsert":
                send_shift_insert_si()
            else:
                if keyboard:
                    txt = pyperclip.paste()
                    keyboard.write(txt, delay=0.003)
        else:
            if not keyboard:
                raise RuntimeError("keyboard module indisponible")
            if method == "ctrlv":
                keyboard.send("ctrl+v")
            elif method == "shiftinsert":
                keyboard.send("shift+insert")
            else:
                txt = pyperclip.paste()
                keyboard.write(txt, delay=0.003)

    def _send_enter(self):
        if CFG.get("send_method","keyboard") == "sendinput" and IS_WIN:
            send_enter_si()
        else:
            if not keyboard:
                raise RuntimeError("keyboard module indisponible")
            keyboard.send("enter")

    def _send_to_chat(self, text):
        bring_wow_to_front()
        now = time.time()
        delay = float(CFG.get("min_seconds_between_pushes", 0.5))
        if now - self.last_push_time < delay:
            time.sleep(delay - (now - self.last_push_time))
        self.last_push_time = time.time()

        limit = int(CFG.get("max_chat_chunk", 220))
        pre = float(CFG.get("pre_paste_ms", 150))/1000.0
        post = float(CFG.get("post_paste_ms", 140))/1000.0
        gap = float(CFG.get("between_lines_ms", 160))/1000.0

        for chunk in self._chunks(text, limit):
            cmd = "/th " + chunk
            pyperclip.copy(cmd)
            if CFG.get("enter_before_send", True):
                self._send_enter()
            time.sleep(pre)
            self._paste_clipboard()
            time.sleep(post)
            self._send_enter()
            time.sleep(gap)

# ===================== UI App =====================
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("WoW Translator OCR – OneFile (LT/Ollama)")
        self.geometry("1020x720+40+40")
        self.configure(bg="black")
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)

        if IS_WIN and not is_admin():
            self.after(400, lambda: self._status("⚠️ Lance l'app en administrateur si WoW est en admin."))

        # Main text
        self.txt = tk.Text(self, wrap="word", bg="black", fg="white", insertbackground="white")
        self.txt.grid(row=0, column=0, sticky="nsew")
        self.txt.configure(state="disabled")

        # Controls panel
        panel = ttk.Frame(self); panel.grid(row=1, column=0, sticky="ew", padx=6, pady=4)
        panel.columnconfigure(40, weight=1)

        ttk.Label(panel, text="ROI (left, top, width, height):").grid(row=0, column=0, sticky="w")
        self.left = tk.IntVar(value=int(CFG["roi"]["left"]))
        self.top = tk.IntVar(value=int(CFG["roi"]["top"]))
        self.width = tk.IntVar(value=int(CFG["roi"]["width"]))
        self.height = tk.IntVar(value=int(CFG["roi"]["height"]))
        ttk.Entry(panel, width=6, textvariable=self.left).grid(row=0, column=1)
        ttk.Entry(panel, width=6, textvariable=self.top).grid(row=0, column=2)
        ttk.Entry(panel, width=6, textvariable=self.width).grid(row=0, column=3)
        ttk.Entry(panel, width=6, textvariable=self.height).grid(row=0, column=4)
        ttk.Button(panel, text="Définir via capture", command=self.define_roi).grid(row=0, column=5, padx=5)
        ttk.Button(panel, text="Sauver ROI", command=self.save_roi).grid(row=0, column=6)

        ttk.Label(panel, text="Tesseract cfg:").grid(row=0, column=7, sticky="e", padx=(10,2))
        self.tess_cfg = tk.StringVar(value=CFG.get("tesseract_config","--oem 3 --psm 6"))
        ttk.Entry(panel, width=24, textvariable=self.tess_cfg).grid(row=0, column=8)
        ttk.Button(panel, text="Sauver", command=self.save_tess_cfg).grid(row=0, column=9, padx=4)

        self.topmost_var = tk.BooleanVar(value=CFG.get("always_on_top", True))
        ttk.Checkbutton(panel, text="Toujours au-dessus", variable=self.topmost_var, command=self.on_toggle_topmost).grid(row=0, column=10, padx=(10,0))

        ttk.Label(panel, text="Send:").grid(row=0, column=11, padx=(12,2))
        self.send_method = tk.StringVar(value=CFG.get("send_method","keyboard"))
        ttk.Combobox(panel, textvariable=self.send_method, values=["keyboard","sendinput"], width=10, state="readonly").grid(row=0, column=12)
        ttk.Button(panel, text="OK", command=self.save_send_method).grid(row=0, column=13, padx=2)

        ttk.Label(panel, text="Paste:").grid(row=0, column=14, padx=(12,2))
        self.paste_method = tk.StringVar(value=CFG.get("paste_method","ctrlv"))
        ttk.Combobox(panel, textvariable=self.paste_method, values=["ctrlv","shiftinsert","type"], width=12, state="readonly").grid(row=0, column=15)
        ttk.Button(panel, text="OK", command=self.save_paste_method).grid(row=0, column=16, padx=2)

        ttk.Label(panel, text="Delays(ms) pre/paste/lines):").grid(row=0, column=17, padx=(12,2))
        self.pre_ms = tk.IntVar(value=int(CFG.get("pre_paste_ms",150)))
        self.post_ms = tk.IntVar(value=int(CFG.get("post_paste_ms",140)))
        self.lines_ms = tk.IntVar(value=int(CFG.get("between_lines_ms",160)))
        ttk.Entry(panel, width=5, textvariable=self.pre_ms).grid(row=0, column=18)
        ttk.Entry(panel, width=5, textvariable=self.post_ms).grid(row=0, column=19)
        ttk.Entry(panel, width=5, textvariable=self.lines_ms).grid(row=0, column=20)
        ttk.Button(panel, text="Sauver", command=self.save_delays).grid(row=0, column=21, padx=2)

        self.auto_send_var = tk.BooleanVar(value=CFG.get("send_to_addon", False))
        ttk.Checkbutton(panel, text="Envoyer auto ➜ /th", variable=self.auto_send_var, command=self.on_toggle_auto_send).grid(row=0, column=22, padx=(10,0))
        ttk.Button(panel, text="Pousser la dernière", command=lambda: self.push_to_addon(self.last_translated)).grid(row=0, column=23, padx=4)
        ttk.Button(panel, text="Test ➜ /th", command=self.test_push).grid(row=0, column=24, padx=4)
        ttk.Button(panel, text="Amener WoW devant", command=self._bring).grid(row=0, column=25, padx=4)
        ttk.Button(panel, text="Lister fenêtres WoW", command=self.list_wow_windows).grid(row=0, column=26, padx=8)

        # Engine hot-switch bar
        eng = ttk.Frame(self); eng.grid(row=2, column=0, sticky="ew", padx=6, pady=(0,6))
        eng.columnconfigure(20, weight=1)
        ttk.Label(eng, text="Moteur:").grid(row=0, column=0, sticky="w")
        self.engine_var = tk.StringVar(value=(CFG.get("engine") or "libretranslate"))
        ttk.Combobox(eng, textvariable=self.engine_var, values=["libretranslate","ollama"],
                     width=16, state="readonly").grid(row=0, column=1, padx=(4,8))
        ttk.Button(eng, text="Appliquer", command=self._save_engine).grid(row=0, column=2, padx=(0,8))
        ttk.Label(eng, text="LT URL:").grid(row=0, column=3, sticky="e")
        self.lt_url_var = tk.StringVar(value=(CFG.get("libretranslate_url") or "http://localhost:5000/translate"))
        ttk.Entry(eng, width=36, textvariable=self.lt_url_var).grid(row=0, column=4, padx=(4,8))
        ttk.Label(eng, text="Ollama URL:").grid(row=0, column=5, sticky="e")
        self.ollama_url_var = tk.StringVar(value=(CFG.get("ollama_url") or "http://localhost:11434"))
        ttk.Entry(eng, width=26, textvariable=self.ollama_url_var).grid(row=0, column=6, padx=(4,8))
        ttk.Label(eng, text="Model:").grid(row=0, column=7, sticky="e")
        self.ollama_model_var = tk.StringVar(value=(CFG.get("ollama_model") or "qwen2.5:7b"))
        ttk.Entry(eng, width=16, textvariable=self.ollama_model_var).grid(row=0, column=8, padx=(4,8))
        ttk.Button(eng, text="Sauver URLs", command=self._save_engine_settings).grid(row=0, column=9, padx=(0,8))
        ttk.Button(eng, text="Tester", command=self._test_engine).grid(row=0, column=10)

        # Manual input panel (FR ↔ EN)
        manual = ttk.Frame(self); manual.grid(row=3, column=0, sticky="ew", padx=6, pady=(0,8))
        manual.columnconfigure(5, weight=1)
        ttk.Label(manual, text="Saisie manuelle:").grid(row=0, column=0, sticky="w", padx=(0,8))

        self.manual_src = tk.StringVar(value=(CFG.get("ui_manual_src") or "fr"))
        self.manual_dst = tk.StringVar(value=(CFG.get("ui_manual_dst") or "en"))
        ttk.Label(manual, text="De:").grid(row=0, column=1, sticky="e")
        ttk.Combobox(manual, textvariable=self.manual_src, values=["auto","en","fr"], width=6, state="readonly").grid(row=0, column=2, padx=(4,10))
        ttk.Label(manual, text="Vers:").grid(row=0, column=3, sticky="e")
        ttk.Combobox(manual, textvariable=self.manual_dst, values=["en","fr"], width=6, state="readonly").grid(row=0, column=4, padx=(4,10))

        self.manual_auto_send = tk.BooleanVar(value=bool(CFG.get("manual_auto_send", False)))
        ttk.Checkbutton(manual, text="Envoyer ➜ /th", variable=self.manual_auto_send).grid(row=0, column=5, sticky="w", padx=(4,10))

        self.manual_in = tk.Text(manual, height=3, wrap="word")
        self.manual_in.grid(row=1, column=0, columnspan=6, sticky="ew", pady=(4,2))
        self.manual_out = tk.Text(manual, height=3, wrap="word", state="disabled", foreground="#C0FFC0")
        self.manual_out.grid(row=2, column=0, columnspan=6, sticky="ew")

        btns = ttk.Frame(manual); btns.grid(row=3, column=0, columnspan=6, sticky="e", pady=(4,0))
        ttk.Button(btns, text="Traduire", command=self.manual_translate).grid(row=0, column=0, padx=4)
        ttk.Button(btns, text="Copier", command=lambda: pyperclip.copy(self.manual_out_get())).grid(row=0, column=1, padx=4)
        ttk.Button(btns, text="Pousser ➜ /th", command=lambda: self.push_to_addon(self.manual_out_get())).grid(row=0, column=2, padx=4)
        ttk.Button(btns, text="Vider", command=self.manual_clear).grid(row=0, column=3, padx=4)

        self.status_var = tk.StringVar(value="⏳ Prêt")
        ttk.Label(panel, textvariable=self.status_var).grid(row=0, column=40, sticky="e")

        # Start workers
        self.sender = Sender(self._status); self.sender.start()
        self.q = queue.Queue()
        self.worker = OCRWorker(self.get_roi, self.q, self._status, CFG["poll_ms"]); self.worker.start()

        self._set_topmost(CFG.get("always_on_top", True))

        self.last_translated = ""
        self.after(100, self.pump)

    # ---------- UI callbacks ----------
    def _status(self, txt):
        if CFG.get("debug", True):
            try: print(txt)
            except Exception: pass
        self.status_var.set(txt)

    def _set_topmost(self, value: bool):
        try:
            self.attributes("-topmost", bool(value))
            if value: self.lift()
        except Exception:
            pass

    def _bring(self):
        ok = bring_wow_to_front()
        self._status("🎯 Focus WoW: " + ("OK" if ok else "échec"))

    def _save_engine(self):
        CFG["engine"] = (self.engine_var.get() or "libretranslate").lower()
        save_config(CFG)
        self._status(f"✅ Moteur actif: {CFG['engine']}")

    def _save_engine_settings(self):
        lt = self.lt_url_var.get().strip()
        ou = self.ollama_url_var.get().strip()
        om = self.ollama_model_var.get().strip()
        if lt: CFG["libretranslate_url"] = lt
        if ou: CFG["ollama_url"] = ou
        if om: CFG["ollama_model"] = om
        save_config(CFG); self._status("💾 Paramètres moteurs sauvegardés")

    def _test_engine(self):
        try:
            out = translate_text("Hello, how are you?", "fr", "en")
            messagebox.showinfo("Test traduction", f"Résultat:\n{out[:400]}")
        except Exception as e:
            messagebox.showerror("Test traduction", f"Erreur: {e}")

    def on_toggle_topmost(self):
        val = self.topmost_var.get()
        CFG["always_on_top"] = bool(val); save_config(CFG)
        self._set_topmost(val)

    def save_send_method(self):
        CFG["send_method"] = self.send_method.get(); save_config(CFG)
        self._status(f"✅ Send: {CFG['send_method']}")

    def save_paste_method(self):
        CFG["paste_method"] = self.paste_method.get(); save_config(CFG)
        self._status(f"✅ Paste: {CFG['paste_method']}")

    def save_delays(self):
        CFG["pre_paste_ms"] = int(self.pre_ms.get())
        CFG["post_paste_ms"] = int(self.post_ms.get())
        CFG["between_lines_ms"] = int(self.lines_ms.get())
        save_config(CFG); self._status("💾 Delays sauvegardés")

    def get_roi(self):
        return {"left": self.left.get(), "top": self.top.get(), "width": self.width.get(), "height": self.height.get()}

    def save_roi(self):
        CFG["roi"] = self.get_roi(); save_config(CFG)
        self._status("💾 ROI sauvegardé")

    def define_roi(self):
        selector = tk.Toplevel(self)
        selector.attributes("-alpha", 0.3)
        selector.attributes("-topmost", True)
        selector.attributes("-fullscreen", True)
        selector.configure(bg="gray")
        canvas = tk.Canvas(selector, bg="gray", highlightthickness=0)
        canvas.pack(fill="both", expand=True)
        start = {"x":0,"y":0}; rect = {"id":None}
        def on_down(e):
            start["x"], start["y"] = e.x, e.y
            if rect["id"]:
                canvas.delete(rect["id"]); rect["id"] = None
        def on_move(e):
            if start["x"] == 0 and start["y"] == 0: return
            if rect["id"]: canvas.delete(rect["id"])
            rect["id"] = canvas.create_rectangle(start["x"], start["y"], e.x, e.y, outline="red", width=2)
        def on_up(e):
            x1, y1 = start["x"], start["y"]; x2, y2 = e.x, e.y
            if x2 < x1: x1, x2 = x2, x1
            if y2 < y1: y1, y2 = y2, y1
            self.left.set(x1); self.top.set(y1)
            self.width.set(max(10, x2-x1)); self.height.set(max(10, y2-y1))
            selector.destroy(); self._status("📐 ROI défini")
        canvas.bind("<Button-1>", on_down)
        canvas.bind("<B1-Motion>", on_move)
        canvas.bind("<ButtonRelease-1>", on_up)

    def on_toggle_auto_send(self):
        CFG["send_to_addon"] = bool(self.auto_send_var.get()); save_config(CFG)

    def push_to_addon(self, text):
        if not text: return
        self.sender.enqueue(text)
        self._status("➡️ /th envoi programmé")

    def test_push(self):
        self.push_to_addon("[TEST] from OneFile")

    def list_wow_windows(self):
        if not IS_WIN:
            messagebox.showinfo("Fenêtres WoW", "Non supporté hors Windows.")
            return
        wins = []
        for hwnd, title, cls in enum_windows():
            wins.append(f" - HWND={hex(hwnd)}  Title='{title}'  Class='{cls}'")
        messagebox.showinfo("Fenêtres visibles détectées", "\n".join(wins[:200]) or "(aucune)")

    # ---------- main pump ----------
    def pump(self):
        try:
            while True:
                raw = self.q.get_nowait()
                try:
                    src = (CFG.get("force_source_lang_in") or "auto")
                    translated = translate_text(raw, "fr", source_lang=src)
                except Exception as e:
                    translated = f"[ERR] {e}\n{raw}"
                self.last_translated = translated
                self.txt.configure(state="normal")
                self.txt.insert("end", translated + "\n")
                self.txt.see("end")
                self.txt.configure(state="disabled")
                if self.auto_send_var.get():
                    self.push_to_addon(translated)
        except queue.Empty:
            pass
        self.after(100, self.pump)

    # ----- Manual input handlers -----
    def manual_out_set(self, text):
        self.manual_out.configure(state="normal")
        self.manual_out.delete("1.0", "end")
        self.manual_out.insert("end", text)
        self.manual_out.configure(state="disabled")

    def manual_out_get(self):
        return self.manual_out.get("1.0", "end").strip()

    def manual_clear(self):
        self.manual_in.delete("1.0", "end")
        self.manual_out_set("")

    def manual_translate(self):
        src = (self.manual_src.get() or "auto").lower()
        dst = (self.manual_dst.get() or "en").lower()
        text = self.manual_in.get("1.0", "end").strip()
        if not text:
            messagebox.showinfo("Saisie manuelle", "Tape un texte à traduire.")
            return
        # Persist current selection
        CFG["ui_manual_src"] = src
        CFG["ui_manual_dst"] = dst
        CFG["manual_auto_send"] = bool(self.manual_auto_send.get())
        save_config(CFG)
        try:
            out = translate_text(text, dst, source_lang=src)
        except Exception as e:
            out = f"[ERR] {e}\n{text}"
        self.manual_out_set(out)
        if self.manual_auto_send.get():
            self.push_to_addon(out)

    def save_tess_cfg(self):
        CFG["tesseract_config"] = self.tess_cfg.get().strip()
        save_config(CFG)
        self._status("💾 Tesseract cfg sauvegardé")

# ===================== Entrypoint =====================
def main():
    app = App()
    app.mainloop()

if __name__ == "__main__":
    main()
