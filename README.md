<div align="center">
  <img src="./frontend/public/favicon.svg" alt="" width="64" height="64">
</div>

<div align="center">

# ChatGPT-Mirror — Docker 自建 ChatGPT 镜像站

ChatGPT Mirror 是面向个人学习和研究的 ChatGPT 网页反代的镜像站。本项目可以在同一个管理后台管理多个 ChatGPT 账号和号池，并按镜像站用户隔离对话、项目和 Library（资料库）文件。

**[Docker 部署教程](#使用-docker-compose-自建-chatgpt-镜像站)** · [界面截图与演示](#界面截图与演示) · [账号与号池管理](#chatgpt-账号与号池管理) · [English](./README.en.md) · [使用演示站点的免费账号进行体验](https://gpt.mirror-demo.top/)


</div>

## 核心功能

| 功能 | 说明 |
| --- | --- |
| **多用户与号池管理** | 将上游 ChatGPT 账号分组，为镜像站用户分配号池，在后台管理账号凭据状态与代理节点。 |
| **对话、项目和文件隔离** | 按镜像站用户保存记录，Library 文件的列表、搜索、预览、下载和删除均检查归属。 |
| **账号额度与健康检测** | 查看剩余额度、账号繁忙程度、模型详情和登录次数，定时检测账号并通过 SMTP 接收凭据失效通知。 |
| **账号自动连接与更新** | 通过后台内嵌认证页面登录 ChatGPT，自动导入账号凭据并管理 Token 更新。自动化链接需要 `curl-impersonate` 模式。 |
| **访问控制与日志** | 管理上游设置与 Dot 的访问权限，查看用量和登录失败记录，显示登录冷却倒计时。 |
| **中英文与深浅色主题** | 登录页和管理后台均支持切换中文、英文、浅色和深色模式。 |
| **第三方模型添加** | 管理员可以在使用镜像站过程中加入新的模型，**与镜像站上游互相兼容**。 |
| **换号继续聊** | 用户可以换账号后继续聊天,数据不变 |

## 使用 Docker Compose 自建 ChatGPT 镜像站

准备 Docker Engine、Docker Compose v2 和 AMD64 或 ARM64 设备。公网部署请使用 HTTPS 域名。

[局域网 HTTP](#本机与局域网-http-访问) · [HTTPS 反向代理](#nginx-和-cloudflare-配置-https-反向代理) · [升级与保留数据](#更新-chatgpt-mirror-并保留数据) · [容器状态与日志](#查看容器状态和日志)

### 1. 获取部署文件

```bash
git clone https://github.com/Jasa-Chi-Ray/chatgpt-mirror.git
cd chatgpt-mirror
cp .env.example .env
```

[Docker Compose 配置](./docker-compose.yml)从云端拉取三个预构建镜像，Docker 会自动选择对应的 CPU 架构。网关和 Cloudflare 辅助组件暂未公开。

| 服务 | Docker 镜像 |
| --- | --- |
| 网关与管理前端 | `lisa666520/chatgpt-mirror:latest` |
| 管理后端 | `lisa666520/chatgpt-mirror:backend` |
| Cloudflare 辅助 | `lisa666520/chatgpt-mirror:cfbypass` |

### 2. 配置管理员和服务密钥

参照[环境变量模板](./.env.example)编辑 `.env`。设置管理员强密码，并为三个密钥分别生成独立的随机值。更新现有部署时，沿用原来的值。

```dotenv
ADMIN_USERNAME=admin
ADMIN_PASSWORD=请替换为管理员强密码
GATEWAY_ADMIN_SECRET=请替换为独立随机密钥
DJANGO_SECRET_KEY=请替换为独立随机密钥
CREDENTIAL_ENCRYPTION_KEY=请替换为至少32个字符的独立随机密钥
```

生成三个密钥时，分别执行一次 `openssl rand -hex 32`。

### 3. 启动容器

```bash
docker compose config --quiet
docker compose pull
docker compose up -d
docker compose ps
```

网关默认监听 `0.0.0.0:40002`。示例配置用于公网 HTTPS 部署；配置好[反向代理](#nginx-和-cloudflare-配置-https-反向代理)后，通过你的 HTTPS 域名访问镜像站，管理后台路径为 `/admin/`。本机或局域网 HTTP 测试请按下节启用对应模式。

### 本机与局域网 HTTP 访问

需要本机或局域网 HTTP 访问时，在 `.env` 中启用以下配置。

```dotenv
BIND_ADDRESS=0.0.0.0
LOCAL_NETWORK_ACCESS=enable
```

此模式放宽 Host、Origin 和 Referer 校验，并为 HTTP 访问取消 Cookie 的 Secure 标记。CSRF Token 和登录鉴权仍然生效。局域网设备可打开类似 `http://192.168.x.x:40002/` 的地址。

### NGINX 和 Cloudflare 配置 HTTPS 反向代理

把 `example.com` 替换为你的域名，并将反向代理转发到网关的 `40002` 端口。Django 和 Cloudflare 辅助组件通过 Docker 容器网络通信。

```dotenv
LOCAL_NETWORK_ACCESS=disable
DJANGO_ALLOW_ALL_ORIGINS=disable
DJANGO_ALLOWED_HOSTS=example.com,django,localhost,127.0.0.1
DJANGO_CSRF_TRUSTED_ORIGINS=https://example.com
DJANGO_SESSION_COOKIE_SECURE=true
DJANGO_CSRF_COOKIE_SECURE=true
COOKIE_SECURE=true
```

开启 WebSocket 支持，并为流式回答关闭代理缓冲。使用 NGINX Proxy Manager 时，在界面开启 WebSocket 支持，再按需在 **Advanced** 中添加以下配置。

```nginx
proxy_buffering off;
proxy_read_timeout 300s;
proxy_buffer_size 128k;
proxy_buffers 8 128k;
proxy_busy_buffers_size 256k;
large_client_header_buffers 8 64k;
client_header_buffer_size 64k;
```

头部缓冲配置适用于 `400 Request Header Or Cookie Too Large`、`414 Request-URI Too Large` 和 `upstream sent too big header` 等错误。来源 IP 的配置见[网络与反向代理常见问题](./FAQ.md#网络与反向代理)。

### 更新 ChatGPT Mirror 并保留数据

```bash
docker compose pull
docker compose up -d
```

> 保留原来的 `.env`、网关数据目录 `data/`、管理服务数据目录 `backend/db/`，以及需要留存的 `backend/logs/`。沿用原来的 **`CREDENTIAL_ENCRYPTION_KEY`**，已有账号凭据需要用它解密。

更新后可在 **上游账号** 点击 **一键检测**，检查套餐和凭据状态。

更新会保留已保存的传输模式。使用自动化链接前，请在 **代理** 中确认选择并保存第三种 **curl-impersonate（稳定模式）**。

### 查看容器状态和日志

```bash
docker compose ps
docker compose logs -f --tail 100
docker compose down
```

## ChatGPT 账号与号池管理

| 后台功能 | 管理内容 |
| --- | --- |
| 用户管理 | 用户状态、模型配额、文件隔离和访问期限 |
| 上游账号 | 添加、更新和检测账号，查看套餐、凭据状态、剩余时间和模型额度 |
| 自动化链接 | 在内嵌认证页面连接账号、导入凭据和更新 Token |
| 号池管理 | 对上游账号分组，为镜像站用户分配号池 |
| 访问日志 | 查看访问记录、登录失败和来源 IP，日志隐藏参数值 |
| 代理管理 | 配置代理节点并检查连通性 |
| 脚本管理 | 管理站点的自定义脚本 |
| 访问与安全 | 分别管理上游设置和 Dot 的访问权限 |
| 健康检测 | 定时检测上游账号并通过 SMTP 发送异常通知 |

### 在后台连接 ChatGPT 账号

自动化链接需要第三种 **curl-impersonate（稳定模式）**。新部署默认使用此模式。已有部署请先到 **代理** 页面确认或选择该模式并保存。

1. 打开后台 **自动化链接**，点击 **录入连接**。
2. 在内嵌窗口中登录已获授权的 ChatGPT 账号，按提示完成验证。
3. 登录成功后，窗口自动关闭，账号出现在 **上游账号**。如果账号已存在，先确认是否覆盖。
4. 在 **上游账号** 检查套餐、凭据状态与剩余额度。自动接入的账号可点击 **更新 Token**，需要重新认证时会打开登录窗口。手动添加的账号可通过录入窗口更新凭据。

解除连接时可选择同时删除上游账号，默认不勾选。直接删除上游账号也会移除对应的自动化连接。

## 界面截图与演示

### ChatGPT 对话界面

![自建 ChatGPT 镜像站的对话界面](./imageandvideo/gpt界面1.png)

### 登录界面和账号选择

视频展示新版登录流程、账号卡片和状态提示。截图为旧版登录界面。

https://github.com/user-attachments/assets/241373b4-d7c2-47e9-b740-58020bcdcf09

![ChatGPT Mirror 旧版登录界面](./imageandvideo/登录界面.png)

### 换号继续聊（跨账号对话迁移）

[观看换号继续聊的演示](https://video-git-2.elonmusk.shop/Snapzy_Recording_2026-12-07_19-30-57.mp4)

**请点击上面链接进行观看**

### 第三方模型添加

**已知问题：必须要在聊天迁移（使用换号继续聊）前的最后一次对话和使用后第一次对话必须要使用官方的 OpenAI 模型，并且第一次对话和最后一次对话必须使用 ChatGPT。且目前只支持 free 账号以外的账号。目前可能还有其他的 bug**

演示视频：

https://github.com/user-attachments/assets/59b5b546-3e5c-4254-9ad4-3c363bb2cd39


### 管理后台与号池

视频展示账号、号池、日志和访问配置的后台导航。

https://github.com/user-attachments/assets/19174496-7c4f-4475-a70f-a6345328fde0

### 自动化连接账号

视频展示在管理后台登录并导入 ChatGPT 账号的流程。

https://github.com/user-attachments/assets/a1cf80ff-931f-4f8f-9e71-cfe2b6616603

### 中英文与深浅色模式切换

https://github.com/user-attachments/assets/9464e301-3715-465d-8673-76ac1a6e1a60

### 上游设置与 Dot 访问控制

当前后台提供上游设置总开关和单独的 Dot 开关。截图为旧版按路径配置的访问控制界面。

![ChatGPT Mirror 旧版后台的访问路径限制示例](./imageandvideo/禁止访问路径示例.png)

### 后台界面演示（旧版本）

https://github.com/user-attachments/assets/07069457-27af-4b66-91ec-735703340abf

[在 GitHub 上观看 ChatGPT Mirror 原版操作演示](./imageandvideo/演示1.mp4)

## Cloudflare 辅助组件（cfbypass 2.0）

日常请求优先使用轻量请求内核，任务需要执行 JavaScript 时自动启用浏览器。浏览器可以在任务间复用，空闲时自动关闭，以减少资源占用。

一次部署中，轻量内核约用 214 毫秒取得 Cookie，首次预热成功。实际耗时随网络、代理和验证类型变化。

## 模型表现与界面兼容性测试

<details>
<summary>当前版本的模型指纹检测</summary>

以下记录使用 `curl-impersonate` 模式，仅供参考。

[观看 GPT-6.0 Astra 模型指纹检测演示](https://video-for-git.elonmusk.shop/test-6-astra.mp4)

![GPT-6.0 Astra 模型指纹检测截图](./imageandvideo/6-astra降智测试.png)

![GPT-6.2 Sol 模型指纹检测截图](./imageandvideo/6.2-sol降智测试.png)

</details>

<details>
<summary>历史模型表现复测与 ChatGPT Intelligent UI 截图</summary>

以下历史复测使用日本原生 IP。回答表现与上游模型、账号状态和网络环境有关。当前版本以 `curl-impersonate` 为默认稳定模式，Wreq 标记为不稳定，reqwest 已废弃。

![2026 年 8 月 26 日的模型表现检测截图](./imageandvideo/Snapzy_2026-08-26_12-43-58_266.png)

![模型表现历史复测 1](./imageandvideo/复测%2001.png)

![模型表现历史复测 2](./imageandvideo/复测%2002.png)

![GPT Astra 历史模型表现复测](./imageandvideo/复测-20160905-GPT-Astra.png)

![加入项目隔离后的模型表现复测](./imageandvideo/Snapzy_2026-08-27复测.png)

![旧版传输模式选择界面](./imageandvideo/方案.png)

![GPT-6 系列在 ChatGPT Intelligent UI 中的界面](./imageandvideo/GPT6-UI.png)

</details>

## 项目结构

```text
chatgpt-mirror/
├── backend/              # 用户、上游账号、号池与健康检测
├── frontend/             # 登录页、主题和管理后台
├── imageandvideo/        # README 截图与演示视频
├── .env.example          # 环境变量模板
├── docker-compose.yml    # 预构建镜像部署配置
├── FAQ.md                # 完整常见问题
├── README.md             # 默认简体中文版
└── README.en.md          # 英文版
```

## 使用与许可

仅在拥有授权的账号和环境中使用，并遵守上游服务条款及所在地法律法规。

本项目仅允许用于个人学习、研究及其他非商业用途。禁止将本项目或其修改版本用于收费服务、商业运营、商业部署、转售、托管收费或其他直接或间接营利活动。如需商业使用，须事先取得作者的书面许可。

## 更新日志

### 2026-12

- 修复了无法自动化登录的问题。
- 修复了录入 token 后立即过期的问题。
- 修复了卡死等问题。
- 增加了管理员可以控制用户自动化登录是否启用的开关。
- 增加了**管理员可以选择用户是否允许自动化连接开关**。
- 增加了全局特定模型限制功能（**需要在后台的访问与安全中进行切换**）。
- 给用户增加了分享功能（管理员可以选择是否允许用户分享对话）。
- **增加了商用级跨账号对话继承功能**。
- 修复了自动化登录功能会卡死的问题。
- 增加了**可以给非镜像站用户分享对话链接**功能。
- 增加了一些其他的实用功能。
- 修复了渲染问题。
- 修复了team账号无法登录问题。
- 适配官网的模式合并。
- 修复了因为模式合并导致的统计缺陷问题。
- 修复了因为模型合并导致的模型限制功能不全面的问题。
- 增加了一键管理限额的功能。
- 修复了日/月配额问题。
- 修复一些隐私问题。
- 修复了PDF等偶发性预览问题。
- 再次兼容了最新的ChatGPT（可能吧）
- **加入了第三方模型的功能**

<details>
<summary>查看 2026 年 11 月及更早的更新</summary>


### 2026-11

- 优先使用轻量请求内核，按需复用浏览器进程，空闲后释放。将 Cloudflare Cookie 预热移到后台，普通 HTTP 和 WebSocket 请求不主动启动验证浏览器。
- 完善官网认证页面的回退流程，普通对话继续使用后台所选传输模式。网关复用连接和授权缓存，DIL 资源按上游缓存策略加载。
- 适配新版回答组件和云端 DIL。修复回答无法加载、刷新后历史回答缺失、对话文件上传失败、新弹窗中断对话及设置屏蔽影响继续对话的问题。
- 重做登录、注册、账号选择及后台导航。加入中英文和深浅色主题，改进账号套餐标识、状态提示和登录冷却倒计时。
- 新增自动化链接、账号重复导入确认及 Token 更新，需要时重新认证。错开账号额度和繁忙程度检测时间，管理员可展开查看各模型详情。
- 将 `curl-impersonate` 设为新部署的默认稳定模式，Wreq 标记为不稳定，reqwest 标记为废弃。AMD64 和 ARM64 镜像统一使用 `latest`、`backend` 和 `cfbypass` 三个标签。
- 修复标准 Pro、Pro Lite 和 Pro Max 等套餐被识别为 Free 的问题。凭据检测失败时保留上次有效套餐。
- 新增独立的 Dot 访问开关，默认禁止 Dot，覆盖页面、接口和消息房间。完善 Library 文件的列表、搜索、预览、下载和删除归属校验，入口可见性可单独配置。
- 适配新版退出登录、撤销和会话清理。用户数据隔离初始化失败时，页面倒计时 5 秒，清理镜像站 Cookie 后刷新。
- 改进登录失败记录与 120 秒冷却。有效会话继续使用，同一 NAT 下的其他用户不会仅因 IP 相同受到冷却。日志隐藏参数值和 Cookie，改善反向代理后的来源 IP 识别。
- 新增可选 Linux DO 登录，默认关闭。修复深入研究的显示、文字加载和组件布局问题，并修复 Token 获取及其他隐私、安全和组件兼容性问题。

### 2026-10

- 增加项目隔离，支持 GPT-6 系列和 ChatGPT Intelligent UI，改善新版界面对模型表现及组件兼容性的影响。
- 更新 cfbypass 2.0 对 Cloudflare Turnstile 的处理。使用此更新需同步更新 [Docker Compose 配置](./docker-compose.yml)。
- 修复 GitHub 用户 `Cznorth` 反馈的 `refresh_account` 无限刷新、`I0amLK` 反馈的部分 Team 账号问题，以及 `asdfank` 反馈的多标签页互踢问题。

### 2026-09

- 增加安全功能，修复 GitHub 用户 `xiaolongmr` 反馈的会话隔离漏洞，并复测修复结果。
- 添加 MCP、Skills 和模型隔离，以及按模型配置的频率限制。
- 支持为定时检测到的凭据失效账号发送 SMTP 邮件通知。

### 2026-08

- 改善 iPhone Safari 和 Chrome 偶发请求失败及资源解析告警的兼容性。
- 新增敏感词检测、支持 Markdown 的公告，以及脚本的可信域名配置列表。
- 新增 reqwest、Wreq 和实验性 `curl-impersonate` 传输方案。改进代理分流和验证请求处理，并调整模型表现检测与 Pro 账号缓解措施。

### 2026-07

- 收紧凭据输出、管理权限、跳转校验、敏感日志和生产配置。
- 扩展共享上游账号时的用户隔离，覆盖对话、归档、搜索、标题和删除，并限制共享记忆带来的用户间影响。
- 改善静态资源和图表加载，修复容器构建时偶发的缓存与产物缺失问题。

### 2026-06

- 新增凭据定时更新、并发保护、立即刷新和剩余有效时间展示。
- 改善移动端对话加载与实时连接的兼容性。

### 2026-05 及以前

- 开发。

</details>

## 群组交流与联系方式

https://t.me/+gzM_fz1VY9VmYjIx

jasachiray@lisajessica.com

## Star 历史

![ChatGPT Mirror 在 GitHub 上的 Star 数量历史](./imageandvideo/star-history-20261215.png)
