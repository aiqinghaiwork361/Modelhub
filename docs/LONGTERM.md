# ModelHub 长期更新版（refactor/longterm-v2）
基线=9850现行版功能；暖白定版 #f8f4ec/#bf5a36/#3e6288；Tauri真桌面GUI。
更新：GitHub Releases latest.json + NSIS currentUser + passive + minisign验签；镜像双写预留。
发布：tag vX.Y.Z -> Actions draft -> N-1升级实测 -> publish。版本单一来源=tauri.conf.json，CI校验tag一致。
私钥只进Actions Secrets+离线备份，绝不进仓。更新源须公开仓（私有仓资产客户端拿不到）。
