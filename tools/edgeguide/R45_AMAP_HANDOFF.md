# R4.5 小路 × CityNexus 高德地图：实施与验收

基线：Dot 的板载 INMP441 唤醒提交 13936262a8326b20d0baeaef2d998b91c1abca6d。
独立分支：edgeguide/r45-amap-integration。本轮仅处理地图与位置业务，不修改 ESP32、PIC、罗盘引脚或串口协议。若本机已实施 R4.2/R4.3/R4.4，选择性移植本轮差异，特别是 wallet.py、dialogue.py、dialogue.html、voice_bridge.py 和 Start-R41.ps1；不可用 R4.1 基线文件整体覆盖已完成的语音缓存、TTS 或其他本机成果。保留现有真实 Journey 联动，临时票夹仍不写入原 Journey。

## 已完成代码

- 复用 backend/app/integrations/china/amap_provider.py 的 AmapClient。步行与驾车共用严格的路线解析，不对缺失时间、距离或不连续几何编造默认值；新增读取真实步行/驾车指引。公交复用原 transit 方法，使用高德返回的城市电话代码（例如022），不能混用六位行政区代码。
- tools/edgeguide/amap_wallet.py：高德地点搜索、同城校验、附近POI、步行/驾车/公共交通。服务端明确选定查询城市；串行请求、0.4秒最小请求启动间隔，区分无密钥、无权限、配额、限流、路线不可用，不自动切换到另一供应商。GPS/浏览器WGS84转GCJ02一次，高德原生地点不重复转换；有完整可靠几何时输出WGS84 LineString，否则不画虚假直线。
- wallet.py：明确选择 amap 或 global，默认 global 兼容旧行为；高德模式必须明确设置城市。地点凭证按原有会话绑定，定位必须用户主动授权，在本机内存中仅120秒内可使用，可撤销，附近查询返回前重新检查该定位是否仍有效。地图服务只接收所需查询词及坐标，不把定位自动交给模型。
- dialogue.py / deepseek_intent.py：识别明确的公交/地铁需求和附近景点、餐厅、咖啡店、厕所、站点、酒店问题；语音工具事件真实标明高德，不再写死 Photon/Valhalla；地点不确定仍需确认，附近结果只显示真实返回的前三个地点与地址/营业信息（如有），不虚构距离、排名或营业状态。
- wallet.html / dialogue.html：显示实际配置城市和路线数据来源，公交选项、真实路线指引及附近结果；语音页增加主动定位/撤销按钮。配置存在不等于成功调用。此版输出路线几何供下一步绘制，未实现完整导航地图渲染或GPS/罗盘联合转向。
- voice_bridge.py：公交播报不再误称驾车。Start-R41.ps1：可显式指定地图供应商和城市，阻止误复用配置不同的旧8769服务。
- amap_probe.py：本机真实高德密钥探测，只用明确选择的公开地点；返回状态、实际耗时、距离、路线可用性，不打印密钥。同名候选必须先确认，探测不自动猜。
- test_amap_wallet.py：14项确定性测试（MockTransport和假客户端仅用于软件回归）。尚未在用户本机执行。

## P0：复用真实密钥

CityNexus 原配置是 CITYNEXUS_AMAP_WEB_KEY，兼容旧名 AMAP_WEB_KEY。原项目 2026-10-23 的 trial/results/20261022_v3_human_chrome/amap-burst-infocode-1.txt 已记录真实成功和10021限流。历史成功不能证明今天仍有效。

先检查 D:\moodle\CityNexus 已有后端启动配置、进程环境或原本的安全密钥注入方式。仅报告是否存在，不打印、不复制到聊天、GitHub、浏览器、命令行参数或固件，不扫描无关账号。没有权限/密钥确实过期时明确阻塞；不要自行申请新密钥或伪造结果。

在实际 CityNexus 根目录用原 Python 环境执行（路径按本机实际位置调整）：

```powershell
$env:PYTHONPATH = (Join-Path (Get-Location) 'backend')
& .\.venv\Scripts\python.exe -m unittest discover -s tools/edgeguide -p "test_*.py"
& .\.venv\Scripts\python.exe tools/edgeguide/amap_probe.py --city "天津市" --origin "天津站" --destination "津湾广场" --mode walk
```

天津市和两个地名是公开测试用例，不代表用户当前位置；可改用老师现场指定的城市和公开地点。若返回 NEEDS_DECISION，保留候选并在票夹中实际选择，不把测试代码改成盲选第一项。随后针对明确同城两点实际验证步行、驾车和公交；控制调用频率，遵循高德服务权限，不重试轰炸。只有真实 provider PASS 才能说密钥今天可用。

## P1：接入当前小路

停止已确认属于 EdgeGuide 的旧8769服务（不要误杀其他进程），保留当前已验收参数、模型配置和TTS配置，在同一安全环境下重启：

```powershell
& .\tools\edgeguide\Start-R41.ps1 -DeviceFirmware -NewPic -MapProvider amap -AmapCity "天津市"
```

以上 -NewPic 仅用于已烧录并验收过的PIC；原本有其他必需参数则保留，是否静音按现有设置选择。原板载麦克风、K1、实体喇叭均保持；不需重刷板，不开启电脑麦克风。若缺密钥，明确失败，不自动使用 Photon。海外测试单独以 -MapProvider global 重启。城市由本机显式配置，P0不自动推断或切换城市。城市输入要与用户目标一致；UI显示查询城市。

打开 http://127.0.0.1:8769/edgeguide-wallet/dialog 和路线票夹。真实手机通过已有ADB reverse同一端口，前端定位功能只接受现有本机loopback Host/Origin；若手机浏览器不提供定位权限/准确结果，不将电脑位置或假坐标当作手机GPS。不要解除既有鉴权或开放公网代理。

## 真机验收

1. 文本/实体麦克风询问同城两处公开地点的路线，真实高德返回候选并确认；播报、字幕、路线来源和工具耗时一致。检查步行、驾车、公交实际数据。公交当前仅即时估算，若指定未来抵达时刻明确提示未支持；公交需要确认同一城市两处高德POI，不能直接将未知城市的浏览器坐标当公交起点。步行/驾车的最迟出发仍是按当前耗时估算。
2. 在语音页用户主动授权一次真实定位后，问“附近有什么好玩的”“附近哪里有咖啡店”。实际高德周边调用，手机显示真实返回地点、地址，未返回距离就不宣称远近；撤销或120秒后再查询必须明确要求重新定位。验证另一会话不能使用该位置。不保存录音、不上传无关音频和精确位置日志。
3. 真机使用原板载 INMP441 / MAX98357A，保持“你好小路”和K1；用电脑扬声器作为受控试音源时仍由板载麦克风采音，不开启电脑麦克风。检验真实路线的动态语音与TTS实际引擎。不能只播放预录问答。
4. 高德密钥错误、10021限流、配额不足、服务网络失败都要显示真实失败，禁止报告假成功。原海外查询仍可显式运行，不隐式降级。
5. 跑全套现有回归及新增测试，特别关注原 backend/tests/test_goal_amap.py、test_qoder_amap_rate_limit_r1.py、test_qoder_amap_transit_provider_r1.py、test_issue49_amap_transit_geometry.py，确认共享高德客户端改动没有破坏 CityNexus。
6. 报告真实代码SHA、每项 PASS/FAIL/BLOCKED/NOT RUN，当前查询城市、API实际结果与耗时、手机/实物证据。位置、密钥、会话凭证不得提交。

后续：将R4.2真实Journey绑定、Guardian承诺保护、R4.3低延迟、R4.4自然语音与R4.5地图适配器整合。再验证板载ATGM336H实际定位质量及QMC5883P校准/磁偏角；使用真实下一路段和新鲜位置计算转向，不能只用目标点直线指路。当前没有完成实时导航、预约改签或自动重规划。GPT已提交实现和测试，真实密钥、网络、软件回归与硬件验收均由Dot本机完成。
