@echo off
chcp 65001 > nul
title Git 專案同步與雲端推送
echo ========================================================
echo        Git 安全提交與 GitHub 遠端同步
echo ========================================================

cd /d "%~dp0"
set "COMMIT_MSG=%~1"
if "%COMMIT_MSG%"=="" set "COMMIT_MSG=chore: sync verified codebase and core DB assets"

echo [1/4] 檢查目前工作區狀態 (安全模式：不會自動納入未追蹤新檔)...
git status --short

echo.
echo [2/4] 僅暫存已追蹤之修改/刪除檔案 (git add -u)...
git add -u

git diff --cached --quiet
if not errorlevel 1 (
    echo [提示] 目前沒有已暫存之追蹤檔案變更。
    echo 若有刻意新增之檔案，請先手動執行: git add ^<file^>
    echo 切勿無差別納入所有未追蹤檔案，以免誤推機密或大型檔案。
    pause
    exit /b 1
)

echo.
echo [提示] 未追蹤檔案 (??) 不會被自動提交；如需納入請先確認後手動 git add ^<file^>。
echo [3/4] 執行提交: %COMMIT_MSG%
git commit -m "%COMMIT_MSG%"
if errorlevel 1 (
    echo [錯誤] git commit 失敗，已中止推送。
    pause
    exit /b 1
)

echo.
echo [4/4] 推送至 origin main...
git push origin main

echo.
echo 同步完成。
pause
