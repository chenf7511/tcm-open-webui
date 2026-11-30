# 浏览器操作记录

均使用新开的隔离浏览器、合成账号和合成文件。截图属于本轮测试，不是官方宣传图。

| 平台 | 实际操作 | 结果 | 截图 |
| --- | --- | --- | --- |
| Open WebUI | 从登录页进入，输入编号和日期，发送真实模型请求 | 正确复述 | [桌面对话](screenshots/openwebui-desktop-chat.png) |
| Open WebUI | 在同一会话追问编号，再刷新 | 原对话和追问结果保留 | [手机宽度](screenshots/openwebui-mobile.png) |
| Open WebUI | 通过文件输入上传 PDF，提问并查看引用 | 日期、校验码及来源显示 | [PDF 回答](screenshots/openwebui-pdf-answer.png) |
| Open WebUI | 通过公网 HTTPS 登录普通用户，进入共享资料文件夹 | 可查看授权的会话入口 | [手机共享文件夹](screenshots/openwebui-public-shared.png) |
| Open WebUI | 在手机宽度发送 12 秒受控请求，立即刷新页面 | 后台继续完成，结果可见 | [刷新期间生成](screenshots/openwebui-refresh-during-generation.png) |
| LibreChat | 通过公网 HTTPS 从登录页进入，发送编号和日期 | 正确复述 | [桌面对话](screenshots/librechat-desktop-chat.png) |
| LibreChat | 手机宽度继续同一会话并刷新 | 正确返回原编号，记录保留 | [手机追问](screenshots/librechat-mobile-followup.png) |

桌面主要检查宽度为 1280px，手机宽度为 390px；两平台手机页面的 `document.documentElement.scrollWidth` 与视口宽度均为 390。没有做真机、软键盘、相机权限、弱网、微信内置浏览器、PWA 安装及离线缓存验收。

容器重启测试期间出现短暂 WebSocket 或 502 日志，已经与主动重启时间对照；重载后恢复。不能据此声称零停机或没有任何控制台警告。截图中的输出来自合成测试，长正文、慢响应和故障夹具都明确使用 `eval-*` 模型名。
