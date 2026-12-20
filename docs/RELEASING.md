# ModelHub 发布与自动更新手册

## 链路
平时提交 → CI（python-tests.yml：后端测试+前端 build+Windows NSIS 构建）→ 打 tag `vX.Y.Z` → release.yml 自动测试/打包/签名 → GitHub Draft Release（Setup.exe + .sig + latest.json）→ 人工实测后 Publish → 用户端启动延迟 10 秒查 latest.json → 弹窗提醒 → 下载进度 → 验签 → passive 安装（currentUser、无 UAC、保留数据）→ 自动重启。

## 版本号
单一来源 `modelhub-tauri/src-tauri/tauri.conf.json` 的 version；Cargo.toml、两个 package.json、前端 APP_VERSION 同步改。tag 必须等于 `v`+version，CI 不一致直接失败。带 `-beta.N` 的 tag 自动标 prerelease。

## 发一版（维护者）
1. 改版本号四处，更新日志写进 PR。
2. 合并到发布分支，CI 全绿。
3. 打 tag 并推：`git tag v0.9.0-beta.1 && git push origin v0.9.0-beta.1`
4. 等 Actions 出 Draft Release，下载 Setup.exe 在旁路实测：全新安装、旧版→新版应用内更新、数据保留。
5. 把 Release notes 改成人话，点 Publish。用户端随即能查到。

## 签名密钥（命门）
- 公钥在 tauri.conf.json `plugins.updater.pubkey`，可公开。
- 私钥只放 GitHub Actions Secret `TAURI_SIGNING_PRIVATE_KEY`（无密码，PASSWORD secret 可不设/留空）+ 维护者离线加密备份。
- 私钥丢失 = 存量用户永远收不到自动更新，只能手动重装新版。绝不进仓库、聊天、日志。

## 坏版止血
立刻把该 Release 转 prerelease（latest.json 不再指向它），修完发 patch 向前滚。updater 无真降级，旧包资产永久保留供手动重装。

## 国内下载慢
起步 GitHub 直连；慢了再加镜像 endpoint 双写同一字节（签名不变），改 tauri.conf.json endpoints 数组即可。
