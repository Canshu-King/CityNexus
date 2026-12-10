# EdgeGuide R3 / R3.1 本机交付

- 软件基线：`88b891d22c401f2b13b3825b4ed8bd042c1310e7`；仅按文件迁入真实行程集成与票夹设计，不合并分叉历史。
- 保留 CityNexus 的行程、计划、登录与预约授权。实验运行版以原 SQLite 的一致性副本启动，不修改原项目数据库。需要用户原有的正常授权才能读取受保护行程。
- 同一个网页入口连接临时票夹与 CityNexus 行程。临时票不会写入 Journey。地图使用 Photon/Valhalla 的 WGS84 查询；DeepSeek 只提取地点和方式。USB 仅凭匹配的 PIC 业务应用回执返回成功。
- Windows 一键入口为 `tools/edgeguide/Start-R3.ps1`。默认软件模式，使用已安装的 CityNexus Python 和 Node 依赖；本机有桌面快捷方式。需在私人热点开放手机访问时加 `-LanAddress` 指定本机热点侧地址。网关和后端服务仍只监听 loopback。确认 ESP 与 PIC 均已部署 R3 后使用 `-Hardware`。旧演示程序、原固件/备份均未覆盖。

| 验收 | 结果 | 证据边界 |
| --- | --- | --- |
| T01 本机 DeepSeek | 当前 BLOCKED | 早先真实请求成功；本轮上游 HTTP 403、code 105、Login expired。限流重试另用受控 429 测试；页面明确提示续登 |
| T02 地点、路线 | PASS | 实际浏览器完成即时地点检索、候选选择、Valhalla 路由；未预置答案 |
| T03 现有 Journey | BLOCKED | 已保留现有登录和真实 API；本次没有取得符合 READY 和有效授权的现成行程，未伪造身份或计划 |
| T04 电脑/手机 | 部分 PASS | 实际桌面浏览器 1280/360/390/430 px 无横溢，关键按钮至少 44 px，软件票夹无 JS 异常；未操作实体手机 |
| T05–T08 PIC | BLOCKED | PIC 烧录器未连接；新候选未烧录。匹配 ACK、过时回执、风险计时、按键等已验证的是同源宿主逻辑，不是实物 |
| T09 构建 | 部分 PASS | TypeScript 检查、Vite 构建、Python USB 单测和 PIC/ESP32 固件编译通过；核心页面返回 200，原账号完整登录流程未验 |
| T10 启动 | 部分 PASS | 在电脑实启一键入口走通地图，尚未通过手机到物理 PIC 的整体验收 |

固件 SHA-256：
- PIC R3 HEX：`B5E593409F80B219B1E0FFE29FF4E63A8735E067AF549DCA4DEBEAFC2C1FC6D8`
- PIC D1 回退 HEX：`5883BE8DF3361E2E684D1977B5DD5A21333CB1E82FBFDC2B5713DCEF4B50DF9F`
- ESP32 R3 app BIN：`E1472974CD6E49720423075297313A05584F99190FCBF1D4CBD2FA30755A0279`
- ESP32 现有现场版回退 app BIN：`927F17376842EE7C828CADA7574F484EA94B6EDF67CAC641BD6DDEA7DA8247A8`，同批保留 boot、partition 和 flash args。

截图、运行数据、凭证及私有访问地址不进仓库。硬件候选采用现有引脚和 PIC 1200 8N1；请勿只烧一端后当作整体验收。
