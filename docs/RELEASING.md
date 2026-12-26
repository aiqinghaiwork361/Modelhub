# ModelHub 发布与自动更新手册

## 链路
平时提交 → CI（python-tests.yml：后端测试+前端 build+Windows NSIS 构建）→ 改版本号合入 `main`（或打 tag `vX.Y.Z`）→ release.yml 自动测试/打包/签名 → tauri-action 创建 tag `vX.Y.Z` 与 GitHub Release（Setup.exe + .sig + latest.json，带 `-beta.N` 自动标 prerelease）→ 用户端启动延迟 10 秒查 latest.json → 弹窗提醒 → 下载进度 → 验签 → passive 安装（currentUser、无 UAC、保留数据）→ 自动重启。

经连接器快照推送时无法直接推 tag，所以 release.yml 监听 `main` 上版本号文件变更，自动完成打 tag + 发 Release；本地有 git 凭据时也可手动打 tag 触发同一条链路。

## 版本号
单一来源 `modelhub-tauri/src-tauri/tauri.conf.json` 的 version；Cargo.toml、两个 package.json（及 package-lock）、前端 APP_VERSION 同步改。tag 必须等于 `v`+version，CI 不一致直接失败。带 `-beta.N` 的版本自动标 prerelease。

## 发一版（维护者）
1. 改版本号各处，更新 `CHANGELOG.md` 与 README 更新记录。
2. 合入 `main`，CI 全绿；release workflow 随即自动构建并发布（也可手动 `git tag vX.Y.Z && git push origin vX.Y.Z`，或在 Actions 里 workflow_dispatch）。
3. 等 Actions 出 Release，下载 Setup.exe 实测：全新安装、旧版→新版应用内更新、数据保留。beta 版先标 prerelease，实测过关后发正式版。
4. Release notes 以 CHANGELOG 为准，需要时在 GitHub 上补充。

## 签名密钥（命门）
- 公钥在 tauri.conf.json `plugins.updater.pubkey`，可公开。
- 私钥只放 GitHub Actions Secret `TAURI_SIGNING_PRIVATE_KEY`（无密码，PASSWORD secret 可不设/留空）+ 维护者离线加密备份。
- 私钥丢失 = 存量用户永远收不到自动更新，只能手动重装新版。绝不进仓库、聊天、日志。

## 坏版止血
立刻把该 Release 转 prerelease（latest.json 不再指向它），修完发 patch 向前滚。updater 无真降级，旧包资产永久保留供手动重装。

## 国内下载慢
起步 GitHub 直连；慢了再加镜像 endpoint 双写同一字节（签名不变），改 tauri.conf.json endpoints 数组即可。
