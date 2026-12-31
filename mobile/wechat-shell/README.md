# 新平台微信小程序薄壳

在微信开发者工具中导入**当前目录** `mobile/wechat-shell`，不是旧岐元笔记小程序目录。页面仅使用web-view打开 <https://care.ican.vip/care>，机构和档案参数按UUID白名单组装，不接受任意外链或令牌参数。

将 `project.config.example.json` 复制为 `project.config.json`，在本机填写有权限的小程序AppID，然后使用对应微信账号登录开发者工具。`project.config.json` 和 `project.private.config.json` 不提交Git；它们不是通用产品代码。

```powershell
Copy-Item project.config.example.json project.config.json
```

需要在小程序后台维护业务域名、站点验证和发布版本。web-view使用当前网页，后续网页更新不需要复制业务前端到薄壳；登录态由网页体系维护，不能假设微信身份自动等于专业账号。

此前用户真机已确认能打开新版登录/工作台；2026-12-09验证的是手机尺寸网页，未重新做薄壳完整真机验收。后续应验证短信登录、机构切换、长文本流式、文件/相机、键盘遮挡、返回恢复和专家反馈。
