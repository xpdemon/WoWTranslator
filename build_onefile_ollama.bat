@echo off
setlocal
cd /d %~dp0

if not exist .venv (
  py -3 -m venv .venv
)

call .venv\Scripts\activate

python -m pip install --upgrade pip
python -m pip install -r requirements.txt

if not exist tesseract_portable (
  echo Creating placeholder tesseract_portable...
  mkdir tesseract_portable
  echo Put tesseract.exe and tessdata\eng.traineddata here > tesseract_portable\README.txt
)

pyinstaller app_ocr_onefile.py ^
  --onefile --noconsole ^
  --name "WoW Translator OCR" ^
  --add-data "tesseract_portable;tesseract_portable" ^
  --clean

echo.
echo Build done. EXE: dist\WoW Translator OCR.exe
echo First run: will ask for URL (LibreTranslate). For Ollama, set engine='ollama' in %%APPDATA%%\WoWTranslator\config_ocr.json
echo and optionally set 'ollama_url' (default http://localhost:11434) and 'ollama_model' (default llama3.1:8b).
echo.
pause
