# Сборка yuna2.exe (экспериментально). Требуется: pip install pyinstaller
# Запуск:  powershell -ExecutionPolicy Bypass -File scripts\build_exe.ps1
$ErrorActionPreference = "Stop"

Write-Host "Собираю yuna2.exe через PyInstaller…"
python -m PyInstaller --noconfirm --clean yuna2.spec

Write-Host ""
Write-Host "Готово: dist\yuna2\yuna2.exe"
Write-Host "Рядом положи папку models\ (или укажи пути в config\yuna.toml)."
