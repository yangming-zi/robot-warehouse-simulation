# GitHub Pages 设置指南

## 方法1: 通过GitHub网页界面启用 (推荐 - 最简单)

### 步骤:

1. **访问仓库设置页面**
   ```
   https://github.com/yangming-zi/robot-warehouse-simulation/settings/pages
   ```

2. **配置Pages**
   - **Source (源)**: 选择 `Deploy from a branch`
   - **Branch (分支)**: 选择 `gh-pages` 分支
   - **文件夹**: 选择 `/ (root)`
   - 点击 **Save** 按钮

3. **等待部署完成**
   - 通常需要1-2分钟
   - 刷新页面后会显示: "Your site is live at https://yangming-zi.github.io/robot-warehouse-simulation/"

4. **访问你的3D展示页面**
   ```
   https://yangming-zi.github.io/robot-warehouse-simulation/
   ```

---

## 方法2: 推送gh-pages分支 (当前已准备好)

如果网络稳定后,可以尝试推送:

```bash
cd d:\机器人工作场景
git checkout gh-pages
git push -u origin gh-pages
```

**已创建的文件:**
- ✅ `index.html` - 漂亮的主页,包含所有3D场景链接
- ✅ `gh-pages` 分支已创建并提交

**如果推送失败,可以尝试:**

```bash
# 方案A: 使用GitHub CLI
gh repo view --web
# 然后在网页上手动启用Pages

# 方案B: 检查网络代理
git config --global http.proxy http://127.0.0.1:你的代理端口
git push -u origin gh-pages
git config --global --unset http.proxy
```

---

## 方法3: 直接在GitHub网页上创建 (备用)

1. 在GitHub仓库中点击 "Create new file"
2. 文件名输入: `index.html`
3. 粘贴 `d:\机器人工作场景\index.html` 的内容
4. Commit changes
5. 在Settings → Pages启用Pages

---

## GitHub Pages 主页功能

创建的主页包含:

### 🎯 核心功能
- **四个3D场景入口**
  - 三层仓库场景
  - 工厂园区场景(三建筑)
  - 工厂园区平铺视图
  - 订单驱动场景

### ✨ 页面特色
- 现代化响应式设计
- 渐变色背景
- 卡片式布局
- 交互操作说明
- 系统特性展示
- 效果图展廊
- 直接链接到GitHub仓库

### 📱 响应式支持
- 桌面端完美展示
- 移动端自适应布局
- 平板设备优化

---

## 预期URL

设置完成后,你的3D展示页面将在以下地址可访问:

**主页:** https://yangming-zi.github.io/robot-warehouse-simulation/

**3D场景直达链接:**
- 三层仓库: https://yangming-zi.github.io/robot-warehouse-simulation/output/warehouse_3d.html
- 工厂园区: https://yangming-zi.github.io/robot-warehouse-simulation/output/campus_3d.html
- 平铺视图: https://yangming-zi.github.io/robot-warehouse-simulation/output/campus_3d_flat.html
- 订单驱动: https://yangming-zi.github.io/robot-warehouse-simulation/output/campus_3d_orders.html

---

## 验证设置

设置完成后,在浏览器中访问主页,应该能看到:
1. ✅ 精美的渐变色背景
2. ✅ 四个3D场景卡片
3. ✅ 系统特性介绍
4. ✅ 效果图展示
5. ✅ 点击场景卡片可以打开3D页面

---

## 故障排除

### 问题1: 页面404
- 确认gh-pages分支已推送
- 检查Settings → Pages是否正确配置
- 等待2-5分钟让GitHub完成部署

### 问题2: 3D页面无法加载
- 确认output目录中的HTML文件已存在
- 检查浏览器控制台是否有错误
- 尝试直接访问3D页面URL

### 问题3: 图片无法显示
- 确认output目录中的图片文件已推送
- 检查图片路径是否正确(相对路径)

---

## 当前状态

✅ index.html 已创建
✅ gh-pages 分支已创建
✅ 本地已提交
⏳ 等待推送到GitHub (网络问题)

**下一步:** 访问 https://github.com/yangming-zi/robot-warehouse-simulation/settings/pages 手动启用Pages
