"""Запуск другого проекта без изменения main."""
from pathlib import Path
import subprocess,sys,re
s=input('Введите имя проекта латиницей, например v2 или exchange22  ').strip()
if re.fullmatch('[A-Za-z0-9_-]{1,48}',s) and s.lower()!='demo':
    raise SystemExit(subprocess.call([sys.executable,str(Path(__file__).with_name('app.py')),'--project',s]))
print('Допустимы латинские буквы и цифры, дефис, подчёркивание. Имя demo зарезервировано.')
