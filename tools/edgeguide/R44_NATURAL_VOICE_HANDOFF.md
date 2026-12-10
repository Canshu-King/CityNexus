# R4.4 小路专属音色：自然中文 TTS 实现与验收

基于 R4.3 低延迟分支 ba00334bf3f25bb758dbbddbcbe1ba449a732426，包含 Dot 已验收板载麦克风唤醒版本 13936262a8326b20d0baeaef2d998b91c1abca6d。独立分支 edgeguide/r44-natural-voice。若本机已有更新，优先逐文件移植 R4.4 TTS 改动，勿覆盖本地成果或整分支强制合并。若尚未部署 R4.3，可先仅移植 tts_provider.py、qwen_voice_server.py、voice_audition.py、voice_bridge.py 与必要的 wallet.py / dialogue.py 事件接口；旧固件8kHz U8协议仍兼容。禁止为了换音色重刷PIC。

## 目标与音色

小路是成年年轻旅行伙伴，不是客服、机器人播报员。首选 Serena，中文温暖亲切、自然停顿、正常语速；备选 Vivian（更清亮有活力）。不要夸张卖萌、故作喘气、过度情绪表演，遇到时间风险语气认真。音色固定，不能在每一句话随机切换。问候/进度/风险/正常回答的语气配置见 tts_provider.py STYLE。

上游实际 API 已核对：
- https://github.com/QwenLM/Qwen3-TTS ，README blob 8287bac4e611b907688a74b90a1d39cf7dbeec58，generate_custom_voice(text, language, speaker, instruct 可选)。0.6B-CustomVoice 不支持 instruct，服务端明确不传；1.7B-CustomVoice 支持。优先下载正式发布的 Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice；显存、速度可接受后再评估 1.7B。不要直接装所有模型。
- https://github.com/rany2/edge-tts ，README blob 68e32716dedd8103225d0e92fcf6d73eba917aff。可用 zh-CN-XiaoxiaoNeural 晓晓作为低成本快速试听/备选，需联网且会发送播报文本。必须显式选择且开启网络许可，不得把私人行程偷偷发给在线TTS。
- Windows Huihui 继续作为离线故障回退，真实引擎及回退状态在 UI 工具轨迹显示。其他引擎暂不同时安装。

Qwen 原始音频、Edge MP3 和板端音质并不等价。当前设备只能接收 8kHz U8，先对比新音色在相同板端格式中的改进，后续再决定提高采样率。不得以电脑试听代替真实喇叭验收。

## 已提交实际代码

- tts_provider.py：统一引擎配置、白名单音色、可选网络授权、固定语气策略、局域本机 Qwen HTTP 调用、Edge 音频内存接收、FFmpeg 转换至原 U8 8kHz 单声道、8秒上限、离线回退和真实元数据。
- qwen_voice_server.py：独立本机持久加载 CustomVoice 模型，固定 127.0.0.1:8771，短请求鉴权，无代理/公网服务，不接麦克风，不存录音或私有文本。模型由本地目录加载，CUDA优先，SDPA，避免强制安装 FlashAttention。0.6B 和 1.7B 分别处理指令能力，模型大小与实际配置必须一致。
- voice_bridge.py：原 synthesize() 保持 bytes 接口，新 synthesize_with_info() 返回真实 TTS 元数据。保持旧的物理播放回执。
- wallet.py/dialogue.py/dialogue.html：兼容 R4.3 问候语缓存，缓存成功音色，不永久缓存暂时失败的回退音色；报告实际引擎、音色、合成耗时和回退。改配置后重启服务并重新预加载，不能仍播放旧音色。
- voice_audition.py：四条相同固定中文台词的原始音频及 board.wav A/B样本和时间报告，不自动播放、不访问串口/麦克风。
- test_tts_provider.py：10项新增测试，覆盖授权、格式、长音频拒绝、引擎切换、错误与离线回退。GPT 已提交代码但未运行用户 Windows 的测试、依赖安装或真机试听。

## P0：先保住明日可演示产品

1. 备份当前实机已通过版本及本地环境；先运行现有回归及新增测试：
   python -m unittest discover -s tools/edgeguide -p "test_*.py"
   默认 EDGEGUIDE_TTS_ENGINE=windows，无需下载模型，原语音、K1、板载唤醒、地图、罗盘不得回归。

2. 如用户同意在线 TTS，先尝试 Edge：在已有兼容 Python 环境固定 edge-tts 的实际可用版本，并确认 ffmpeg 可执行文件来自可信发行渠道。在专用临时 shell 配置：
   $env:EDGEGUIDE_TTS_ENGINE="edge"
   $env:EDGEGUIDE_TTS_VOICE="zh-CN-XiaoxiaoNeural"
   $env:EDGEGUIDE_TTS_ALLOW_NETWORK="1"
   $env:EDGEGUIDE_TTS_FALLBACK="none"
   python tools/edgeguide/voice_audition.py --engine edge --voice zh-CN-XiaoxiaoNeural --output "$env:LOCALAPPDATA/CityNexus-EdgeGuide-R44/audition"
   若只授权通用试听文本，绝不将此配置用于实际私有行程。Edge 服务是否可达、是否允许所需用途、声音列表与依赖版本需实测和核对；不把服务失败当成新音色通过。

3. 更推荐本地 Qwen：单独建立 TTS venv（建议官方支持的 Python 3.12，先核对 Windows/PyTorch CUDA兼容），安装官方 qwen-tts 与适配 RTX4060 的 PyTorch、soundfile/numpy。按官方指引下载0.6B CustomVoice至本机目录，固定模型版本/哈希、许可和依赖清单；不提交模型权重。不要改动 CityNexus 的 venv 或破坏已有 SenseVoice 环境。
   生成随机本机服务密钥（仅进程环境，不提交/打印/发给浏览器）：
   $env:EDGEGUIDE_QWEN_KEY = [guid]::NewGuid().ToString("N") + [guid]::NewGuid().ToString("N")
   $env:EDGEGUIDE_QWEN_PORT="8771"
   $env:EDGEGUIDE_TTS_ENGINE="qwen"
   $env:EDGEGUIDE_TTS_VOICE="Serena"
   $env:EDGEGUIDE_TTS_FALLBACK="none"
   由该 shell 启动独立 TTS venv 的 python：
   python tools/edgeguide/qwen_voice_server.py --model-dir <本机已下载的模型目录> --size 0.6b --device cuda:0
   上述路径为占位，须替换实际路径；服务加载成功才算可用。让 CityNexus 进程继承同一密钥/端口的环境变量。若 FFmpeg 不在 PATH，配置 EDGEGUIDE_TTS_FFMPEG 为实际可信 ffmpeg.exe 路径。不要把密钥写入桌面脚本/仓库。Qwen 下载需要网络，但运行设置离线，不下载其他文件；检查实际模型加载无缺件、无显存不足。
   用 CityNexus Python 运行：
   python tools/edgeguide/voice_audition.py --engine qwen --voice Serena --output "$env:LOCALAPPDATA/CityNexus-EdgeGuide-R44/audition"
   python tools/edgeguide/voice_audition.py --engine qwen --voice Vivian --output "$env:LOCALAPPDATA/CityNexus-EdgeGuide-R44/audition"
   同样生成 Windows 样本用于基线。试听脚本严格禁回退，任何失败都要记为失败。

4. 只在实测 Qwen 或已获同意的在线引擎正常后，启用正式播报：EDGEGUIDE_TTS_FALLBACK=windows，保留稳定音色，停止旧8769进程后重启原 Start-R41.ps1。该脚本发现端口已占用会复用旧服务，不能通过仅重新打开页面声称音色已改变。现有静音选择保持，缓存必须重新加载并验证音频校验。用户没有要求自动反复发声；试听/测试由其明确触发或短时受控执行。失败恢复 windows，不需刷板。

## P1：保真与响应速度，必须依据实际对比

电脑原始音频好听但 board.wav 或真实喇叭明显发闷，说明8kHz U8、单声道、功放/喇叭或现有播放增益是瓶颈。可在独立固件候选设计协商音频格式（16kHz/16bit PCM 32KB/s，24kHz/16bit PCM 48KB/s；即使460800 8N1理想46.08KB/s，24k PCM也不可实时裸传，十六进制更不够）。优先使用已通过的高速链路、二进制分块或ADPCM/Opus，重新评估I2S采样率、缓存容量、音量、防削波和PIC业务控制。不能把高采样率字节直接送入旧协议。
目标是保留自然语音而非盲目拉高参数；R4.4未改采样率，也未承诺TTS实时流式输出。若Qwen 0.6B效果好但表达不够，实际评估1.7B CustomVoice的 instruct 和速度；VoiceDesign创作完全独立音色并用合成参考做可复用音色属于后续，须核对模型许可及显存，不采集真人声纹。

## 验收输出

- 同句试听原始音频与board.wav，现场通过真实 MAX98357A 播放，比较 Huihui、Serena/Vivian 或已获授权的晓晓；音色由用户听感选定。未实测不能称好听。
- 实测冷启动、热合成耗时、首声延迟、整轮时间、GPU峰值显存、内存；记录实际引擎/音色/格式及回退状态。缓存命中要与新音色一致，禁止静默回退后标注为Qwen。
- 真实动态路线问答至少两轮，中文地名、时间、数字读音清晰，语义正确，不截断、不伪造结果；模型失败保持字幕和已验收离线备选。
- 不开启电脑麦克风，板载唤醒及PIC K1正常，原手机字幕/地图功能不退化；音频不占用额外COM6进程，不将录音/密钥/私人行程提交仓库。
- 提交准确的代码SHA、模型版本、许可、环境清单、测试结果和未完成项。此次以实际可听的音色改进为先，不能只做长篇调研。
