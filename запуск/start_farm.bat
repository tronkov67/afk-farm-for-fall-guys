@echo off
chcp 65001 > nul
title Fall Guys Auto Farm Launcher

:: --- НАСТРОЙКИ ПУТЕЙ ---
set "PROJECT_DIR=C:\Users\никита\Downloads\FallGuysVisionAI_MapDetection_v1\FallGuysVisionAI"
set "AHK_SCRIPT=C:\Users\никита\Documents\AutoHotkey\afk_fall_guys_fix_gemini.ahk"

echo [1/2] Запуск Python Vision AI...
start "FallGuys Vision AI" /D "%PROJECT_DIR%" cmd /k "python vision\map_detector.py --live"

:: Ждем 2 секунды, чтобы Python успел инициализироваться и создать файл состояния
timeout /t 2 /nobreak > nul

echo [2/2] Запуск AutoHotkey скрипта...
if exist "%AHK_SCRIPT%" (
    start "" "%AHK_SCRIPT%"
    echo Успешно! Все модули запущены.
) else (
    echo [ОШИБКА] Файл AHK не найден по пути: %AHK_SCRIPT%
    echo Проверьте имя и путь к .ahk файлу в настройках .bat!
    pause
    exit /b
)

timeout /t 2 /nobreak > nul
exit
