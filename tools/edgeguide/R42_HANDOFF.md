# R4.2 GPT 开发底座：直接接手，不重新调研

基于 Dot 实际 R4.1 分支提交 9a8bcd3d006856ebe64c63c24ece3d610609614c（小路双麦克风唤醒）。独立分支 edgeguide/r42-gpt-foundation。不要覆盖 Dot 更新中的 feat/edgeguide-voice-r41；先看差异并按提交/文件移植。默认主分支不改。

## 已提供的代码

1. serial_lines.py + test_serial_lines.py：保留 pyserial readline 超时截断的半行，完整 LF 才解析，超长帧丢弃到下一 LF，重连清空；r41_device.py 已实际接入。旧版 768B 原始录音块变成约 1KB base64 JSON，115200 下整帧接近 .1s 读取超时，因此旧代码有潜在丢半帧风险。这是源码发现的风险，不是已经复现的故障。
2. r41_device.py：USB 波特率显式选择 EDGEGUIDE_R42_USB_BAUD（默认115200；230400/460800/921600 仅配套固件实测后采用），记录采音准备、下载和总耗时、真实字节与块数。dialogue.py / wallet.py / dialogue.html 已接入 AUDIO_TIMING 事件，真实显示回传耗时。
3. journey_voice.py + test_journey_voice.py：只读真实 CityNexus Journey / Twin / active Plan / 现有 Replans。真实服务器认证、校验行程/计划/游标及投影状态，取两次 Twin 防止计划切换。可回答下一站、当前活动、最迟出发、重要预约及已经通过保护约束的重规划建议；不编造时间、不修改预约、不创建或接受重规划。当前活动游标为空时只称首项为即将开始，不能说用户正在该活动。
4. dialogue.py：新增可选 journey_read(owner, question) 回调，读取到结果时真实记录 CityNexus 工具事件和快照证据，然后走原有动态 TTS。未绑定时保留临时路线原行为。回调及适配器已写好，**真实浏览器登录授权到语音会话的绑定尚未实现**，不要报告已通过。另清理新对话中的旧地点选择。
5. sdkconfig.r42-usb460800：独立候选 ESP32 UART0 460800 配置，未改变原 sdkconfig.defaults、PIC UART1 或引脚。

## 第一优先：真实 Journey 绑定及真实 Agent

R4.1 wallet.py 的 setup_dialogue 已构造 Dialogue，当前在独立 8769 的临时会话 cookie 下运行。这个 cookie 不是 CityNexus 用户认证。原 React 页面使用 frontend/src/lib/travelerSession.ts 的 readTravelerBearer() / subscribeTravelerBearer()，原 API 实际 GET 路径见 frontend/src/api/citynexus.ts。

建议用本机同源方案：原 CityNexus 已登录页面通过现有 Vite walletProxy 显式将当前授权行程绑定至语音票夹；只接受明确配置的 loopback origin，手机使用 ADB reverse 到同一服务，保持现有安全边界。先解决 8769 Host/Origin 检查与 Vite 代理端口差异，不能粗暴删除校验或开任意 CORS。用户主动点击绑定，使用现有 Authorization bearer，经原 CityNexus API 验证权限；禁止在 URL、日志、GitHub、浏览器跨设备复制中暴露凭证。若后端支持专用短期会话授权，优先采用。否则本机内存最小权限短租约（例如120秒），授权页同源心跳续租，注销、行程切换、绑定替换、页面关闭或租约过期时撤销并停止旧会话。对私有 Journey 字幕/事件查询也验证同一登录身份，禁止仅凭临时 cookie 访问；正在运行的语音回合在授权失效后不可继续播报旧私有数据。不要为联调关闭原鉴权，不直接访问 SQLite。

回调形式（示意，不是让用户粘贴密钥）：

```python
from journey_voice import JourneyReadClient, JourneyUnavailable
client = JourneyReadClient(port=actual_backend_port)
def journey_read(owner, question):
    binding = authorized_binding_for(owner)  # 由上述安全绑定实现提供
    if binding is None:
        return None
    return client.answer(binding.bearer, binding.journey_id, question)
# 在 setup_dialogue() 构造 Dialogue 时传 journey_read=journey_read。
```

先以真实已授权 READY Journey 验证只读问答，例如“下一站是什么”“最迟什么时候出发”“我有哪些重要预约”“查看重规划方案”。接口读失败、登录失效、计划切换、快照不 READY 时明确失败。再用原 CityNexus 已有 Agent/Guardian 申请和确认界面继续真正生成重规划建议。read-only adapter 只读取现有建议，绝不是生成新方案的实现；生成/接受需要核对真实 API 和原授权门，严禁编造事件或直接调用 accept。已有临时票夹路线独立保留。

## 第二优先：语音提速

已知 3秒录音约17秒（包含导出）；4秒录音16kHz s16le共128000B，base64理论约170667B，115200 8N1 单方向理想仅11520B/s，录音结束后回传至少约14.8秒，不含块请求/JSON开销。460800理想约46080B/s，同样载荷理论至少3.7秒；全回合仍需加录音、STT、Agent、TTS、播放。请不要承诺实际速度。

先用原115200固件跑回归：确认 AUDIO_TIMING 事件真实显示；至少测3轮同长录音，不保存原始音频，仅报告时间、字节、块数、失败数。然后才构建独立 ESP32 候选（不重刷 PIC，不修改 GPIO/电源，不触碰已验证的1200 UART1）。在 ESP-IDF 5.5 实际项目目录使用新 SDKCONFIG 与 build 目录；例如 SDKCONFIG_DEFAULTS 同时包含 sdkconfig.defaults 和 sdkconfig.r42-usb460800，明确检查最终 SDKCONFIG 的 CONFIG_ESP_CONSOLE_UART_BAUDRATE=460800。若默认配置覆盖或不生效，以 menuconfig/实际生成配置为准。备份旧 app/flash args；确认用户许可和回退方案后仅更新 ESP32 app。PC 侧停止旧服务后，设置 $env:EDGEGUIDE_R42_USB_BAUD="460800" 再启动 Start-R41.ps1；ROM boot 日志仍可能以115200输出，不当作业务失败。

确认 get_capabilities、PIC唤醒、完整录音、动态播报、罗盘和风险提醒均正常。没有完整匹配回执不能算成功。失败恢复旧 app，清除环境变量，恢复115200，不在现场盲扫波特率/反复刷板。若460800仍不稳定，保留旧版本，另评估低带宽 ADPCM/Opus，不先引入庞大依赖。当前十六进制播放编码也占用2倍负载，后续用明确双方协商的有界分块协议优化。

## 第三优先：最少本地验收

在仓库根目录运行：
python -m unittest discover -s tools/edgeguide -p "test_*.py"

新增测试覆盖半行、溢出、重连、游标、版本变化、权限边界的路径约束、时间基准和预约保护过滤。GPT 已提交代码与测试，但没有在用户 Windows 本机运行这些测试、编译或烧录；由 Dot/Codex 实跑并报告。优先检查实际接口返回形状与适配器是否一致。验收顺序：真实已授权行程问答 → 真实语音输入输出及字幕 → USB 加速对比 → 手机实际连接 → 罗盘校准/GPS。仅需用户配合不可自动化的实体操作。

保留 R4.1 已有“小路”、K1 唤醒、地点消歧和票夹功能，不要重新做现有轮询或伪造成功。最终在独立分支报告确切 SHA、测试结果、剩余阻塞，严禁直接合并主分支。
