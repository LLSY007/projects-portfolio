# 五个桌宠 · 源码

这是「十个桌宠」五只版的完整可运行源码。五只人物形象分别对应编号 1–5，配置在 `app/pets.json`：

```json
{ "ids": [1, 2, 3, 4, 5] }
```

改这个数组就能换出场人物；`assets/figures/` 里的文件名规则是 `<编号>-<动作>.png`，动作有 stand（站）、crawl（爬）、climb（爬边）、kneel（跪）。

## 目录

- `app/`：Electron 主进程（窗口、沿屏幕边框移动、掉落、托盘、右键菜单）
- `renderer/`：桌宠渲染层（pet.html / pet.css / pet.js、气泡与菜单）
- `assets/figures/`：五只 × 四个动作，共 20 张透明 PNG
- `assets/icons/`：托盘图标
- `tools/`：当年生成素材和打包用的脚本，留档用，不影响运行
- `package.json` / `package-lock.json`

## 运行

需要 Node.js 22 左右。

```powershell
npm install
npm start
```

Electron 37.10.3 会随 `npm install` 安装。若下载慢，可先设置镜像：

```powershell
npm config set ELECTRON_MIRROR https://npmmirror.com/mirrors/electron/
npm install
```

## 打包成免安装 EXE

先 `npm install`，再运行：

```powershell
powershell -ExecutionPolicy Bypass -File tools\package.ps1
```

脚本会把 Electron 运行时、`app/`、`renderer/`、`assets/` 复制到 `release/五个桌宠/`，并把 `electron.exe` 改名为 `五个桌宠.exe`。注意脚本里写死了原工程的绝对路径，换机器后需要把 `$root` 改成当前目录。

## 说明

- 桌宠窗口是透明、置顶、点击穿透的，只有人物像素区域会接收鼠标。
- 双击人物会打招呼，拖动会挣扎，松手会掉落站稳；右键有隐藏/退出菜单。
- 这一版是“固定五只形象”的版本，不含后来「桌宠」软件里的照片换头功能。
- `node_modules/` 和 `release/` 没有打进压缩包，按上面的步骤重新安装/打包即可。
