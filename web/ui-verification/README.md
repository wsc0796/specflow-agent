# iOS 视觉离线验收

本目录只提供确定性本机 mock，不连接数据库、模型或供应商。未知接口明确501失败；运行前测试会检查隔离标识。不得替换成8000代理或真实授权。使用已安装的Google Chrome与现有依赖，不安装字体或浏览器。

从 `web` 目录执行。先确认5377未被其他任务使用；若是本轮正在展示的旧预览，先结束对应预览进程，再运行新构建验收。不要重用不对应本次输出的已有服务。以下命令生成新的独立目录，不会覆盖当前报告中的已验证构建：

```powershell
$iosReviewStamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$env:SPECFLOW_UI_BUILD = "D:/Documents/SpecFlow-Design/ios-20261124/build-$iosReviewStamp"
$env:SPECFLOW_UI_ARTIFACTS = "D:/Documents/SpecFlow-Design/ios-20261124/evidence-$iosReviewStamp"
npm run typecheck
npx vite build --outDir $env:SPECFLOW_UI_BUILD --emptyOutDir false
npx playwright test --config ui-verification/playwright.config.ts
```

测试包括正式构建JS/CSS加载、长名称状态标签、创建/答复/审批各一次、原身份查询、轮询不清草稿与焦点、弹窗Tab循环/Esc返回、375px暗色、弹窗底部滚动、减少动效计算结果。详细页面覆盖截图在本轮报告的外部证据目录。可另运行 `npx vite preview --config ui-verification/vite.config.mjs` 持续打开本地预览；连接时填写非真实演示文本即可。
