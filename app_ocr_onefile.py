
import os, sys, time, json, threading, queue, tkinter as tk, re, io, inspect, subprocess, tempfile
from tkinter import ttk, messagebox, filedialog
import pyperclip

# Optional deps
try:
    import win32com.client as win32
except Exception:
    win32 = None
try:
    import pythoncom
except Exception:
    pythoncom = None
try:
    from piper.voice import PiperVoice
except Exception:
    PiperVoice = None

import winsound
import mss
from PIL import Image, ImageOps, ImageFilter
import pytesseract
import requests

def _appdata_dir():
    import platform
    if platform.system().lower().startswith("win"):
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    else:
        base = os.path.join(os.path.expanduser("~"), ".config")
    path = os.path.join(base, "WoWTranslator")
    os.makedirs(path, exist_ok=True)
    return path

CONFIG_PATH = os.path.join(_appdata_dir(), "config_ocr.json")
DEFAULTS = {
    "engine": "libretranslate",
    "libretranslate_url": "http://localhost:5000/translate",
    "ollama_url": "http://localhost:11434",
    "ollama_model": "qwen2.5:7b",
    "ollama_use_chat": True,
    "ollama_temperature": 0.0,
    "force_source_lang_in": "en",
    "poll_ms": 500,
    "roi": {"left": 100, "top": 100, "width": 500, "height": 250},
    "tesseract_cmd": "",
    "tesseract_config": "--oem 3 --psm 6",
    "always_on_top": True,
    "debug": True,
    "ui_manual_src": "fr",
    "ui_manual_dst": "en",

    # TTS
    "tts_enabled": False,
    "tts_backend": "sapi",   # sapi | piper | piper_cli
    "tts_read_ocr": True,
    "tts_read_manual": False,
    "tts_max_chars": 500,
    "tts_debounce_latest": True,

    # SAPI
    "tts_rate": 0,
    "tts_volume": 1.0,
    "tts_voice": "",

    # Piper (Python)
    "piper_model": "",
    "piper_speaker": 0,
    "piper_length_scale": 1.0,
    "piper_noise_scale": 0.667,
    "piper_noise_w": 0.8,
    "piper_force_file": False,

    # Piper CLI
    "piper_cli_path": "C:\\\\Piper\\\\piper.exe",
}

def load_config():
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg = json.load(f)
    except Exception:
        cfg = {}
    for k,v in DEFAULTS.items():
        cfg.setdefault(k, v)
    return cfg

def save_config(cfg):
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)

CFG = load_config()
if CFG.get("tesseract_cmd"):
    pytesseract.pytesseract.tesseract_cmd = CFG["tesseract_cmd"]

def translate_text(text, target_lang, source_lang="auto"):
    engine = (CFG.get("engine") or "libretranslate").lower()
    if engine == "ollama":
        try:
            return _translate_via_ollama(text, target_lang, source_lang)
        except Exception as e:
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

def _translate_via_ollama(_text, target_lang, source_lang="auto"):
    import requests as req
    model = (CFG.get("ollama_model") or "qwen2.5:7b")
    base = (CFG.get("ollama_url") or "http://localhost:11434").rstrip("/")
    use_chat = bool(CFG.get("ollama_use_chat", True))
    try:
        temperature = float(CFG.get("ollama_temperature", 0.0))
    except Exception:
        temperature = 0.0

    sys_prompt = (
        f"You are a professional translator. Translate ALL user-provided text into {target_lang.upper()}."
        " Return ONLY the translation, no quotes, no explanations."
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
        r = req.post(url, json=payload, timeout=60)
        r.raise_for_status()
        data = r.json()
        out = (data.get("message") or {}).get("content", "")
    else:
        url = f"{base}/api/generate"
        prompt = sys_prompt + "\n\n" + user_text + "\n"
        payload = {"model": model, "prompt": prompt, "stream": False, "options": {"temperature": temperature}}
        r = req.post(url, json=payload, timeout=60)
        r.raise_for_status()
        data = r.json()
        out = data.get("response", "")
    return (out or "").strip() or _text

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
                    from PIL import Image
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

def _sanitize_tts_text(s: str) -> str:
    s = s.replace("\r", " ").replace("\n", " ")
    s = "".join(ch if (32 <= ord(ch) <= 0x024F) else " " for ch in s)
    s = re.sub(r"\s+", " ", s)
    return s.strip()

class _AudioStore:
    def __init__(self):
        self.last_bytes = b""
        self.last_path = ""
    def save_to(self, path):
        try:
            with open(path, "wb") as f:
                f.write(self.last_bytes or b"")
            self.last_path = path
            return True
        except Exception:
            return False

class TTSWorker(threading.Thread):
    SVSFlagsAsync = 1
    SVSFPurgeBeforeSpeak = 2
    def __init__(self, status_cb):
        super().__init__(daemon=True)
        self.q = queue.Queue()
        self.stop_flag = threading.Event()
        self.status_cb = status_cb
        self._lock = threading.Lock()
        self.backend = (CFG.get("tts_backend") or "sapi").lower()
        self.voice = None; self._ready_sapi = False
        self.piper = None; self._ready_piper = False; self._piper_model_loaded = ""
        self._pending_apply = False
        self._store = _AudioStore()

    def enqueue(self, text):
        if text and not self.stop_flag.is_set():
            self.q.put(text)

    def stop(self):
        self.stop_flag.set()

    def update_settings(self):
        self._pending_apply = True

    def _sapi_init(self):
        if not win32:
            raise RuntimeError("pywin32 n'est pas installé (win32com).")
        self.voice = win32.Dispatch("SAPI.SpVoice")
        try:
            rate = int(CFG.get("tts_rate", 0))
        except Exception:
            rate = 0
        if rate < -10 or rate > 10: rate = 0
        self.voice.Rate = rate
        try:
            vol = float(CFG.get("tts_volume", 1.0))
        except Exception:
            vol = 1.0
        self.voice.Volume = max(0, min(100, int(vol*100)))
        wanted = (CFG.get("tts_voice") or "").lower()
        if wanted:
            tokens = self.voice.GetVoices()
            for i in range(tokens.Count):
                tok = tokens.Item(i)
                try:
                    name = tok.GetAttribute("Name") or ""
                except Exception:
                    name = ""
                if wanted in name.lower():
                    self.voice.Voice = tok; break
        self._ready_sapi = True

    def _sapi_speak(self, text: str):
        self.voice.Speak(text, self.SVSFPurgeBeforeSpeak | self.SVSFlagsAsync)
        time.sleep(0.1)

    def _piper_init(self):
        if PiperVoice is None:
            raise RuntimeError("piper-tts n'est pas installé.")
        model_path = (CFG.get("piper_model") or "").strip()
        if not model_path or not os.path.isfile(model_path):
            raise RuntimeError("Modèle Piper (.onnx) introuvable.")
        self.piper = PiperVoice.load(model_path)
        self._piper_model_loaded = model_path
        self._ready_piper = True

    def _piper_speak(self, text: str):
        import wave
        buf = io.BytesIO()
        wav = wave.open(buf, "wb")
        try:
            sample_rate = getattr(self.piper, "sample_rate", None)
            if sample_rate is None:
                cfg = getattr(self.piper, "config", None)
                sample_rate = getattr(cfg, "sample_rate", None) or 22050
            wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(int(sample_rate))
            try:
                sig = inspect.signature(self.piper.synthesize); names = set(sig.parameters.keys())
            except Exception:
                names = set()
            kwargs = {}
            spk = int(CFG.get("piper_speaker", 0))
            if "speaker_id" in names: kwargs["speaker_id"] = spk
            elif "speaker" in names: kwargs["speaker"] = spk
            ls = float(CFG.get("piper_length_scale", 1.0))
            if "length_scale" in names: kwargs["length_scale"] = ls
            elif "length" in names: kwargs["length"] = ls
            ns = float(CFG.get("piper_noise_scale", 0.667))
            if "noise_scale" in names: kwargs["noise_scale"] = ns
            elif "noise" in names: kwargs["noise"] = ns
            nsw = float(CFG.get("piper_noise_w", 0.8))
            if "noise_w" in names: kwargs["noise_w"] = nsw
            try:
                self.piper.synthesize(text, wav, **kwargs)
            except TypeError:
                self.piper.synthesize(text, wav)
        finally:
            try: wav.close()
            except Exception: pass
        data = buf.getvalue()
        self._store.last_bytes = data
        is_riff = (len(data) > 44 and data[:4] == b'RIFF' and data[8:12] == b'WAVE')
        if not is_riff or CFG.get("piper_force_file", False):
            with tempfile.NamedTemporaryFile(prefix="piper_tts_", suffix=".wav", delete=False) as tmp:
                tmp.write(data); wav_path = tmp.name
            try: winsound.PlaySound(wav_path, winsound.SND_FILENAME)
            finally:
                try: os.unlink(wav_path)
                except Exception: pass
        else:
            winsound.PlaySound(data, winsound.SND_MEMORY)

    def _piper_cli_speak(self, text: str):
        exe = (CFG.get("piper_cli_path") or "").strip()
        model = (CFG.get("piper_model") or "").strip()
        if not exe or not os.path.isfile(exe):
            raise RuntimeError("piper.exe introuvable (config 'piper_cli_path').")
        if not model or not os.path.isfile(model):
            raise RuntimeError("Modèle Piper (.onnx) introuvable (config 'piper_model').")
        with tempfile.NamedTemporaryFile(prefix="piper_cli_", suffix=".wav", delete=False) as tmp:
            wav_path = tmp.name
        creationflags = 0x08000000 if os.name == "nt" else 0
        try:
            p = subprocess.Popen([exe, "--model", model, "--output_file", wav_path],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 creationflags=creationflags)
            msg = (text if text.endswith("\n") else text + "\n").encode("utf-8", "ignore")
            try:
                p.stdin.write(msg); p.stdin.close()
            except Exception:
                pass
            out, err = p.communicate(timeout=60)
            rc = p.returncode
        except subprocess.TimeoutExpired:
            try: p.kill()
            except Exception: pass
            raise RuntimeError("piper.exe a expiré (timeout).")
        except FileNotFoundError:
            raise RuntimeError("piper.exe introuvable (chemin invalide).")
        if rc != 0:
            raise RuntimeError(f"piper.exe a renvoyé {rc}: {err.decode('utf-8','ignore')[:300]}")
        try:
            with open(wav_path, "rb") as f:
                data = f.read()
                self._store.last_bytes = data
            winsound.PlaySound(wav_path, winsound.SND_FILENAME)
        finally:
            try: os.unlink(wav_path)
            except Exception: pass

    def run(self):
        if (self.backend == "sapi") and (pythoncom is not None):
            try:
                pythoncom.CoInitialize()
            except Exception:
                pass
        try:
            while not self.stop_flag.is_set():
                try:
                    text = self.q.get(timeout=0.5)
                except queue.Empty:
                    continue
                text = _sanitize_tts_text(text)
                if not text: continue
                try:
                    with self._lock:
                        if self.backend == "sapi":
                            if not self._ready_sapi: self._sapi_init()
                            self._sapi_speak(text)
                        elif self.backend == "piper":
                            if (not self._ready_piper) or ((CFG.get("piper_model") or "").strip() != self._piper_model_loaded):
                                self._piper_init()
                            self._piper_speak(text)
                        else:  # piper_cli
                            self._piper_cli_speak(text)
                except Exception as e:
                    self.status_cb(f"⚠️ TTS: {e}")
        finally:
            if (self.backend == "sapi") and (pythoncom is not None):
                try: pythoncom.CoUninitialize()
                except Exception: pass

class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("WoW Translator OCR – LT/Ollama + TTS (SAPI/Piper/PiperCLI)")
        self.geometry("1220x880+40+40")
        self.configure(bg="black")
        self.rowconfigure(0, weight=1); self.columnconfigure(0, weight=1)

        self.txt = tk.Text(self, wrap="word", bg="black", fg="white", insertbackground="white")
        self.txt.grid(row=0, column=0, sticky="nsew"); self.txt.configure(state="disabled")

        panel = ttk.Frame(self); panel.grid(row=1, column=0, sticky="ew", padx=6, pady=4); panel.columnconfigure(80, weight=1)
        ttk.Label(panel, text="ROI (left, top, width, height):").grid(row=0, column=0, sticky="w")
        self.left = tk.IntVar(value=int(CFG["roi"]["left"])); self.top = tk.IntVar(value=int(CFG["roi"]["top"]))
        self.width = tk.IntVar(value=int(CFG["roi"]["width"])); self.height = tk.IntVar(value=int(CFG["roi"]["height"]))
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

        eng = ttk.Frame(self); eng.grid(row=2, column=0, sticky="ew", padx=6, pady=(0,6)); eng.columnconfigure(20, weight=1)
        ttk.Label(eng, text="Moteur:").grid(row=0, column=0, sticky="w")
        self.engine_var = tk.StringVar(value=(CFG.get("engine") or "libretranslate"))
        ttk.Combobox(eng, textvariable=self.engine_var, values=["libretranslate","ollama"], width=16, state="readonly").grid(row=0, column=1, padx=(4,8))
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

        manual = ttk.Frame(self); manual.grid(row=3, column=0, sticky="ew", padx=6, pady=(0,8)); manual.columnconfigure(6, weight=1)
        ttk.Label(manual, text="Saisie manuelle:").grid(row=0, column=0, sticky="w", padx=(0,8))
        self.manual_src = tk.StringVar(value=(CFG.get("ui_manual_src") or "fr"))
        self.manual_dst = tk.StringVar(value=(CFG.get("ui_manual_dst") or "en"))
        ttk.Label(manual, text="De:").grid(row=0, column=1, sticky="e")
        ttk.Combobox(manual, textvariable=self.manual_src, values=["auto","en","fr"], width=6, state="readonly").grid(row=0, column=2, padx=(4,10))
        ttk.Label(manual, text="Vers:").grid(row=0, column=3, sticky="e")
        ttk.Combobox(manual, textvariable=self.manual_dst, values=["en","fr"], width=6, state="readonly").grid(row=0, column=4, padx=(4,10))
        self.manual_in = tk.Text(manual, height=3, wrap="word"); self.manual_in.grid(row=1, column=0, columnspan=6, sticky="ew", pady=(4,2))
        self.manual_out = tk.Text(manual, height=3, wrap="word", state="disabled", foreground="#C0FFC0")
        self.manual_out.grid(row=2, column=0, columnspan=6, sticky="ew")
        btns = ttk.Frame(manual); btns.grid(row=3, column=0, columnspan=6, sticky="e", pady=(4,0))
        ttk.Button(btns, text="Traduire", command=self.manual_translate).grid(row=0, column=0, padx=4)
        ttk.Button(btns, text="Copier", command=lambda: pyperclip.copy(self.manual_out_get())).grid(row=0, column=1, padx=4)
        ttk.Button(btns, text="Vider", command=self.manual_clear).grid(row=0, column=2, padx=4)

        tts = ttk.Frame(self); tts.grid(row=4, column=0, sticky="ew", padx=6, pady=(0,8)); tts.columnconfigure(40, weight=1)
        self.tts_enabled = tk.BooleanVar(value=CFG.get("tts_enabled", False))
        ttk.Checkbutton(tts, text="Lire à voix haute", variable=self.tts_enabled, command=self.toggle_tts).grid(row=0, column=0, padx=(0,10))

        ttk.Label(tts, text="Moteur TTS:").grid(row=0, column=1, sticky="e")
        self.tts_backend = tk.StringVar(value=(CFG.get("tts_backend") or "sapi"))
        ttk.Combobox(tts, textvariable=self.tts_backend, values=["sapi","piper","piper_cli"], width=12, state="readonly").grid(row=0, column=2, padx=(4,10))
        ttk.Button(tts, text="Appliquer", command=self.save_tts_backend).grid(row=0, column=3, padx=(0,10))
        ttk.Button(tts, text="Test voix", command=self.tts_test).grid(row=0, column=4, padx=4)

        sapi_line = ttk.Frame(tts); sapi_line.grid(row=1, column=0, columnspan=50, sticky="ew", pady=(4,2))
        ttk.Label(sapi_line, text="[SAPI] Voix contient:").grid(row=0, column=0, sticky="e")
        self.tts_voice = tk.StringVar(value=CFG.get("tts_voice",""))
        ttk.Entry(sapi_line, width=16, textvariable=self.tts_voice).grid(row=0, column=1, padx=(4,10))
        ttk.Label(sapi_line, text="Vitesse -10..10:").grid(row=0, column=2, sticky="e")
        self.tts_rate = tk.IntVar(value=int(CFG.get("tts_rate",0)))
        ttk.Entry(sapi_line, width=6, textvariable=self.tts_rate).grid(row=0, column=3, padx=(4,10))
        ttk.Label(sapi_line, text="Volume 0..1:").grid(row=0, column=4, sticky="e")
        self.tts_volume = tk.DoubleVar(value=float(CFG.get("tts_volume",1.0)))
        ttk.Entry(sapi_line, width=6, textvariable=self.tts_volume).grid(row=0, column=5, padx=(4,10))
        ttk.Button(sapi_line, text="Sauver SAPI", command=self.save_tts_sapi).grid(row=0, column=6, padx=4)
        ttk.Button(sapi_line, text="Lister voix", command=self.tts_list_voices).grid(row=0, column=7, padx=(10,0))

        piper_line = ttk.Frame(tts); piper_line.grid(row=2, column=0, columnspan=50, sticky="ew", pady=(2,0))
        ttk.Label(piper_line, text="[Piper] Modèle .onnx:").grid(row=0, column=0, sticky="e")
        self.piper_model = tk.StringVar(value=CFG.get("piper_model",""))
        ttk.Entry(piper_line, width=48, textvariable=self.piper_model).grid(row=0, column=1, padx=(4,6), sticky="ew")
        ttk.Button(piper_line, text="Parcourir", command=self.browse_piper_model).grid(row=0, column=2, padx=(0,10))
        ttk.Label(piper_line, text="speaker:").grid(row=0, column=3, sticky="e")
        self.piper_speaker = tk.IntVar(value=int(CFG.get("piper_speaker",0)))
        ttk.Entry(piper_line, width=4, textvariable=self.piper_speaker).grid(row=0, column=4, padx=(4,10))
        ttk.Label(piper_line, text="len:").grid(row=0, column=5, sticky="e")
        self.piper_len = tk.DoubleVar(value=float(CFG.get("piper_length_scale",1.0)))
        ttk.Entry(piper_line, width=6, textvariable=self.piper_len).grid(row=0, column=6, padx=(4,10))
        ttk.Label(piper_line, text="noise:").grid(row=0, column=7, sticky="e")
        self.piper_noise = tk.DoubleVar(value=float(CFG.get("piper_noise_scale",0.667)))
        ttk.Entry(piper_line, width=6, textvariable=self.piper_noise).grid(row=0, column=8, padx=(4,10))
        ttk.Label(piper_line, text="noise_w:").grid(row=0, column=9, sticky="e")
        self.piper_noise_w = tk.DoubleVar(value=float(CFG.get("piper_noise_w",0.8)))
        ttk.Entry(piper_line, width=6, textvariable=self.piper_noise_w).grid(row=0, column=10, padx=(4,10))
        ttk.Button(piper_line, text="Sauver Piper", command=self.save_tts_piper).grid(row=0, column=11, padx=4)
        self.piper_force_file = tk.BooleanVar(value=CFG.get("piper_force_file", False))
        ttk.Checkbutton(piper_line, text="Forcer lecture via fichier", variable=self.piper_force_file, command=self.save_tts_piper).grid(row=0, column=12, padx=(10,0))
        ttk.Button(piper_line, text="Sauver dernier WAV", command=self.save_last_wav).grid(row=0, column=13, padx=(10,0))

        cli_line = ttk.Frame(tts); cli_line.grid(row=3, column=0, columnspan=50, sticky="ew", pady=(6,4))
        ttk.Label(cli_line, text="[Piper CLI] piper.exe:").grid(row=0, column=0, sticky="e")
        self.piper_cli_path = tk.StringVar(value=CFG.get("piper_cli_path","C:\\\\Piper\\\\piper.exe"))
        ttk.Entry(cli_line, width=48, textvariable=self.piper_cli_path).grid(row=0, column=1, padx=(4,6), sticky="ew")
        ttk.Button(cli_line, text="Parcourir", command=self.browse_piper_cli).grid(row=0, column=2, padx=(0,10))
        ttk.Button(cli_line, text="Sauver CLI", command=self.save_tts_cli).grid(row=0, column=3, padx=(0,10))

        self.read_ocr_var = tk.BooleanVar(value=CFG.get("tts_read_ocr", True))
        self.read_manual_var = tk.BooleanVar(value=CFG.get("tts_read_manual", False))
        ttk.Checkbutton(tts, text="Lire OCR", variable=self.read_ocr_var, command=self.save_tts_flags).grid(row=5, column=0, padx=(10,4))
        ttk.Checkbutton(tts, text="Lire saisie", variable=self.read_manual_var, command=self.save_tts_flags).grid(row=5, column=1, padx=(4,10))

        self.status_var = tk.StringVar(value="⏳ Prêt")
        ttk.Label(panel, textvariable=self.status_var).grid(row=0, column=80, sticky="e")

        self.q = queue.Queue()
        self.worker = OCRWorker(self.get_roi, self.q, self._status, CFG["poll_ms"]); self.worker.start()

        self.tts = None
        if CFG.get("tts_enabled", False):
            self._ensure_tts()

        self._set_topmost(CFG.get("always_on_top", True))
        self.after(100, self.pump)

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

    def get_roi(self):
        return {"left": self.left.get(), "top": self.top.get(), "width": self.width.get(), "height": self.height.get()}

    def _save_engine(self):
        CFG["engine"] = (self.engine_var.get() or "libretranslate").lower()
        save_config(CFG); self._status(f"✅ Moteur actif: {CFG['engine']}")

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
        CFG["always_on_top"] = bool(val); save_config(CFG); self._set_topmost(val)

    def save_roi(self):
        CFG["roi"] = self.get_roi(); save_config(CFG)
        self._status("💾 ROI sauvegardé")

    def define_roi(self):
        selector = tk.Toplevel(self)
        selector.attributes("-alpha", 0.3); selector.attributes("-topmost", True); selector.attributes("-fullscreen", True)
        selector.configure(bg="gray")
        canvas = tk.Canvas(selector, bg="gray", highlightthickness=0); canvas.pack(fill="both", expand=True)
        start = {"x":0,"y":0}; rect = {"id":None}
        def on_down(e):
            start["x"], start["y"] = e.x, e.y
            if rect["id"]: canvas.delete(rect["id"]); rect["id"] = None
        def on_move(e):
            if start["x"] == 0 and start["y"] == 0: return
            if rect["id"]: canvas.delete(rect["id"])
            rect["id"] = canvas.create_rectangle(start["x"], start["y"], e.x, e.y, outline="red", width=2)
        def on_up(e):
            x1, y1 = start["x"], start["y"]; x2, y2 = e.x, e.y
            if x2 < x1: x1, x2 = x2, x1
            if y2 < y1: y1, y2 = y2, y1
            self.left.set(x1); self.top.set(y1); self.width.set(max(10, x2-x1)); self.height.set(max(10, y2-y1))
            selector.destroy(); self._status("📐 ROI défini")
        canvas.bind("<Button-1>", on_down); canvas.bind("<B1-Motion>", on_move); canvas.bind("<ButtonRelease-1>", on_up)

    def pump(self):
        try:
            while True:
                raw = self.q.get_nowait()
                try:
                    src = (CFG.get("force_source_lang_in") or "auto")
                    translated = translate_text(raw, "fr", source_lang=src)
                except Exception as e:
                    translated = f"[ERR] {e}\n{raw}"
                self.txt.configure(state="normal"); self.txt.insert("end", translated + "\n"); self.txt.see("end"); self.txt.configure(state="disabled")
                if CFG.get("tts_enabled") and getattr(self, "tts", None) and CFG.get("tts_read_ocr", True):
                    self.tts.enqueue(translated)
        except queue.Empty:
            pass
        self.after(100, self.pump)

    def manual_out_set(self, text):
        self.manual_out.configure(state="normal"); self.manual_out.delete("1.0", "end"); self.manual_out.insert("end", text); self.manual_out.configure(state="disabled")
    def manual_out_get(self):
        return self.manual_out.get("1.0", "end").strip()
    def manual_clear(self):
        self.manual_in.delete("1.0", "end"); self.manual_out_set("")
    def manual_translate(self):
        src = (self.manual_src.get() or "auto").lower(); dst = (self.manual_dst.get() or "en").lower()
        text = self.manual_in.get("1.0", "end").strip()
        if not text: messagebox.showinfo("Saisie manuelle", "Tape un texte à traduire."); return
        CFG["ui_manual_src"] = src; CFG["ui_manual_dst"] = dst; save_config(CFG)
        try: out = translate_text(text, dst, source_lang=src)
        except Exception as e: out = f"[ERR] {e}\n{text}"
        self.manual_out_set(out)
        if CFG.get("tts_enabled") and getattr(self, "tts", None) and CFG.get("tts_read_manual", False):
            self.tts.enqueue(out)

    def save_tess_cfg(self):
        CFG["tesseract_config"] = self.tess_cfg.get().strip(); save_config(CFG); self._status("💾 Tesseract cfg sauvegardé")

    def _ensure_tts(self):
        if not getattr(self, "tts", None):
            self.tts = TTSWorker(self._status); self.tts.start()

    def toggle_tts(self):
        CFG["tts_enabled"] = bool(self.tts_enabled.get()); save_config(CFG)
        if CFG["tts_enabled"]:
            self._ensure_tts()
        else:
            if getattr(self, "tts", None):
                self.tts.stop(); self.tts = None

    def save_tts_backend(self):
        CFG["tts_backend"] = (self.tts_backend.get() or "sapi").lower(); save_config(CFG)
        if getattr(self, "tts", None):
            self.tts.stop(); self.tts = None
        self._ensure_tts()
        self._status(f"🔁 TTS basculé: {CFG['tts_backend']}")

    def tts_test(self):
        if not CFG.get("tts_enabled"):
            messagebox.showinfo("TTS", "Active d'abord 'Lire à voix haute'."); return
        if not getattr(self, "tts", None): self._ensure_tts()
        if not getattr(self, "tts", None):
            messagebox.showerror("TTS", "TTS non initialisé"); return
        backend = CFG.get("tts_backend")
        sample = "Ceci est un test via Piper CLI." if backend=="piper_cli" else ("Ceci est un test de synthèse vocale hors ligne." if backend=="piper" else "Ceci est un test de synthèse vocale.")
        self.tts.enqueue(sample)

    def save_tts_sapi(self):
        CFG["tts_voice"] = self.tts_voice.get().strip()
        try: CFG["tts_rate"] = int(self.tts_rate.get())
        except Exception: CFG["tts_rate"] = 0
        try:
            vol = float(self.tts_volume.get()); CFG["tts_volume"] = max(0.0, min(1.0, vol))
        except Exception: CFG["tts_volume"] = 1.0
        save_config(CFG)
        if getattr(self, "tts", None): self.tts.update_settings()
        self._status("💾 SAPI sauvegardé")

    def browse_piper_model(self):
        path = filedialog.askopenfilename(title="Choisir un modèle Piper (.onnx)", filetypes=[("Piper ONNX", "*.onnx"), ("Tous les fichiers", "*.*")])
        if path:
            self.piper_model.set(path)

    def browse_piper_cli(self):
        path = filedialog.askopenfilename(title="Choisir piper.exe", filetypes=[("piper.exe","piper.exe"),("Tous les fichiers","*.*")])
        if path:
            self.piper_cli_path.set(path)

    def save_tts_piper(self):
        CFG["piper_model"] = self.piper_model.get().strip()
        try: CFG["piper_speaker"] = int(self.piper_speaker.get())
        except Exception: CFG["piper_speaker"] = 0
        try: CFG["piper_length_scale"] = float(self.piper_len.get())
        except Exception: CFG["piper_length_scale"] = 1.0
        try: CFG["piper_noise_scale"] = float(self.piper_noise.get())
        except Exception: CFG["piper_noise_scale"] = 0.667
        try: CFG["piper_noise_w"] = float(self.piper_noise_w.get())
        except Exception: CFG["piper_noise_w"] = 0.8
        CFG["piper_force_file"] = bool(self.piper_force_file.get())
        save_config(CFG)
        if getattr(self, "tts", None): self.tts.update_settings()
        self._status("💾 Piper sauvegardé")

    def save_tts_cli(self):
        CFG["piper_cli_path"] = self.piper_cli_path.get().strip()
        save_config(CFG)
        self._status("💾 Piper CLI sauvegardé")

    def save_last_wav(self):
        if not getattr(self, 'tts', None):
            messagebox.showinfo('TTS', 'Aucun audio disponible.'); return
        path = filedialog.asksaveasfilename(title='Sauver dernier audio', defaultextension='.wav', filetypes=[('WAV','*.wav')])
        if not path: return
        try:
            data = getattr(self.tts._store, 'last_bytes', b'') or b''
            if not data:
                messagebox.showerror('TTS', 'Pas de tampon audio en mémoire.'); return
            with open(path, 'wb') as f:
                f.write(data)
            self._status(f'💾 WAV sauvé: {path}')
        except Exception as e:
            messagebox.showerror('TTS', f'Erreur: {e}')

    def save_tts_flags(self):
        CFG["tts_read_ocr"] = bool(self.read_ocr_var.get())
        CFG["tts_read_manual"] = bool(self.read_manual_var.get())
        save_config(CFG)

    def tts_list_voices(self):
        if not win32:
            messagebox.showerror("TTS", "pywin32 non installé."); return
        try:
            if pythoncom: pythoncom.CoInitialize()
            v = win32.Dispatch("SAPI.SpVoice"); toks = v.GetVoices(); names = []
            for i in range(toks.Count):
                tok = toks.Item(i)
                try: nm = tok.GetAttribute("Name") or f"Voice#{i}"
                except Exception: nm = f"Voice#{i}"
                names.append(nm)
            messagebox.showinfo("Voix disponibles", "\n".join(names) if names else "Aucune voix détectée.")
        except Exception as e:
            messagebox.showerror("TTS", f"Erreur en listant les voix: {e}")
        finally:
            if pythoncom:
                try: pythoncom.CoUninitialize()
                except Exception: pass

def main():
    app = App(); app.mainloop()

if __name__ == "__main__":
    main()
