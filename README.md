# WoW Translator OCR — README (sans intégration addon)

Traducteur **OCR en temps réel** pour World of Warcraft (ou tout autre jeu/app), avec **basculage à chaud** entre **LibreTranslate** (gratuit) et **Ollama** (LLM local), plus un panneau de **saisie manuelle FR↔EN**.  
> **Note :** cette version n’intègre **aucun envoi** vers le jeu. Les traductions sont **affichées dans l’application** et peuvent être **copiées** (presse‑papiers).

---

## Sommaire
- [Fonctionnement](#fonctionnement)
- [Prérequis](#prérequis)
- [Installation](#installation)
  - [A. Utiliser l’exécutable (recommandé)](#a-utiliser-lexécutable-recommandé)
  - [B. Lancer depuis les sources](#b-lancer-depuis-les-sources)
- [Outils tiers (installation)](#outils-tiers-installation)
  - [Tesseract OCR (portable)](#tesseract-ocr-portable)
  - [LibreTranslate (Docker / Unraid)](#libretranslate-docker--unraid)
  - [Ollama (LLM local)](#ollama-llm-local)
- [Configuration](#configuration)
- [Utilisation](#utilisation)
  - [1) Définir la zone OCR (ROI)](#1-définir-la-zone-ocr-roi)
  - [2) Choisir le moteur (à chaud)](#2-choisir-le-moteur-à-chaud)
  - [3) Traduction automatique de la zone](#3-traduction-automatique-de-la-zone)
  - [4) Saisie manuelle FR↔EN](#4-saisie-manuelle-fr↔en)
- [Astuces & bonnes pratiques](#astuces--bonnes-pratiques)
- [Dépannage (FAQ)](#dépannage-faq)

---

## Fonctionnement

1. L’app capture **en continu** une **zone d’écran** (ROI) que vous choisissez (par ex. la zone du chat).
2. La capture passe dans **Tesseract OCR** → texte brut.
3. Le texte est **traduit** via **LibreTranslate** ou **Ollama** (sélection **à chaud** dans l’UI).
4. Le résultat s’affiche **dans l’application** ; vous pouvez le **copier** pour l’utiliser ailleurs.
5. Un **panneau de saisie manuelle** permet de traduire un texte FR↔EN à la demande.

---

## Prérequis

- **Windows** (WoW retail/classic/3.3.5 OK ; toute appli avec texte à l’écran convient).
- **Mode fenêtré** recommandé (idéalement “fenêtré sans bordure”) pour un OCR stable.
- **Tesseract OCR** (portable accepté).
- **Un moteur de traduction** au choix :
  - **LibreTranslate** (Docker, gratuit),
  - **Ollama** (+ modèle multilingue).

---

## Installation

### A. Utiliser l’exécutable (recommandé)

1. Placez `WoW Translator OCR.exe` dans un dossier de votre choix.  
2. (Optionnel) Créez **`tesseract_portable\`** à côté de l’exe et ajoutez :
   - `tesseract_portable\tesseract.exe`
   - `tesseract_portable\tessdata\eng.traineddata`
3. Premier lancement : l’app vous demande l’**URL LibreTranslate** (ex. `http://<ip>:5000/translate`), puis copie Tesseract (si trouvé).
4. La configuration est créée dans `%APPDATA%\WoWTranslator\config_ocr.json`.

### B. Lancer depuis les sources

```bat
py -3 -m venv .venv
call .venv\Scripts\activate
python -m pip install -U pip mss pillow pytesseract requests keyboard pyperclip
python app_ocr_onefile.py
```

**Builder un “one-file”** (PyInstaller) :
```bat
pyinstaller app_ocr_onefile.py --onefile --noconsole --name "WoW Translator OCR" ^
  --add-data "tesseract_portable;tesseract_portable" --clean
```

---

## Outils tiers (installation)

### Tesseract OCR (portable)

- Vous pouvez embarquer Tesseract en **portable** : mettez `tesseract.exe` et `tessdata\eng.traineddata` dans `tesseract_portable\`.  
- Au premier run, l’app **copie** ces fichiers vers `%APPDATA%\WoWTranslator\_internal\tesseract\` et configure `tesseract_cmd` automatiquement.

### LibreTranslate (Docker)

Exemple **Docker Compose** minimal (adaptez selon la version de l’image) :

```yaml
services:
  libretranslate:
    image: libretranslate/libretranslate:latest
    container_name: libretranslate
    ports:
      - "5000:5000"            # change le port de gauche si tu as déjà un service en 5000
    environment:
      - TZ=Europe/Paris
      - LT_LOAD_ONLY=en,fr     # charge uniquement EN & FR (plus rapide, meilleure qualité que pivot)
      - LT_UPDATE_MODELS=true  # télécharge/MAJ les modèles au démarrage si besoin
      - LT_THREADS=4           # ajuste selon ton CPU
    volumes:
      # Modèles et cache PERSISTANTS
      - /mnt/user/appdata/libretranslate/models:/home/libretranslate/.local/share/argos-translate/packages
      - /mnt/user/appdata/libretranslate/cache:/home/libretranslate/.local/cache
    restart: unless-stopped
```

Démarrez, puis utilisez l’URL **`http://<ip>:5000/translate`** dans l’app.

### Ollama (LLM local)

1. Installez **Ollama** et lancez-le (port par défaut **11434**).
2. Téléchargez un modèle **multilingue** efficace pour la traduction :
   ```bash
   ollama pull qwen2.5:7b
   # alternatives : aya-expanse:8b, mistral-nemo:12b, etc.
   ```
3. Dans l’app :
   - Moteur = **ollama**
   - **Ollama URL** = `http://localhost:11434`
   - **Model** = `qwen2.5:7b`
   - Cliquez **Sauver URLs**, puis **Tester**.

> L’app utilise `/api/chat` d’Ollama + prompt système strict + **température 0**.  
> Si la sortie reste en anglais, une **deuxième tentative** plus stricte est faite.

---

## Configuration

La config est dans `%APPDATA%\WoWTranslator\config_ocr.json`. Exemple :

```json
{
  "engine": "libretranslate",
  "libretranslate_url": "http://192.168.1.50:5000/translate",
  "ollama_url": "http://localhost:11434",
  "ollama_model": "qwen2.5:7b",
  "ollama_use_chat": true,
  "ollama_temperature": 0.0,

  "roi": { "left": 100, "top": 100, "width": 520, "height": 260 },
  "tesseract_cmd": "C:\\Users\\YOU\\AppData\\Roaming\\WoWTranslator\\_internal\\tesseract\\tesseract.exe",
  "tesseract_config": "--oem 3 --psm 6",

  "always_on_top": true,

  "ui_manual_src": "fr",
  "ui_manual_dst": "en",
  "manual_auto_send": false,

  "debug": true
}
```

---

## Utilisation

### 1) Définir la zone OCR (ROI)

- Cliquez **“Définir via capture”**, tracez un rectangle sur l’écran (par ex. la zone du chat), relâchez.  
- Cliquez **“Sauver ROI”** pour enregistrer.

### 2) Choisir le moteur (à chaud)

En bas, barre **Moteur** :
- Sélectionnez `libretranslate` **ou** `ollama`, puis **Appliquer**.
- Renseignez **LT URL / Ollama URL / Model** puis **Sauver URLs**.
- Testez avec **“Tester”** (traduit `Hello, how are you?` → FR).

### 3) Traduction automatique de la zone

- L’app OCRise la ROI toutes les `poll_ms` (500 ms par défaut).
- Les nouvelles lignes détectées sont **traduite(s)** et affichées **dans l’UI**.
- Utilisez le bouton **Copier** (dans la section Saisie manuelle) si vous souhaitez récupérer le texte traduit.

### 4) Saisie manuelle FR↔EN

- Panneau **“Saisie manuelle”** :
  - **De**: `auto|en|fr`, **Vers**: `en|fr`
  - Tapez votre texte → **Traduire**
  - **Copier** pour mettre le résultat dans le presse‑papiers
  - **Vider** pour réinitialiser

---

## Astuces & bonnes pratiques

- **Fenêtré sans bordure** pour limiter le scintillement et stabiliser l’OCR.
- Pour l’OCR, `--psm 6` (multi‑lignes) est souvent un bon compromis. Réduisez la ROI **au strict nécessaire**.
- Modèles Ollama conseillés : `qwen2.5:7b` (léger, bon en multilingue), `aya-expanse:8b`, `mistral-nemo:12b`.
- Gardez **température = 0** pour des traductions déterministes.

---

## Dépannage (FAQ)

**Rien ne s’affiche / l’OCR ne change pas**  
- Vérifiez la **ROI** et que du texte **change** réellement dans la zone capturée.  
- Augmentez le contraste du chat/texte dans votre jeu.  
- Confirmez que `tesseract_cmd` pointe vers un binaire valide (dans `%APPDATA%` si portable).

**Ollama reste en anglais**  
- Vérifiez **Ollama URL / Model** et cliquez **Tester**.  
- Essayez un modèle plus **multilingue** (`qwen2.5:7b`, `aya-expanse:8b`).  
- La seconde tentative stricte est automatique ; repassez à **LibreTranslate** si nécessaire.

**LibreTranslate ne traduit pas**  
- Vérifiez le conteneur (`docker ps`), les **ports** et l’**URL** (`http://IP:5000/translate`).  
- Assurez-vous que les **langues** nécessaires (EN/FR) sont disponibles (les modèles peuvent se télécharger au 1er appel).

**L’app ne reste pas devant**  
- Activez l’option **“Toujours au‑dessus”**.  
- Évitez les fenêtres plein écran exclusif.

---

Bon jeu ! 🎮
