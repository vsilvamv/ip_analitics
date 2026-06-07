@echo off
chcp 65001 >nul
title Geo Analytics - Reparar banco bloqueado
echo =====================================================
echo  Reparar banco bloqueado - Geo Analytics
echo =====================================================
echo.
echo 1) Feche o navegador/aba do app e feche todos os terminais do Geo Analytics.
echo 2) Este script remove arquivos temporarios WAL/SHM do SQLite.
echo 3) Ele NAO apaga o banco principal .db.
echo.
pause
set "GA_DIR=%LOCALAPPDATA%\GeoAnalytics\data"
echo Pasta do banco: %GA_DIR%
if exist "%GA_DIR%\geo_analytics.db-wal" del /f /q "%GA_DIR%\geo_analytics.db-wal"
if exist "%GA_DIR%\geo_analytics.db-shm" del /f /q "%GA_DIR%\geo_analytics.db-shm"
echo.
echo Reparação concluida. Abra novamente o INICIAR_APP.bat.
pause
