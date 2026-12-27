# Docker 更新服务

服务器：`root@47.116.33.223`，目录：`/opt/maomao-updates`，容器：`maomao-updates`，正式地址：`https://mmk.update.loneyclown.vip`。复用服务器已有的 Nginx 1.29.7 镜像并固定摘要，不依赖 Windows 电脑保持开机。现有 Docker OpenResty 负责域名 HTTPS，更新容器仍通过 8765 提供文件。原 `http://47.116.33.223:8765` 保留兼容，客户端仍强制校验发布签名和安装包哈希。

目录：`compose.yaml`、`nginx.conf`、`files/`（公开下载）、`incoming/`（SSH 上传暂存）。只有 `files/` 以只读方式挂载进容器，服务仅允许读取 `latest.json` 和带版本号的安装包，不开放目录列表、上传或项目文件。服务器不保存发布签名私钥。容器限制为 0.25 CPU、64MiB 内存，日志 5MiB×3，重启策略 `unless-stopped`。

## 管理

服务器安装的是独立 `docker-compose` 命令：

```sh
cd /opt/maomao-updates
docker-compose -f compose.yaml up -d
docker-compose -f compose.yaml ps
docker logs --tail 50 maomao-updates
docker-compose -f compose.yaml stop
```

可在 1Panel 的容器列表查看及管理。不会启动已停用的 `alx` 或修改其他服务。需要让云安全组允许 TCP 8765；服务器上的 Ubuntu 防火墙也需允许该端口（如果启用）。

## 发布

本机「发布更新.cmd」依次构建、签名、运行 `tools/publish_server.ps1` 上传。只重新上传已经签名的版本时：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File tools/publish_server.ps1
```

脚本使用本机 `%USERPROFILE%/.ssh/阿丽哟.pem` 和项目 `cache/update-server-known_hosts` 已核验的服务器主机指纹，不关闭 SSH 主机验证。换电脑时需通过可信渠道核对服务器指纹，并准备访问密钥；不要复制发布私钥到服务器。

上传前在本机验证版本说明签名及安装包大小、SHA-256；每次上传使用独立暂存目录。服务器再次校验完整安装包，同版本已有文件必须哈希一致，安装包先就绪，最后原子替换 `latest.json`。失败时不切换到不完整的新版本，上传失败留下的暂存目录可在确认没有发布进行时手工清理。不要删除仍有客户端下载的旧版本包。

现有客户端需在「检查更新」保存新地址一次；原有自定义地址不会被覆盖。之后构建的新安装包默认使用服务器地址。当前已签名安装包不会因默认地址改变而被重打包或覆盖。

## HTTPS 与证书续期

阿里云 DNS：主域 `loneyclown.vip` 下 A 记录 `mmk.update` 指向 `47.116.33.223`。既有 `*.loneyclown.vip` 证书不覆盖这个二级子域，已为完整域名单独申请免费的 Let's Encrypt 证书。HTTP-01 验证使用公网 TCP 80；正常 HTTP 请求跳转 HTTPS，验证路径保持可用。

新增域名配置位于 `/opt/1panel/apps/openresty/openresty/conf/conf.d/mmk.update.loneyclown.vip.conf`，模板为 `openresty-https.conf`。首次还没有证书时用 `openresty-http.conf` 启动验证站点。只新增该域名的虚拟主机，原站点配置不变；通过 `nginx -t` 后才热加载。

Certbot 使用 Ubuntu 官方仓库版本，运行在宿主机，自动续期由 `certbot.timer` 管理。证书保存在 `/etc/letsencrypt/live/mmk.update.loneyclown.vip/`。部署钩子 `/usr/local/sbin/maomao-update-certificate-deploy`（源码 `renew-certificate.sh`）将证书链和 TLS 私钥复制到既有 OpenResty 的 `/www` 挂载目录下，仅该站点的 `ssl/` 子目录使用；私钥权限600。成功校验配置后热加载 Docker OpenResty，更新容器无需重启。发布签名私钥继续只保存在本机，与服务器 TLS 私钥不同。

验证目录：`/opt/1panel/apps/openresty/openresty/www/sites/mmk.update.loneyclown.vip/acme`。首次申请使用 `certbot certonly --webroot`，指定该目录、完整域名及上述 `--deploy-hook`；钩子会记录在续期配置中。恢复服务器时需恢复此域名站点、验证目录、Certbot 状态和钩子，并开启 `certbot.timer`。证书到期时间以实际签发结果为准，不依赖固定有效天数。

```sh
systemctl status certbot.timer
certbot renew --dry-run --cert-name mmk.update.loneyclown.vip --no-random-sleep-on-renew
docker exec 1Panel-openresty-RGyy nginx -t
```

不要把该域名配置覆盖到其他网站，也不要把 TLS 私钥放入 `files/` 下载目录。原 IP 入口继续可用；现有客户端应手动改用正式 HTTPS 地址。

## 验证

在本机完整下载并校验公网安装包（不执行安装），3Mbps 带宽约需4分钟：

```powershell
.venv/Scripts/python.exe tests/check_update_server.py --base-url https://mmk.update.loneyclown.vip
```

检查内容包括非发布文件不可访问、版本说明签名、实际下载及安装包大小／SHA-256。不带参数时仍测试原本的临时回环服务器。
