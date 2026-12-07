# 抖音数字人直播自部署方案（Google AI Pro 全云端版）

本方案专为 **本地电脑配置较差 + 拥有 Google AI Pro 会员** 的场景设计：
- **云端渲染（0 额外显卡费）**：利用 Google AI Pro 自带的 **Google Colab L4（22GB GPU）** 运行开源数字人引擎 `LiveTalking`（支持 `Wav2Lip` / `MuseTalk`）。
- **云端大脑（用每月 $10 额度）**：利用 Google AI Pro 附带的每月 **$10 Google Cloud / GenAI 开发者额度** 调用 `Gemini 2.5 Flash` 回复弹幕（无 Key 时自动切换本地规则兜底）。
- **云端造形象（可选）**：利用 Google AI Pro 的 **Google Flow** 生成专属虚拟主播底片视频，无需真人出镜。
- **本地零算力压力**：支持把 `LiveTalking` 和本项目的 **抖音中控台** 全部运行在 Colab 云端，通过 `cloudflared` 暴露公网 HTTPS 地址，本地老电脑只需打开浏览器即可操作。

---

## 目录结构

```text
douyin-digital-human/
├── colab/
│   └── LiveTalking_Douyin_OneClick.ipynb   # Google Colab L4 一键部署 Notebook
├── controller/
│   ├── app.py                              # FastAPI 中控主服务 + WebSocket 实时日志
│   ├── compliance.py                       # 抖音违禁词/极限词自动替换 + 用户刷屏冷却
│   ├── livetalking_client.py               # LiveTalking /human & /is_speaking 异步客户端
│   ├── llm_brain.py                        # Gemini API 对话大脑 + 本地零延迟兜底
│   ├── script_scheduler.py                 # 循环口播 + 弹幕高优插队 + 真人紧急接管调度器
│   ├── douyin_listener.py                  # 抖音弹幕 WebSocket 转发器适配层 + 模拟器
│   └── static/index.html                   # 轻量暗色 Web 直播中控台
├── data/scripts_sample.json                # 抖音合规示例话术库
├── scripts/                                # 一键启动与视频底片预处理脚本
└── tests/                                  # 完整 pytest 自动化测试套件
```

---

## 快速上手：从 0 到 1 在抖音开播

### 第 1 步：领取 Google AI Pro 现有权益
1. **Colab L4 GPU**：使用你的 Google AI Pro 账号打开 [Google Colab](https://colab.research.google.com/)，右上角「更改运行时类型」选择 **L4 GPU**。
2. **Gemini API Key（用每月 $10 额度）**：
   - 登录 [Google Developer Program](https://developers.google.com/program) 绑定 Google AI Pro 账号，领取每月 $10 GenAI/Cloud 额度。
   - 前往 [Google AI Studio](https://aistudio.google.com/apikey) 创建一个 API Key。
3. **准备主播形象底片（二选一）**：
   - 自己用手机录一段 1~3 分钟光线均匀、正面自然眨眼闭嘴的视频；
   - 或用 Google AI Pro 里的 **Google Flow** 生成一段固定镜头、自然呼吸眨眼的虚拟主播视频。

---

### 第 2 步：在 Google Colab 一键部署数字人引擎
1. 将 `colab/LiveTalking_Douyin_OneClick.ipynb` 上传到 Google Colab（或直接从 GitHub 打开）。
2. 在 Colab 菜单栏选择：**代码执行程序 → 更改运行时类型 → L4 GPU**。
3. 按顺序运行 Notebook 中的 6 个单元格：
   - **Cell 1**：检测 L4 GPU 并挂载 Google Drive（模型权重存进 Drive，下次重启免重下）。
   - **Cell 2**：安装 `ffmpeg`、`cloudflared` 并拉取 `lipku/LiveTalking`。
   - **Cell 3**：下载预训练权重（默认先装 `wav2lip256` 保证 5 分钟内跑通；进阶可切 `musetalk`）。
   - **Cell 4**：配置参数（选择免费 `edgetts` 或豆包/阿里 TTS，填入你的 `GEMINI_API_KEY`）。
   - **Cell 5**：启动 `LiveTalking` + `cloudflared` 公网隧道，**记下打印出来的两个公网 URL**：
     - 数字人预览/形象上传页：`https://xxxx.trycloudflare.com/index.html`（上传自己视频在 `/avatar.html`）
     - 中控台地址：`https://yyyy.trycloudflare.com/`（如选择也在 Colab 启动中控台）
   - **Cell 6**：一键发送测试文本，确认数字人实时开口说话。

> **如何本地单独运行中控台（极低配置电脑也可跑）？**
> - macOS / Linux：`bash scripts/start_controller.sh`
> - Windows：双击 `scripts/start_controller.bat`
> - 浏览器打开 `http://127.0.0.1:8090`，在右侧「云端连接配置」填入 Colab 打印的 `LiveTalking 公网地址`，取消勾选「Mock 模拟模式」并保存即可联动。

---

### 第 3 步：接入抖音开播（适配低配电脑）

抖音目前对个人/普通带货账号通常要求通过官方 **抖音直播伴侣** 开播：

- **方案 1（本地电脑能勉强打开抖音直播伴侣）**：
  1. 在抖音直播伴侣里添加「浏览器源」或「窗口采集」，指向 Colab 的数字人播放页 `https://xxxx.trycloudflare.com/index.html`（点击 `Start Connection` 播放画面，裁剪掉按钮区域）。
  2. 在直播伴侣中叠加背景图、商品贴片和**动态实时时钟**（防录播风控）。
- **方案 2（本地电脑连抖音直播伴侣都带不动）**：
  - 租一台按月/按小时计费的 **Windows 云电脑**（如阿里云无影 / 腾讯云电脑，几十元/月），在云电脑里挂「抖音直播伴侣」采集 Colab 的数字人网页画面即可，你本地电脑只需开浏览器操作中控台。
- **方案 3（如果你已开通抖音 RTMP 推流权限）**：
  - 直接在 Colab 启动命令里把 `--transport` 改为 `rtmp --push_url "你的抖音RTMP推流地址"`，全程云端直推，完全不需要直播伴侣。

---

### 第 4 步：接入抖音实时弹幕（自动互动）
中控台提供两种弹幕接入方式：
1. **WebSocket 桥接**：运行任意开源抖音弹幕转发器（如 `DouyinLiveWebFetcher` 等），把它的 WebSocket 地址（例如 `ws://127.0.0.1:8888`）填进中控台配置即可自动监听公屏评论、入场与礼物。
2. **HTTP Webhook 推送**：任何脚本都可以直接向 `POST /api/danmaku` 发送 JSON：
   ```json
   {"user": "观众昵称", "text": "一号链接多少钱？", "event_type": "chat"}
   ```

---

## 抖音防封号与合规 Checklist（务必遵守）

1. **必须开启 AI 生成声明**：在抖音开播设置中勾选「虚拟主播 / AI 生成内容」标识，避免被平台直接判违规断播。
2. **避免纯静态录播特征**：
   - 中控台已内置**随机话术间隔抖动**、**弹幕实时插队回复**和**违禁极限词自动替换**；
   - 画面上建议放一个**实时滚动时钟或动态倒计时**。
3. **随时真人接管**：遇到平台弹窗人脸核验或复杂售后问题时，通过中控台「真人紧急插话」或直接切回真人麦克风接管。
4. **Colab 时长提醒**：Colab L4 适合**前期验证与每天 1~4 小时试播**；如果跑出稳定收益需要 24 小时满播，只需把这套完全相同的代码迁移到长期 GPU 服务器（如 3090/4090 主机或按月租卡）即可无缝切换。
