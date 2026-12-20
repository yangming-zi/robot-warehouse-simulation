@echo off
chcp 65001 >nul
echo.
echo === 快速发布到GitHub ===
echo.
echo 仓库名称: robot-warehouse-simulation
echo 可见性: 公开
echo.
pause
echo.
echo 正在创建仓库并推送...
echo.

gh repo create robot-warehouse-simulation --public --source=. --remote=origin --description "仓库人形机器人工作场景仿真系统 - 多层仓库机器人调度、低压电器工厂园区生产链路、电量管理、碰撞避让、3D可视化" --push

if %ERRORLEVEL% EQU 0 (
    echo.
    echo ✓ 发布成功！
    echo.
    echo 仓库地址: https://github.com/yangming-zi/robot-warehouse-simulation
    echo.
    echo 是否在浏览器中打开？
    pause
    gh repo view --web
) else (
    echo.
    echo ✗ 发布失败，请检查是否已登录: gh auth status
    echo.
)

pause
