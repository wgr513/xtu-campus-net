# 校园网自动连接（湘潭大学 XTU-STUDENT）

一个给宿舍校园网做**自动认证 + 掉线自动重连 + 心跳保活**的小工具，带图形控制面板。

> 长时间挂着不动，校园网的认证会话会被踢下线，回来一看网页全打不开，还得手动点认证页。
> 这个工具每 60 秒探一次网，在线就发心跳保活，掉线就自动重新认证。

- 后台守护进程空闲时约 **1 MB** 工作集内存（做了专项优化）
- 纯 Python 标准库，**零第三方依赖**，不用装任何包
- **不需要管理员权限**
- 账号密码存在本地 `config.json`，不进代码、不进 Git

---

## 界面

![运行状态](docs/screenshot-status.png)

![账号设置](docs/screenshot-settings.png)

打开方式：双击桌面的 **校园网控制面板**。

- **运行状态** —— 实时网络状态、本机 IP / 认证 MAC、上次保活时间、运行日志
- **账号设置** —— 在这里改学号密码、Wi-Fi 名称、检查与保活间隔
- **关于** —— 原理说明与已知限制

---

## 快速开始

### 方式一：一键安装（推荐）

1. 装好 Python 3.8 以上（<https://www.python.org/downloads/>，安装时勾选 *Add Python to PATH*）
2. 双击 `install.bat`
3. 双击桌面 **校园网控制面板** → 左侧 **账号设置** → 填学号和密码 → **保存并重启守护**

`install.bat` 会自动完成：找 Python → 生成 `config.json` → 建桌面快捷方式和开机自启 → 启动守护进程。

### 方式二：手动

```bat
:: 1. 生成配置模板
copy config.example.json config.json

:: 2. 编辑 config.json，填 account 和 password
notepad config.json

:: 3. 诊断一下（看能不能连、配置读到没）
python campus_net.py --diag

:: 4. 前台跑起来看日志
python campus_net.py

:: 或者后台常驻
pythonw campus_net.py
```

图形面板：`pythonw gui.py`

---

## 配置说明

配置在程序目录的 `config.json`，第一次运行会自动从 `config.example.json` 生成。

```json
{
  "account": "你的学号",
  "password": "你的密码",
  "ssid": "XTU-STUDENT",
  "check_interval": 60,
  "keepalive_interval": 240,
  "fail_threshold": 2
}
```

| 字段 | 说明 | 默认 |
|---|---|---|
| `account` | 校园网账号（学号） | 空 |
| `password` | 校园网密码 | 空 |
| `ssid` | 要连的 Wi-Fi 名。宿舍区 `XTU-STUDENT`，公共区 `XTU-FREE` | `XTU-STUDENT` |
| `check_interval` | 多少秒探一次网络 | 60 |
| `keepalive_interval` | 多少秒发一次心跳（服务端要求 300 内） | 240 |
| `fail_threshold` | 连续几次探测失败才判定掉线（防网络抖动误判） | 2 |
| `http_timeout` | 单次请求超时（秒） | 8 |
| `retry_backoff` | 重连失败后等多少秒再试 | 45 |
| `browser_fallback_after` | 接口认证连续失败几次后改用浏览器兜底 | 2 |

> `config.json` 已在 `.gitignore` 里，不会被提交。**不要把它发给别人。**

---

## 命令行

```bat
python campus_net.py            :: 前台常驻（看得到实时日志）
python campus_net.py --check    :: 只探一次网络，打印在线/离线
python campus_net.py --login    :: 只做一次登录尝试
python campus_net.py --diag     :: 诊断：IP / MAC / 配置 / 网络状态
python campus_net.py --interval 30   :: 自定义探测间隔
```

## 文件清单

| 文件 | 作用 |
|---|---|
| `campus_net.py` | 主程序：网络探测、Portal 认证、心跳保活、守护循环 |
| `gui.py` | 图形控制面板（独立进程，关掉就不占内存） |
| `config.py` | 配置读写 |
| `config.json` | **你的账号密码**（自动生成，已被 gitignore） |
| `config.example.json` | 配置模板 |
| `install.bat` / `uninstall.bat` | 安装 / 卸载 |
| `_silent_start.vbs` | 无窗口启动守护进程 |
| `start_foreground.bat` | 前台运行（窗口里看实时日志） |
| `logs/campus_net.log` | 运行日志（2 MB 自动轮转） |
| `state.json` | 运行状态（会话 ID、上次保活时间等） |
| `daemon.pid` | 守护进程 PID，用于单实例锁 |

---

## 工作原理

```
每 60 秒 ──> 探测网络
              │
              ├─ 在线 ──> 每 240 秒发一次心跳，保活认证会话
              │
              └─ 掉线 ──> 连续 2 次才确认
                            │
                            └─> 重新认证（三种方式依次试）
                                  1. 网关给的 queryString 走 Portal 登录接口
                                  2. 本地拼接 queryString 再试一次
                                  3. 还是不行 → 打开浏览器认证页，靠学校的「无感知认证」自动过
```

**怎么判断在线还是被劫持到认证页**：请求几个纯 HTTP 的公网地址（微软 connecttest 等），如果返回内容里出现了认证页的特征（`eportal` 之类），就说明被网关拦截了。

**保活用的接口**：`POST /api/aggregation/portal/flowProcedure/heartbeat`，服务端会返回 `heartBeat: 300` 告诉我们心跳周期，工具据此自动调整。

---

## 已知限制

1. **只处理认证层，不处理 Wi-Fi 关联层。**
   如果 Wi-Fi 本身断开（比如超出信号范围、网卡被关掉），重新关联 SSID 需要管理员权限（`netsh wlan connect` 会报 `error 5`）。那部分交给 Windows 自己重连，本工具负责「Wi-Fi 已经连上了，但认证掉线了」这个场景——也就是你说的「闲一会儿就断」的真实原因。

2. **登录接口在"当前已在线"状态下无法验证凭据是否正确。**
   服务端在会话已经在线的时候会直接拒绝新登录请求，返回的都是同一句 `Portal认证失败,请刷新重试！`——密码对、密码错、学号不存在，文案完全一样。所以第一次配置完成后，建议等一次真实掉线，看日志能不能自己救回来。

3. **学生账号同时在线终端上限 2 台。**
   非正常下线会"挂在线上"占额度，需要等约 15 分钟自动释放。如果一直重连失败，先确认不是这个原因。

4. **没走学校的 CAS 单点登录。**
   门户还有一套 `/cas-sso/login` 的 SSO 入口，但它的 token 需要服务端签发，本地造不出来，所以工具走的是 Portal 认证接口。

---

## 内存优化

后台守护进程常驻内存压到了很小，做法：

| 优化 | 效果 |
|---|---|
| 干掉 `requests`，换成标准库 `http.client` | 省约 10 MB（requests + urllib3 自身开销很大） |
| `argparse` / `uuid` / `traceback` 延迟导入 | 只在用到时才加载 |
| `gc.freeze()` + 调大 GC 阈值 | 减少常驻进程的循环扫描 |
| `EmptyWorkingSet` 定期把工作集还给系统 | 空闲时降到 1 MB 左右 |
| GUI 做成独立进程 | 面板的 tkinter 开销不进守护进程 |

实测：改造前 **36.4 MB** 工作集 → 改造后空闲 **约 1 MB**。

---

## 卸载

双击 `uninstall.bat`，会停掉守护进程、删掉桌面快捷方式和开机自启项，并问你要不要删日志和配置。

或者手动：删掉整个文件夹 + 删掉 `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\校园网自动连接.lnk`。

---

## 说明

- 只适配湘潭大学（XTU）新版锐捷 v5 门户，其他学校要用的话得改接口地址。
- 账号密码只存在你本机的 `config.json` 里，明文保存（因为登录接口本身要明文）。如果介意，可以给这个文件夹设置访问权限。
- 代码里没有任何硬编码的账号密码。

## License

[MIT](LICENSE)
