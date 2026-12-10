# EdgeGuide R1 / CityNexus 真实业务联动

## 已实现的代码范围

- 保留原有 CityNexus 后端和登录体系，通过现有 getJourney、getTwin、getPlan 读取行程，绝不另造行程。
- 新入口：Revolution 的 Mission 工作台 -> 连接实体终端；路径 /edgeguide/<journey UUID>。
- 网页显示当前活动、下一站、计划时间、服务器计算的最迟出发时间、受保护承诺、已确认计划。
- 本地 USB 网关通过 COM6 / 115200 交换有界 JSON 行。只监听 127.0.0.1，经显式启用的同源 Vite 代理供电脑和手机浏览器访问。
- 网关密钥随机生成，网页内输入；不向串口传递 CityNexus bearer。不要对公网暴露此代理，现场使用可信局域网或私人热点，HTTP 无传输加密。
- D1 诊断固件没有业务协议的证明，所以明确禁止向它发送行程消息。原 PING/信标不算业务同步。
- 目前还没有实测构建与真机端到端通过的证据。固件接入是实际缺口。

## 启动（Windows PowerShell，独立工作树，保留现有本地栈）

1. 按当前本地已验证方法启动 CityNexus 后端，使用既有数据库与有效会话，不重置数据。
2. 安装 pyserial 到指定 Python 环境（若已经安装则跳过）；确保 COM6 仅被一个进程占用。
3. 仓库根目录执行 `python tools/edgeguide/usb_gateway.py --port COM6`，网关会打印一次密钥。
4. 在 frontend 目录设置 `$env:CITYNEXUS_EDGEGUIDE_GATEWAY_PORT="8766"`；若后端不在8000，沿用既有 CITYNEXUS_BACKEND_PORT。执行既有 npm dev 命令；仅在可信私人局域网需要手机访问时，显式绑定到该网卡地址。不要开启公网隧道。
5. 在同一浏览器打开真实已授权的 CityNexus 行程；通过 Mission 入口进入 EdgeGuide。使用原账号正常建立手机会话，禁止手工跨设备复制 bearer。输入网关密钥。
6. `python -m unittest discover -s tools/edgeguide -p "test_*.py"`。前端运行现有 typecheck/build；测试不得把 FakeSerial 当作实物证据。

## USB 协议（ESP32 业务固件待适配）

每条 UTF-8 JSON 一行，以 LF 结束，上限2048字节。所有消息 v=1。与 PIC UART 1200 8N1 二进制协议是两条独立链路。
- ESP32 周期公布 hello（例如每5秒，便于网关晚启动）；firmware 必须准确为 EdgeGuide-CityNexus-R1。发送 hello 后立刻发 status。
- status: seq 非负整数，pic_online / gps_fix 布尔，mode 大写标识，alarm 0..3；有真实有效定位才附 lat/lon。PIC 在线必须来自实际应答而非 ESP32 上电状态；状态每秒更新。
- host sync_journey: id 是请求标识，journey 包含 journey_id、snapshot_at、projection_status READY、current_activity_id、next_activity_id、next_start_at、must_depart_by、next_commitment_start；缺失可为空，不得编造。所有时间有时区。长 UUID 与时间文本不直接塞进 PIC；ESP32 应映射到紧凑二进制数据（映射表和时间基准待确认）。
- ESP32 必须在 PIC 真正接受并应用相应行程状态后，才发 ack {v:1,type:"ack",id:原请求id,ok:true}。PIC 不支持、超时、CRC不符、EEPROM或状态写入失败时返回 ok:false。禁止收到 USB 数据就伪造成功回执。
- event: id 唯一，action 仅 NEXT / NEARBY / REPLAN / CONFIRM / DISRUPTION / CANCEL。NEXT 刷新真实行程；其他请求当前展示业务意图并引回原 CityNexus 行程页面，由用户在已有授权流程中处理，不自动修改任何预约。

## 需要本地补齐的输入（先读源码，勿盲刷）

当前实物为 D1 / PIC 1200；已验证 6/6 PONG，手机局域网网页可达。当前实际运行的 D1 和 PIC 的 main.c、协议头文件及构建说明不在该 GitHub 分支，无法根据旧 V7 记录证明新的业务指令有效。请提交/回传准确源码、当前固件哈希、引脚资源表以及 PIC 现有命令处理器实现，供主开发方编写业务固件。保留当前可工作的 HEX/BIN。实际业务通过标准是：网页选真实行程 -> PIC 接收后按本地规则显示/提醒 -> 断开网关后仍可继续提醒 -> 重新连接；仅看 PONG 或串口日志不算通过。
