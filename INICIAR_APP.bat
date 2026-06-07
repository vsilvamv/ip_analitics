@echo off
chcp 65001 >nul
title Geo Analytics
cd /d "%~dp0"
echo =====================================================
echo  Geo Analytics - Dashboard + ETL + Banco + IA
echo =====================================================
echo.
python -m pip install -r requirements.txt
python -m streamlit run app.py
pause
