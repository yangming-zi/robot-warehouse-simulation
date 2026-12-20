# GitHub发布脚本
# 使用方法: .\publish.ps1 [仓库名称]

param(
    [string]$RepoName = "robot-warehouse-simulation",
    [switch]$Private
)

Write-Host "=== GitHub仓库发布脚本 ===" -ForegroundColor Cyan
Write-Host ""

# 检查gh是否登录
Write-Host "检查GitHub CLI登录状态..." -ForegroundColor Yellow
$authStatus = gh auth status 2>&1
if ($LASTEXITCODE -ne 0) {
    Write-Host "未登录GitHub CLI,正在启动登录流程..." -ForegroundColor Red
    gh auth login
    if ($LASTEXITCODE -ne 0) {
        Write-Host "登录失败!" -ForegroundColor Red
        exit 1
    }
}
Write-Host "✓ 已登录GitHub" -ForegroundColor Green
Write-Host ""

# 确认仓库名称
Write-Host "仓库名称: $RepoName" -ForegroundColor Cyan
Write-Host "可见性: $(if ($Private) { '私有' } else { '公开' })" -ForegroundColor Cyan
$confirm = Read-Host "是否继续? (Y/n)"
if ($confirm -eq 'n' -or $confirm -eq 'N') {
    Write-Host "已取消" -ForegroundColor Yellow
    exit 0
}

# 创建仓库并推送
Write-Host ""
Write-Host "正在创建GitHub仓库并推送..." -ForegroundColor Yellow

$visibility = if ($Private) { "--private" } else { "--public" }
$description = "仓库人形机器人工作场景仿真系统 - 多层仓库机器人调度、低压电器工厂园区生产链路、电量管理、碰撞避让、3D可视化"

gh repo create $RepoName $visibility --source=. --remote=origin --description $description --push

if ($LASTEXITCODE -eq 0) {
    Write-Host ""
    Write-Host "✓ 成功发布到GitHub!" -ForegroundColor Green
    Write-Host ""
    Write-Host "仓库地址: https://github.com/yangming-zi/$RepoName" -ForegroundColor Cyan
    Write-Host ""
    Write-Host "下一步建议:" -ForegroundColor Yellow
    Write-Host "1. 在GitHub上添加topics标签: robotics, simulation, warehouse, python"
    Write-Host "2. 添加LICENSE文件"
    Write-Host "3. 在README中添加效果图展示"
    Write-Host ""
    
    # 询问是否打开浏览器
    $openBrowser = Read-Host "是否在浏览器中打开仓库? (Y/n)"
    if ($openBrowser -ne 'n' -and $openBrowser -ne 'N') {
        gh repo view --web
    }
} else {
    Write-Host ""
    Write-Host "✗ 发布失败!" -ForegroundColor Red
    Write-Host "请检查错误信息或手动执行发布步骤" -ForegroundColor Yellow
}
