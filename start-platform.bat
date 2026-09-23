@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Animation Prompt Agent
python launcher.py
